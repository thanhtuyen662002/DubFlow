/**
 * Cài đặt › Hồ sơ (ADR-0061, Issue #1044): one profile per project or channel, created blank or as a copy, renamed,
 * switched and deleted. The header shows the active one. Switching saves this profile, applies the other and reloads
 * the page, so every screen shows its choices.
 */
import { confirmDialog } from "../../shell/confirm.ts";
import { parseProfile, parseProfileList, type ProfileSession, type ProfileSummary } from "./sync.ts";

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

export type ProfilesContext = {
  invoke: Invoke;
  session: ProfileSession;
  /** Opens Cài đặt at a tab. */
  openSettings: (tab: string) => void;
  /** Whether the page may reload now (an unsaved edit is saved or the user agreed). */
  mayReload: () => Promise<boolean>;
  reload: () => void;
  /** Every listing of the profiles, for the names shown beside other profiles' videos. */
  onListed?: (profiles: readonly ProfileSummary[]) => void;
};

const $ = <T extends HTMLElement>(selector: string): T => {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`Missing desktop element: ${selector}`);
  return node;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, className = "", text = ""): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function button(label: string, className = "btn"): HTMLButtonElement {
  const node = element("button", className, label);
  node.type = "button";
  return node;
}

/** A note longer than the few lines a profile row shows folded. */
export function isLongNote(note: string): boolean {
  return note.split("\n").length > 3 || note.length > 280;
}

/** "5 phút trước", "hôm qua", or the date. */
export function updatedLabel(at: number, now = Date.now()): string {
  if (!at) return "";
  const minutes = Math.max(0, Math.round((now - at) / 60_000));
  if (minutes < 1) return "vừa xong";
  if (minutes < 60) return `${minutes} phút trước`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} giờ trước`;
  const days = Math.round(hours / 24);
  if (days === 1) return "hôm qua";
  if (days < 30) return `${days} ngày trước`;
  return new Date(at).toLocaleDateString("vi-VN");
}

export function mountProfiles(context: ProfilesContext): { refresh: () => Promise<void>; announce: (text: string) => void } {
  const { invoke, session } = context;
  const chip = $<HTMLButtonElement>("#header-profile");
  const chipName = $("#header-profile-name");
  const list = $("#profiles-list");
  const state = $("#profiles-state");
  const form = $<HTMLFormElement>("#profile-create");
  const nameInput = $<HTMLInputElement>("#profile-name");
  const noteInput = $<HTMLTextAreaElement>("#profile-note");
  const source = $<HTMLSelectElement>("#profile-source");
  const activate = $<HTMLInputElement>("#profile-activate");
  let profiles: ProfileSummary[] = [];
  let busy = false;

  const say = (text: string): void => { state.textContent = text; };

  function renderChip(): void {
    chipName.textContent = session.name;
    chip.title = `Hồ sơ đang dùng: ${session.name}. Bấm để quản lý hồ sơ`;
    chip.hidden = false;
  }

  async function switchTo(profile: ProfileSummary): Promise<void> {
    if (busy || profile.id === session.id) return;
    if (!(await context.mayReload())) return;
    busy = true;
    say(`Đang chuyển sang “${profile.name}”…`);
    try {
      await session.switchTo(profile.id);
      context.reload();
    } catch (error) {
      say(`Không chuyển được hồ sơ: ${String(error).slice(0, 200)}`);
      busy = false;
    }
  }

  function editRow(row: HTMLElement, profile: ProfileSummary): void {
    row.replaceChildren();
    row.classList.add("editing");
    const fields = element("div", "profile-edit");
    const name = element("input");
    name.value = profile.name;
    name.maxLength = 60;
    name.setAttribute("aria-label", "Tên hồ sơ");
    // The note is the project's working memory: as many lines as it needs.
    const note = element("textarea");
    note.value = profile.note;
    note.rows = Math.min(16, Math.max(5, profile.note.split("\n").length + 1));
    note.spellcheck = false;
    note.placeholder = "Ghi chú: cách làm của dự án (định dạng, giọng, quy trình, lưu ý…)";
    note.setAttribute("aria-label", "Ghi chú");
    const save = button("Lưu", "btn primary");
    const cancel = button("Hủy");
    const done = async (): Promise<void> => {
      try {
        await invoke("profile_rename", { id: profile.id, name: name.value, note: note.value });
        if (profile.id === session.id) {
          session.name = name.value.split(/\s+/).filter(Boolean).join(" ");
          renderChip();
        }
        say("Đã lưu tên và ghi chú của hồ sơ.");
        await refresh();
      } catch (error) {
        say(String(error).slice(0, 200));
      }
    };
    save.addEventListener("click", () => void done());
    cancel.addEventListener("click", () => void refresh());
    // Enter saves from the name; in the note it starts a new line and Ctrl+Enter saves.
    const inputs: HTMLElement[] = [name, note];
    for (const input of inputs) input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (input === name || event.ctrlKey)) {
        event.preventDefault();
        void done();
      }
      if (event.key === "Escape") void refresh();
    });
    fields.append(name, note);
    const actions = element("div", "settings-actions");
    actions.append(save, cancel);
    row.append(fields, actions);
    name.focus();
    name.select();
  }

  function row(profile: ProfileSummary): HTMLElement {
    const item = element("li", `profile-row${profile.id === session.id ? " active" : ""}`);
    const text = element("div", "profile-text");
    const title = element("div", "profile-name");
    title.append(element("strong", "", profile.name));
    if (profile.id === session.id) title.append(element("span", "profile-badge", "Đang dùng"));
    text.append(title);
    if (profile.note) {
      // A long note (the project's whole playbook) shows its first lines until it is opened.
      const note = element("p", "profile-note", profile.note);
      text.append(note);
      if (isLongNote(profile.note)) {
        note.classList.add("folded");
        const more = button("Xem đầy đủ ghi chú", "link profile-note-toggle");
        more.addEventListener("click", () => {
          const folded = note.classList.toggle("folded");
          more.textContent = folded ? "Xem đầy đủ ghi chú" : "Thu gọn ghi chú";
        });
        text.append(more);
      }
    }
    const meta = [`${profile.keys} mục đã chỉnh`, updatedLabel(profile.updated_at) && `sửa ${updatedLabel(profile.updated_at)}`,
      profile.updated_by === "mcp" ? "bởi Agent" : ""].filter(Boolean).join(" · ");
    text.append(element("p", "hint", meta));
    const actions = element("div", "settings-actions");
    if (profile.id !== session.id) {
      const use = button("Dùng hồ sơ này", "btn primary");
      use.addEventListener("click", () => void switchTo(profile));
      actions.append(use);
    }
    const rename = button("Sửa");
    rename.title = "Đổi tên và sửa ghi chú";
    rename.addEventListener("click", () => editRow(item, profile));
    const copy = button("Nhân bản");
    copy.addEventListener("click", () => {
      source.value = profile.id;
      nameInput.value = `${profile.name} (bản sao)`.slice(0, 60);
      nameInput.focus();
      nameInput.select();
    });
    actions.append(rename, copy);
    if (profile.id !== session.id) {
      const remove = button("Xóa", "btn danger");
      remove.addEventListener("click", () => void removeProfile(profile));
      actions.append(remove);
    }
    item.append(text, actions);
    return item;
  }

  async function removeProfile(profile: ProfileSummary): Promise<void> {
    const ok = await confirmDialog({
      title: `Xóa hồ sơ “${profile.name}”?`,
      message: "Cài đặt của hồ sơ này sẽ không còn trong danh sách (vẫn còn một bản lưu trong thư mục profiles\\deleted). "
        + "Video đang chờ của hồ sơ này sẽ chạy với hồ sơ đang dùng.",
      confirmLabel: "Xóa hồ sơ", danger: true,
    });
    if (!ok) return;
    try {
      await invoke("profile_delete", { id: profile.id });
      say(`Đã xóa hồ sơ “${profile.name}”.`);
      await refresh();
    } catch (error) {
      say(String(error).slice(0, 200));
    }
  }

  function renderSources(): void {
    // First listing: a copy of the open profile; later ones keep the user's choice.
    const chosen = source.options.length ? source.value : session.id;
    source.replaceChildren();
    const current = element("option", "", `Sao chép hồ sơ đang dùng (${session.name})`);
    current.value = session.id;
    const blank = element("option", "", "Mặc định của DubFlow (hồ sơ trống)");
    blank.value = "";
    source.append(current, blank);
    for (const profile of profiles) {
      if (profile.id === session.id) continue;
      const option = element("option", "", `Sao chép “${profile.name}”`);
      option.value = profile.id;
      source.append(option);
    }
    source.value = [...source.options].some((option) => option.value === chosen) ? chosen : session.id;
  }

  async function refresh(): Promise<void> {
    try {
      const listed = parseProfileList(await invoke<unknown>("profiles_list"));
      profiles = listed.profiles;
    } catch (error) {
      say(`Không đọc được danh sách hồ sơ: ${String(error).slice(0, 200)}`);
      return;
    }
    list.replaceChildren(...profiles.map(row));
    renderSources();
    renderChip();
    context.onListed?.(profiles);
  }

  /** A profile an agent changed or activated: said in a note with a reload, so every screen shows it. */
  function announce(message: string): void {
    renderChip();
    void refresh();
    document.querySelector(".profile-toast")?.remove();
    const toast = element("div", "profile-toast");
    toast.setAttribute("role", "status");
    const reload = button("Tải lại ngay", "btn primary");
    const later = button("Để sau");
    reload.addEventListener("click", () => void (async () => {
      if (await context.mayReload()) context.reload();
    })());
    later.addEventListener("click", () => toast.remove());
    toast.append(element("span", "", `${message} Tải lại để mọi màn hình hiển thị đúng.`), reload, later);
    document.body.append(toast);
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void (async () => {
      const name = nameInput.value.trim();
      if (!name) {
        say("Đặt tên cho hồ sơ (ví dụ tên kênh).");
        nameInput.focus();
        return;
      }
      // The current profile's latest changes go into its copy.
      await session.flush().catch(() => undefined);
      try {
        const made = parseProfile(await invoke<unknown>("profile_create", {
          name, note: noteInput.value, copyFrom: source.value || null, settings: null,
        }));
        if (!made) throw new Error("Không tạo được hồ sơ");
        nameInput.value = "";
        noteInput.value = "";
        say(`Đã tạo hồ sơ “${made.name}”.`);
        await refresh();
        if (activate.checked) await switchTo(made);
      } catch (error) {
        say(String(error).slice(0, 200));
      }
    })();
  });

  chip.addEventListener("click", () => context.openSettings("profiles"));
  session.onChange(() => renderChip());
  renderChip();
  return { refresh, announce };
}
