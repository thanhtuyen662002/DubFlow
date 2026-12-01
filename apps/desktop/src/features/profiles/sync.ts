/**
 * Settings profiles in the webview (ADR-0061, Issue #1044). The host keeps every profile in
 * `<data root>\control\profiles` (profiles.rs). The webview works on the active one through local storage, because
 * every screen already reads its choices there:
 *
 * - `bootProfiles`, before main.ts reads anything, applies the host's active profile, or turns this computer's settings
 *   into the first profile.
 * - Every write to a profile key (keys.ts) is saved to the host shortly after, compare-and-swap on the revision. On a
 *   conflict, the host's values are kept, except for the keys this window changed.
 * - `poll` (every few seconds) picks up a profile an agent changed or activated through MCP.
 * - `settingsFor` reads another profile's values, for a queued video of that profile.
 */
import { PROFILE_KEYS, isProfileKey } from "./keys.ts";

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;
export type Settings = Record<string, string>;
export type ProfileSummary = {
  id: string; name: string; note: string; created_at: number; updated_at: number; revision: number; updated_by: string;
  keys: number; active: boolean;
};
export type Profile = ProfileSummary & { settings: Settings };
export type ProfileState = { active: string | null; name: string | null; revision: number; count: number };
/** What `poll` found: nothing new, the active profile's values changed, or another profile became active. */
export type PollResult = "none" | "changed" | "switched";
type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

/** Which profile and revision this computer's local storage holds (shared by every profile, not a profile key). */
export const APPLIED_KEY = "dubflow.profile.applied.v1";
const SAVE_DELAY_MS = 400;
const RETRY_MS = 5000;

const text = (value: unknown, limit: number): string => typeof value === "string" ? value.slice(0, limit) : "";
/** A profile's note is its project's working memory: kept whole (the host caps it at 1 MiB of text). */
export const NOTE_LIMIT = 1024 * 1024;
const count = (value: unknown): number => typeof value === "number" && Number.isFinite(value) && value >= 0 ? Math.floor(value) : 0;

export function parseSettings(value: unknown): Settings {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(Object.entries(value as Record<string, unknown>)
    .filter((entry): entry is [string, string] => /^dubflow\.[A-Za-z0-9._-]{1,80}$/.test(entry[0]) && typeof entry[1] === "string"));
}

export function parseProfile(value: unknown): Profile | null {
  if (!value || typeof value !== "object") return null;
  const item = value as Record<string, unknown>;
  if (typeof item.id !== "string" || !/^p-[0-9a-f]{8}$/.test(item.id) || typeof item.name !== "string") return null;
  return {
    id: item.id, name: text(item.name, 60), note: text(item.note, NOTE_LIMIT), created_at: count(item.created_at), updated_at: count(item.updated_at),
    revision: count(item.revision), updated_by: text(item.updated_by, 16), keys: count(item.keys), active: item.active === true,
    settings: parseSettings(item.settings),
  };
}

export function parseProfileList(value: unknown): { active: string | null; profiles: ProfileSummary[] } {
  const item = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
  const profiles = Array.isArray(item.profiles) ? item.profiles.map(parseProfile).filter((profile): profile is Profile => profile !== null)
    .map(({ settings: _settings, ...summary }) => summary) : [];
  return { active: typeof item.active === "string" ? item.active : null, profiles };
}

/** The profile keys `storage` holds now. */
export function snapshot(storage: Pick<Storage, "getItem">): Settings {
  const values: Settings = {};
  for (const key of PROFILE_KEYS) {
    try {
      const value = storage.getItem(key);
      if (value !== null) values[key] = value;
    } catch {
      // unreadable: left out
    }
  }
  return values;
}

export function sameSettings(a: Settings, b: Settings): boolean {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  return [...keys].every((key) => a[key] === b[key]);
}

/** The host's values, except for the keys this window changed (`mine`), which keep the local value or absence. */
export function mergeSettings(local: Settings, remote: Settings, mine: ReadonlySet<string>): Settings {
  const merged: Settings = {};
  for (const [key, value] of Object.entries(remote)) if (!mine.has(key)) merged[key] = value;
  for (const key of mine) if (local[key] !== undefined) merged[key] = local[key];
  return merged;
}

/** Writes `settings` over the profile keys of `store`: each key set, every other profile key removed. */
export function applySettings(store: Store, settings: Settings): void {
  for (const key of PROFILE_KEYS) {
    try {
      if (settings[key] === undefined) store.removeItem(key);
      else store.setItem(key, settings[key]);
    } catch {
      // full or blocked storage: that choice stays as it was
    }
  }
}

/** Another profile's values as a store for the readers that take one; a write there is dropped (it is not the open profile). */
export function settingsStore(settings: Settings): Pick<Storage, "getItem" | "setItem"> {
  return {
    getItem: (key: string) => (Object.prototype.hasOwnProperty.call(settings, key) ? settings[key] : null),
    setItem: () => undefined,
  };
}

type Applied = { id: string; revision: number };

function readApplied(store: Pick<Storage, "getItem">): Applied | null {
  try {
    const value = JSON.parse(store.getItem(APPLIED_KEY) ?? "null") as Partial<Applied> | null;
    return value && typeof value.id === "string" && typeof value.revision === "number" ? { id: value.id, revision: value.revision } : null;
  } catch {
    return null;
  }
}

export type SessionOptions = {
  invoke: Invoke;
  /** The store main.ts reads (local storage), written without being noted as the user's change. */
  store: Store;
  setTimer?: (run: () => void, ms: number) => unknown;
  clearTimer?: (timer: unknown) => void;
};

export class ProfileSession {
  id: string;
  name: string;
  revision: number;
  private readonly invoke: Invoke;
  private readonly store: Store;
  private readonly setTimer: (run: () => void, ms: number) => unknown;
  private readonly clearTimer: (timer: unknown) => void;
  private readonly dirty = new Set<string>();
  private readonly listeners = new Set<(result: PollResult | "saved") => void>();
  private timer: unknown = null;
  private saving: Promise<void> | null = null;
  /** Set while this session writes a profile's values, so those writes are not saved back as the user's. */
  private applying = false;

  constructor(profile: Pick<Profile, "id" | "name" | "revision">, options: SessionOptions) {
    this.id = profile.id;
    this.name = profile.name;
    this.revision = profile.revision;
    this.invoke = options.invoke;
    this.store = options.store;
    this.setTimer = options.setTimer ?? ((run, ms) => setTimeout(run, ms));
    this.clearTimer = options.clearTimer ?? ((timer) => clearTimeout(timer as ReturnType<typeof setTimeout>));
  }

  onChange(listener: (result: PollResult | "saved") => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private emit(result: PollResult | "saved"): void {
    for (const listener of this.listeners) listener(result);
  }

  /** The user (or a screen) changed `key` in local storage: a profile key is saved shortly after. */
  noteWrite(key: string): void {
    if (this.applying || !isProfileKey(key)) return;
    this.dirty.add(key);
    this.schedule(SAVE_DELAY_MS);
  }

  hasUnsaved(): boolean {
    return this.dirty.size > 0 || this.saving !== null;
  }

  private schedule(ms: number): void {
    if (this.timer !== null) this.clearTimer(this.timer);
    this.timer = this.setTimer(() => {
      this.timer = null;
      void this.flush();
    }, ms);
  }

  apply(settings: Settings): void {
    this.applying = true;
    try {
      applySettings(this.store, settings);
    } finally {
      this.applying = false;
    }
  }

  private remember(): void {
    try {
      this.applying = true;
      this.store.setItem(APPLIED_KEY, JSON.stringify({ id: this.id, revision: this.revision }));
    } catch {
      // the next start compares again
    } finally {
      this.applying = false;
    }
  }

  /** Saves the changed keys now; resolves once the host has them (or the save failed and is retried later). */
  async flush(): Promise<void> {
    if (this.saving) {
      await this.saving;
      if (this.dirty.size) return this.flush();
      return;
    }
    if (!this.dirty.size) return;
    if (this.timer !== null) {
      this.clearTimer(this.timer);
      this.timer = null;
    }
    const mine = new Set(this.dirty);
    this.dirty.clear();
    this.saving = this.save(mine).catch(() => {
      for (const key of mine) this.dirty.add(key);
      this.schedule(RETRY_MS);
    }).finally(() => {
      this.saving = null;
    });
    await this.saving;
  }

  private async save(mine: ReadonlySet<string>): Promise<void> {
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const settings = snapshot(this.store);
      const result = await this.invoke<{ saved: boolean; revision?: number; profile?: unknown }>("profile_save",
        { id: this.id, settings, baseRevision: this.revision });
      if (result?.saved) {
        this.revision = count(result.revision) || this.revision;
        this.remember();
        this.emit("saved");
        return;
      }
      // An agent changed this profile meanwhile: its values, with this window's own changes on top.
      const remote = parseProfile(result?.profile);
      if (!remote) throw new Error("profile_save answered without the profile");
      this.apply(mergeSettings(settings, remote.settings, mine));
      this.revision = remote.revision;
      this.name = remote.name;
    }
    throw new Error("the profile keeps changing");
  }

  /** Looks for a profile an agent changed or activated; applies it to local storage. */
  async poll(): Promise<PollResult> {
    if (this.hasUnsaved()) return "none";
    const state = await this.invoke<ProfileState>("profiles_state");
    if (!state || typeof state.active !== "string" || this.hasUnsaved()) return "none";
    if (state.active === this.id) {
      if (typeof state.name === "string" && state.name !== this.name) {
        this.name = state.name;
        this.emit("changed");
      }
      if (count(state.revision) <= this.revision) return "none";
    }
    const profile = parseProfile(await this.invoke<unknown>("profile_read", { id: state.active }));
    // A write in this window while the profile was being read: saved first, looked at again next time.
    if (!profile || this.hasUnsaved()) return "none";
    const switched = profile.id !== this.id;
    this.apply(profile.settings);
    this.id = profile.id;
    this.name = profile.name;
    this.revision = profile.revision;
    this.remember();
    const result: PollResult = switched ? "switched" : "changed";
    this.emit(result);
    return result;
  }

  /** Switches to another profile: this one saved, the other activated and applied (the caller reloads the page). */
  async switchTo(id: string): Promise<Profile> {
    await this.flush();
    const profile = parseProfile(await this.invoke<unknown>("profile_activate", { id }));
    if (!profile) throw new Error("Không chuyển được hồ sơ");
    this.apply(profile.settings);
    this.id = profile.id;
    this.name = profile.name;
    this.revision = profile.revision;
    this.remember();
    return profile;
  }

  /** The values a video of `profileId` runs with: local storage for the active profile (or none), else the host's copy. */
  async settingsFor(profileId: string | null | undefined): Promise<{ store: Pick<Storage, "getItem" | "setItem">; name: string | null }> {
    if (!profileId || profileId === this.id) return { store: this.store, name: this.name };
    try {
      const profile = parseProfile(await this.invoke<unknown>("profile_read", { id: profileId }));
      if (profile) return { store: settingsStore(profile.settings), name: profile.name };
    } catch {
      // a deleted profile: the active one
    }
    return { store: this.store, name: null };
  }
}

/**
 * Before main.ts reads anything: the host's active profile in local storage. A profile is made from this computer's
 * settings the first time (and, if an agent made profiles before this app ever ran with them, kept beside them).
 * Without a host answer (an older host, a broken disk) the app keeps working on local storage alone: null.
 */
export async function bootProfiles(invoke: Invoke, store: Store): Promise<ProfileSession | null> {
  const local = snapshot(store);
  const applied = readApplied(store);
  let profile: Profile | null;
  try {
    profile = parseProfile(await invoke<unknown>("profiles_boot", { local, adopt: applied === null }));
  } catch {
    return null;
  }
  if (!profile) return null;
  const session = new ProfileSession(profile, { invoke, store });
  if (applied && applied.id === profile.id && applied.revision >= profile.revision) {
    // This computer holds the profile already; a change not saved before the app last closed is saved now.
    if (!sameSettings(local, profile.settings)) {
      for (const key of PROFILE_KEYS) if (local[key] !== profile.settings[key]) session.noteWrite(key);
      await session.flush().catch(() => undefined);
    }
    return session;
  }
  if (applied && applied.id !== profile.id) {
    // Another profile became active while the app was closed: what this computer held goes back to its own profile first.
    try {
      const previous = parseProfile(await invoke<unknown>("profile_read", { id: applied.id }));
      if (previous && previous.revision === applied.revision && !sameSettings(local, previous.settings)) {
        await invoke("profile_save", { id: previous.id, settings: local, baseRevision: previous.revision });
      }
    } catch {
      // deleted or unreadable: nothing to keep
    }
  }
  session.apply(profile.settings);
  try {
    store.setItem(APPLIED_KEY, JSON.stringify({ id: profile.id, revision: profile.revision }));
  } catch {
    // compared again next start
  }
  return session;
}

/**
 * Every later write to local storage reaches the session, so a profile key is saved to the host. Storage methods are
 * patched on the prototype: assigning `localStorage.setItem` would store an item named "setItem" instead.
 */
export function watchStorage(session: ProfileSession, storage: Storage): void {
  const proto = Object.getPrototypeOf(storage) as Storage;
  const setItem = proto.setItem;
  const removeItem = proto.removeItem;
  proto.setItem = function (this: Storage, key: string, value: string): void {
    setItem.call(this, key, value);
    if (this === storage) session.noteWrite(String(key));
  };
  proto.removeItem = function (this: Storage, key: string): void {
    removeItem.call(this, key);
    if (this === storage) session.noteWrite(String(key));
  };
}
