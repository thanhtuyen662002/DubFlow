/**
 * "Sao chép" buttons: copy a text and always say what happened on the button, so a copy the
 * clipboard refuses never looks like a button that does nothing.
 */
export type CopyEnv = {
  clipboard?: { writeText(text: string): Promise<void> } | null;
  /** The legacy copy of the current selection; works where the async clipboard is refused. */
  execCopy?: (text: string) => boolean;
};

function legacyCopy(text: string): boolean {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.append(area);
  area.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  }
  area.remove();
  return copied;
}

/** Copy `text`: the clipboard first, then the legacy copy. False when neither took it. */
export async function copyText(text: string, env: CopyEnv = {}): Promise<boolean> {
  if (!text) return false;
  const clipboard = env.clipboard === undefined ? globalThis.navigator?.clipboard : env.clipboard;
  try {
    if (clipboard) {
      await clipboard.writeText(text);
      return true;
    }
  } catch {
    // refused (an unfocused page, no permission): fall through
  }
  try {
    return (env.execCopy ?? legacyCopy)(text);
  } catch {
    return false;
  }
}

export const COPIED = "Đã sao chép";
export const COPY_BY_HAND = "Đã chọn sẵn, bấm Ctrl+C";
export const NOTHING_TO_COPY = "Chưa có gì để chép";

/**
 * A button that copies `text()` and shows the outcome for a moment before going back to `idle`.
 * When nothing could take the text, `field` (the box showing it) is selected for Ctrl+C.
 */
export function wireCopyButton(button: HTMLElement, text: () => string, idle: string,
  field?: () => HTMLInputElement | HTMLTextAreaElement | null, env: CopyEnv = {}): void {
  let timer = 0;
  button.addEventListener("click", async () => {
    const value = text();
    let label = NOTHING_TO_COPY;
    if (value) {
      if (await copyText(value, env)) label = COPIED;
      else {
        const box = field?.() ?? null;
        box?.focus();
        box?.select();
        label = box ? COPY_BY_HAND : "Không chép được";
      }
    }
    button.textContent = label;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => { button.textContent = idle; }, 1800);
  });
}
