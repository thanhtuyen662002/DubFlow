/**
 * A layered draft installed while Chỉnh sửa has the film open (make_edit_draft, ADR-0063, Issue #1074). The engine marks
 * the draft it writes (`agent.id`, "layers-<ms>"); the editor's own saves leave the mark out. The open editor asks the
 * host for the mark on disk every few seconds (`edit_draft_mark`) and opens the film afresh on a new one, once nothing
 * of its own is pending. The draft it replaces, and the new one, are both in Phiên bản.
 */

/** How often an open documentary asks for the mark on disk. */
export const DRAFT_WATCH_MS = 3000;

const MARK = /^layers-\d{10,16}$/;

function mark(value: unknown): string | null {
  return typeof value === "string" && MARK.test(value) ? value : null;
}

/** The layered-draft mark of a draft as loaded (its `agent.id`), or null. */
export function draftMark(project: unknown): string | null {
  if (!project || typeof project !== "object" || Array.isArray(project)) return null;
  const agent = (project as Record<string, unknown>).agent;
  if (!agent || typeof agent !== "object" || Array.isArray(agent)) return null;
  return mark((agent as Record<string, unknown>).id);
}

/** What the open editor does about the draft on disk. */
export type WatchStep = "reload" | "wait" | "none";

/**
 * Open the new draft when the editor is idle (every change of its own on disk, nothing being dragged, rendered or
 * exported); wait while it is not; nothing for the draft it opened, or for a draft with no mark (the editor's own).
 */
export function watchStep(onDisk: unknown, opened: string | null, idle: boolean): WatchStep {
  const found = mark(onDisk);
  if (!found || found === opened) return "none";
  return idle ? "reload" : "wait";
}
