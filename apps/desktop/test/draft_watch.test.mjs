import assert from "node:assert/strict";
import { DRAFT_WATCH_MS, draftMark, watchStep } from "../src/features/edit/draft_watch.ts";

// A layered draft make_edit_draft installed while the film is open (ADR-0063, Issue #1074).
const MARK = "layers-1796233246746";

// The mark of the draft the editor opened.
assert.equal(draftMark({ schema_version: 4, agent: { id: MARK, saved: "2026-12-03T00:00:00+00:00", by: "make_edit_draft" } }), MARK);
assert.equal(draftMark({ schema_version: 4 }), null, "the editor's own save carries no mark");
assert.equal(draftMark({ agent: { id: "mcp-20261128-100000-eeeeeeee" } }), null, "an inbox edit (ADR-0059) is not a layered draft");
assert.equal(draftMark({ agent: { id: "layers-1; rm" } }), null);
assert.equal(draftMark({ agent: [MARK] }), null);
assert.equal(draftMark(null), null);
assert.equal(draftMark([{ agent: { id: MARK } }]), null);

// A new mark on disk opens the new draft once the editor is idle; never the same one twice.
assert.equal(watchStep(MARK, null, true), "reload");
assert.equal(watchStep(MARK, "layers-1796230000000", true), "reload", "a newer layered draft over an older one");
assert.equal(watchStep(MARK, null, false), "wait", "not while a change of the user's is still being saved");
assert.equal(watchStep(MARK, MARK, true), "none", "the draft it opened");
assert.equal(watchStep(null, MARK, true), "none", "the editor saved over it: its own draft");
assert.equal(watchStep("layers-x", null, true), "none");
assert.equal(watchStep(undefined, null, true), "none");
assert.ok(DRAFT_WATCH_MS >= 1000 && DRAFT_WATCH_MS <= 10_000);
console.log("draft watch ok");
