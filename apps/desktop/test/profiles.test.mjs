// Settings profiles (ADR-0061, Issue #1044): boot, saves with compare-and-swap, an agent's changes, another profile's
// values for its queued videos, and the queue's profile per video.
import assert from "node:assert/strict";
import { PROFILE_KEYS, isProfileKey } from "../src/features/profiles/keys.ts";
import {
  APPLIED_KEY, NOTE_LIMIT, ProfileSession, applySettings, bootProfiles, mergeSettings, parseProfile, parseProfileList, sameSettings,
  settingsStore, snapshot,
} from "../src/features/profiles/sync.ts";
import { isLongNote, updatedLabel } from "../src/features/profiles/view.ts";
import { QueueController } from "../src/features/queue/model.ts";
import { parseInboxRequests } from "../src/features/queue/inbox.ts";

class Memory {
  constructor(values = {}) { this.values = new Map(Object.entries(values)); }
  getItem(key) { return this.values.has(key) ? this.values.get(key) : null; }
  setItem(key, value) { this.values.set(key, String(value)); }
  removeItem(key) { this.values.delete(key); }
}

/** A host store like profiles.rs: compare-and-swap saves, one active profile. */
function host(profiles, active) {
  const store = { active, profiles: new Map(profiles.map((profile) => [profile.id, structuredClone(profile)])), calls: [] };
  const out = (profile) => ({ ...profile, keys: Object.keys(profile.settings).length, active: profile.id === store.active });
  store.invoke = async (command, args = {}) => {
    store.calls.push([command, args]);
    if (command === "profiles_boot") {
      if (!store.profiles.size) {
        store.profiles.set("p-00000001", { id: "p-00000001", name: "Hồ sơ chính", note: "", revision: 1, settings: { ...args.local } });
        store.active = "p-00000001";
      }
      return out(store.profiles.get(store.active));
    }
    if (command === "profiles_state") {
      const profile = store.profiles.get(store.active);
      return { active: profile.id, name: profile.name, revision: profile.revision, count: store.profiles.size };
    }
    if (command === "profile_read") {
      if (!store.profiles.has(args.id)) throw new Error("Không tìm thấy hồ sơ này");
      return out(store.profiles.get(args.id));
    }
    if (command === "profile_activate") {
      store.active = args.id;
      return out(store.profiles.get(args.id));
    }
    if (command === "profile_save") {
      const profile = store.profiles.get(args.id);
      if (profile.revision !== args.baseRevision) return { saved: false, profile: out(profile) };
      profile.settings = { ...args.settings };
      profile.revision += 1;
      return { saved: true, revision: profile.revision };
    }
    throw new Error(`unexpected ${command}`);
  };
  return store;
}

const manual = () => {
  const pending = [];
  return { pending, setTimer: (run) => { pending.push(run); return pending.length; }, clearTimer: () => { pending.length = 0; } };
};

// The key list: the channel's choices, never the machine's, the queue or the panels.
assert.ok(isProfileKey("dubflow.outputRoot.v1") && isProfileKey("dubflow.vibiVoice.v1") && isProfileKey("dubflow.accent.v1"));
for (const shared of ["dubflow.queue.v2", "dubflow.cpuOnly.v1", "dubflow.performance.v1", "dubflow.autoClean.v1", "dubflow.names.v1", APPLIED_KEY]) {
  assert.equal(isProfileKey(shared), false, shared);
}
assert.equal(new Set(PROFILE_KEYS).size, PROFILE_KEYS.length);

// snapshot / apply / merge.
const local = new Memory({ "dubflow.accent.v1": "teal", "dubflow.queue.v2": "[]", "dubflow.autoStart.v1": "1" });
assert.deepEqual(snapshot(local), { "dubflow.accent.v1": "teal", "dubflow.autoStart.v1": "1" });
applySettings(local, { "dubflow.accent.v1": "red", "dubflow.outputRoot.v1": "D:\\Out" });
assert.deepEqual(snapshot(local), { "dubflow.accent.v1": "red", "dubflow.outputRoot.v1": "D:\\Out" }, "auto start removed");
assert.equal(local.getItem("dubflow.queue.v2"), "[]", "the queue is not a profile's");
assert.deepEqual(mergeSettings({ a: "mine", b: "x" }, { a: "theirs", c: "new" }, new Set(["a", "b"])), { c: "new", a: "mine", b: "x" });
assert.deepEqual(mergeSettings({}, { a: "theirs" }, new Set(["a"])), {}, "a key this window removed stays removed");
assert.ok(sameSettings({ a: "1" }, { a: "1" }) && !sameSettings({ a: "1" }, {}));
assert.equal(settingsStore({ "dubflow.accent.v1": "pink" }).getItem("dubflow.accent.v1"), "pink");
assert.equal(settingsStore({}).getItem("dubflow.accent.v1"), null);

// Parsing what the host answers.
assert.equal(parseProfile({ id: "../x", name: "a" }), null);
assert.deepEqual(parseProfile({ id: "p-0000000a", name: "Kênh", revision: 2, settings: { "dubflow.accent.v1": "red", "bad key": "x", "dubflow.n": 3 } }).settings,
  { "dubflow.accent.v1": "red" });
assert.deepEqual(parseProfileList({ active: "p-0000000a", profiles: [{ id: "p-0000000a", name: "A", settings: {} }, { id: "nope" }] }).profiles.map((p) => p.id),
  ["p-0000000a"]);

// First start: this computer's settings become "Hồ sơ chính", nothing changes on screen.
{
  const storage = new Memory({ "dubflow.accent.v1": "teal" });
  const server = host([], "");
  const session = await bootProfiles(server.invoke, storage);
  assert.equal(session.name, "Hồ sơ chính");
  assert.equal(server.calls[0][1].adopt, true, "never applied a profile before");
  assert.deepEqual(server.profiles.get("p-00000001").settings, { "dubflow.accent.v1": "teal" });
  assert.equal(storage.getItem("dubflow.accent.v1"), "teal");
  assert.deepEqual(JSON.parse(storage.getItem(APPLIED_KEY)), { id: "p-00000001", revision: 1 });
}

// An agent changed the profile while the app was closed: its values win at the next start.
{
  const storage = new Memory({ "dubflow.accent.v1": "teal", [APPLIED_KEY]: JSON.stringify({ id: "p-0000000a", revision: 1 }) });
  const server = host([{ id: "p-0000000a", name: "Kênh A", revision: 2, settings: { "dubflow.accent.v1": "red" } }], "p-0000000a");
  const session = await bootProfiles(server.invoke, storage);
  assert.equal(storage.getItem("dubflow.accent.v1"), "red");
  assert.equal(session.revision, 2);
}

// A change not saved before the app closed (same revision): saved at the next start.
{
  const storage = new Memory({ "dubflow.accent.v1": "pink", [APPLIED_KEY]: JSON.stringify({ id: "p-0000000a", revision: 2 }) });
  const server = host([{ id: "p-0000000a", name: "Kênh A", revision: 2, settings: { "dubflow.accent.v1": "red" } }], "p-0000000a");
  await bootProfiles(server.invoke, storage);
  assert.equal(server.profiles.get("p-0000000a").settings["dubflow.accent.v1"], "pink");
  assert.equal(server.profiles.get("p-0000000a").revision, 3);
}

// An agent switched profiles while the app was closed: what this computer held goes back to its own profile first.
{
  const storage = new Memory({ "dubflow.accent.v1": "pink", [APPLIED_KEY]: JSON.stringify({ id: "p-0000000a", revision: 2 }) });
  const server = host([{ id: "p-0000000a", name: "A", revision: 2, settings: { "dubflow.accent.v1": "red" } },
    { id: "p-0000000b", name: "B", revision: 5, settings: { "dubflow.autoStart.v1": "1" } }], "p-0000000b");
  const session = await bootProfiles(server.invoke, storage);
  assert.equal(session.id, "p-0000000b");
  assert.deepEqual(snapshot(storage), { "dubflow.autoStart.v1": "1" });
  assert.equal(server.profiles.get("p-0000000a").settings["dubflow.accent.v1"], "pink");
}

// No host answer (an older host): the app keeps working on local storage.
assert.equal(await bootProfiles(async () => { throw new Error("unknown command"); }, new Memory()), null);

// Saves: a write is noted, saved after a pause; a conflict keeps the agent's values except this window's own keys.
{
  const storage = new Memory({ "dubflow.accent.v1": "teal", "dubflow.autoStart.v1": "1" });
  const server = host([{ id: "p-0000000a", name: "A", revision: 1, settings: { "dubflow.accent.v1": "teal", "dubflow.autoStart.v1": "1" } }], "p-0000000a");
  const timers = manual();
  const session = new ProfileSession({ id: "p-0000000a", name: "A", revision: 1 }, { invoke: server.invoke, store: storage, ...timers });
  session.noteWrite("dubflow.queue.v2");
  assert.equal(session.hasUnsaved(), false, "not a profile key");
  storage.setItem("dubflow.accent.v1", "orange");
  session.noteWrite("dubflow.accent.v1");
  assert.equal(timers.pending.length, 1);
  // Meanwhile an agent turned auto start off (revision 2).
  Object.assign(server.profiles.get("p-0000000a"), { revision: 2, settings: { "dubflow.accent.v1": "blue" } });
  let saved = 0;
  session.onChange((result) => { if (result === "saved") saved += 1; });
  await session.flush();
  assert.deepEqual(server.profiles.get("p-0000000a").settings, { "dubflow.accent.v1": "orange" }, "the agent's change kept, mine on top");
  assert.equal(server.profiles.get("p-0000000a").revision, 3);
  assert.equal(session.revision, 3);
  assert.equal(storage.getItem("dubflow.autoStart.v1"), null, "local storage follows");
  assert.equal(saved, 1);
  assert.equal(session.hasUnsaved(), false);
}

// Polling: an agent's change to the active profile, then a switch to another; nothing while a save waits.
{
  const storage = new Memory({ "dubflow.accent.v1": "teal" });
  const server = host([{ id: "p-0000000a", name: "A", revision: 1, settings: { "dubflow.accent.v1": "teal" } },
    { id: "p-0000000b", name: "B", revision: 1, settings: { "dubflow.outputRoot.v1": "E:\\B" } }], "p-0000000a");
  const session = new ProfileSession({ id: "p-0000000a", name: "A", revision: 1 }, { invoke: server.invoke, store: storage, ...manual() });
  assert.equal(await session.poll(), "none");
  Object.assign(server.profiles.get("p-0000000a"), { revision: 2, settings: { "dubflow.accent.v1": "green" } });
  assert.equal(await session.poll(), "changed");
  assert.equal(storage.getItem("dubflow.accent.v1"), "green");
  server.active = "p-0000000b";
  storage.setItem("dubflow.accent.v1", "violet");
  session.noteWrite("dubflow.accent.v1");
  assert.equal(await session.poll(), "none", "this window's change is saved first");
  await session.flush();
  assert.equal(server.profiles.get("p-0000000a").settings["dubflow.accent.v1"], "violet");
  assert.equal(await session.poll(), "switched");
  assert.equal(session.id, "p-0000000b");
  assert.deepEqual(snapshot(storage), { "dubflow.outputRoot.v1": "E:\\B" });
  // A queued video of profile A reads A's values from the host; a deleted profile falls back to the active one.
  const own = await session.settingsFor("p-0000000a");
  assert.equal(own.name, "A");
  assert.equal(own.store.getItem("dubflow.accent.v1"), "violet");
  assert.equal(own.store.getItem("dubflow.outputRoot.v1"), null);
  assert.equal((await session.settingsFor("p-0000000b")).store, storage);
  assert.equal((await session.settingsFor(undefined)).store, storage);
  assert.equal((await session.settingsFor("p-000000ff")).store, storage);
  // Switching from the app: saved, activated, applied.
  const switched = await session.switchTo("p-0000000a");
  assert.equal(switched.name, "A");
  assert.equal(storage.getItem("dubflow.accent.v1"), "violet");
  assert.equal(server.active, "p-0000000a");
}

// The queue: every new video gets the active profile; an agent's video the one it named; reruns keep theirs.
{
  let saved = null;
  const queue = new QueueController({ read: () => saved, write: (value) => { saved = value; } }, () => "2026-12-01T10:00:00.000Z");
  let active = "p-0000000a";
  queue.setProfileSource(() => active);
  const [first] = queue.addPaths(["C:\\a.mp4"]);
  active = "p-0000000b";
  const agent = queue.addAgentJob("mcp-20261201-100000-aaaaaaaa", "C:\\b.mp4", "B", "p-0000000c");
  const plain = queue.addAgentJob("mcp-20261201-100000-bbbbbbbb", "C:\\c.mp4", "C");
  const jobs = Object.fromEntries(queue.getSnapshot().jobs.map((job) => [job.id, job.profileId]));
  assert.deepEqual([jobs[first], jobs[agent], jobs[plain]], ["p-0000000a", "p-0000000c", "p-0000000b"]);
  queue.setProfile(first, null);
  assert.equal(queue.getSnapshot().jobs[0].profileId, undefined);
  assert.throws(() => queue.setProfile(first, "../x"));
  queue.updateStatus(agent, { ...queue.getSnapshot().jobs[1].status, state: "FAILED", reason: "x", message: "x" });
  const retry = queue.retryJob(agent);
  assert.equal(queue.getSnapshot().jobs.find((job) => job.id === retry).profileId, "p-0000000c");
  const restored = new QueueController({ read: () => saved, write: () => undefined });
  assert.equal(restored.getSnapshot().jobs.length, 4, "a saved profile id is a valid job");
}

// An agent's request: the profile it named, or none; a malformed one is refused.
{
  const base = { id: "mcp-20261201-100000-aaaaaaaa", source_path: "C:\\a.mp4", title: "A", options: {} };
  const [withProfile, without, bad] = [{ ...base, profile: "p-0a1b2c3d" }, base, { ...base, profile: "../index" }];
  assert.equal(parseInboxRequests([withProfile])[0].profile, "p-0a1b2c3d");
  assert.equal(parseInboxRequests([without])[0].profile, null);
  assert.deepEqual(parseInboxRequests([bad]), []);
}

// The list's "sửa … trước".
const now = Date.UTC(2026, 11, 1, 12);
assert.equal(updatedLabel(now - 20_000, now), "vừa xong");
assert.equal(updatedLabel(now - 5 * 60_000, now), "5 phút trước");
assert.equal(updatedLabel(now - 3 * 3_600_000, now), "3 giờ trước");
assert.equal(updatedLabel(now - 26 * 3_600_000, now), "hôm qua");
assert.equal(updatedLabel(0, now), "");

// A note of many pages is kept whole (it was cut to 300 characters); a row folds a long one to its first lines.
{
  const playbook = "Bước 1:\tcắt mở đầu 3 giây, giọng nữ miền Bắc.\n".repeat(5000);
  assert.equal(parseProfile({ id: "p-0000000a", name: "Kênh", note: playbook }).note, playbook);
  assert.equal(parseProfile({ id: "p-0000000a", name: "Kênh", note: "x".repeat(NOTE_LIMIT + 10) }).note.length, NOTE_LIMIT);
  assert.equal(isLongNote("16:9, giọng nữ"), false);
  assert.equal(isLongNote("a\nb\nc"), false);
  assert.equal(isLongNote("a\nb\nc\nd"), true, "more than three lines");
  assert.equal(isLongNote("x".repeat(281)), true);
}

// Cài đặt looks like one tool: every class on a button in the page has a style (an unknown class such as
// "secondary" leaves the browser's grey button), and a text box or list with no style of its own (the
// Hồ sơ form, a glossary row) gets the same look as the other fields.
{
  const { readFileSync } = await import("node:fs");
  const html = readFileSync(new URL("../index.html", import.meta.url), "utf8").replace(/<!--[\s\S]*?-->/g, "");
  const css = readFileSync(new URL("../src/styles.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const selectors = [...css.matchAll(/([^{}]+)\{/g)].map(([, selector]) => selector).join(" ");
  for (const [, classes] of html.matchAll(/<button\b[^>]*\bclass="([^"]*)"/g)) {
    for (const name of classes.split(/\s+/).filter(Boolean)) {
      assert.match(selectors, new RegExp(`\\.${name.replace(/[-]/g, "\\-")}(?![\\w-])`), `button class "${name}" has a style`);
    }
  }
  const base = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find(([, selector]) => selector.trim().startsWith(":where(.settings-pane) :where(input:not([type])"));
  assert.ok(base, "Cài đặt has a base look for its fields");
  for (const decl of ["height: 34px", "border: 1px solid var(--line-strong)", "background: var(--canvas)"]) assert.ok(base[2].includes(decl), `the base look sets ${decl}`);
  for (const id of ["profile-name", "profile-note", "profile-source"]) {
    assert.match(html, new RegExp(`<label class="ai-field[^"]*">[^<]*<(input|select|textarea) id="${id}"`), `#${id} is an .ai-field like the other settings fields`);
  }
  // The note is the project's working memory (how the channel's videos are made): a box of many lines, no length limit.
  const noteBox = html.match(/<textarea id="profile-note"[^>]*>/)?.[0] ?? "";
  assert.ok(noteBox, "the new profile's note is a textarea");
  assert.doesNotMatch(noteBox, /maxlength/, "no 300-character limit");
  const view = readFileSync(new URL("../src/features/profiles/view.ts", import.meta.url), "utf8");
  assert.match(view, /const note = element\("textarea"\)/, "a profile's note is edited in a textarea");
  assert.doesNotMatch(view, /maxLength = 300/);
  // The same holds app-wide (Khám phá's YouTube filter, Phụ đề's language, Màu's seconds had the browser's grey
  // look): a zero-specificity base for every text box and list, which sets no height so no field is resized.
  const appBase = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find(([, selector]) => selector.trim().startsWith(":where(input:not([type])"));
  assert.ok(appBase, "the app has a base look for its fields");
  for (const decl of ["border: 1px solid var(--line-strong)", "background: var(--canvas)", "color: var(--text)"]) assert.ok(appBase[2].includes(decl), `the app base sets ${decl}`);
  assert.doesNotMatch(appBase[2], /(^|;)\s*height:/, "the app base never sets a height");
  // Borderless boxes inside a styled frame keep their own small padding.
  for (const selector of [".link-form textarea", ".el-search input"]) {
    const rule = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find(([, sel]) => sel.trim() === selector);
    assert.match(rule?.[2] ?? "", /padding: 1px 2px/, `${selector} keeps its padding`);
  }
  assert.ok(!html.includes('id="tts-voice"'), "no hidden select nothing reads");
}

console.log("profiles tests passed");
