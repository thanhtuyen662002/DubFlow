import assert from "node:assert/strict";
import {
  changedCuts, changedFlags, changedScenes, cutAt, cutEnd, cutLength, cutsFrom, edgeRange, firstOfScene, removeCut, replaceFootage, setCutCover,
  setSourceCover, sourceHue, SOURCE_HUES, slicesRequest, swapCuts, trimEdge,
} from "../src/features/edit/docu_cuts.ts";

// Issue #630: every planned slice of a documentary as its own cut.
const status = { plan: { duration: 12, sources: [{ id: "src_01", duration: 20 }, { id: "src_02", duration: 5 }], scenes: [
  { scene_id: "sc_001", start: 0, end: 8, slices: [
    { source_id: "src_01", start: 1, end: 5, at: 0, tier: 0 },
    { source_id: "src_02", start: 0, end: 4, at: 4, tier: 0, cover: { band: { top: 0.8, bottom: 0.9, share: 1 }, logos: [[0.1, 0.1, 0.2, 0.2]] } }] },
  { scene_id: "sc_002", start: 8, end: 12, slices: [{ source_id: "src_01", start: 10, end: 14, at: 8, tier: 0, kind: "map", ref: "g1" }] },
] } };
const plan = cutsFrom(status);
assert.equal(plan.cuts.length, 3);
assert.deepEqual(plan.cuts[0], { scene: "sc_001", from: ["sc_001", 0], source: "src_01", start: 1, at: 0, kind: null, cover: null,
  motion: null, ownMotion: false, speed: null, ownSpeed: false, step: false, span: null });
assert.deepEqual(plan.cuts[1].cover, { band: { top: 0.8, bottom: 0.9 }, logos: [[0.1, 0.1, 0.2, 0.2]] });
assert.equal(plan.cuts[2].kind, "map");
assert.equal(cutsFrom({ plan: null }), null);
assert.equal(cutsFrom({ plan: { sources: [], scenes: [] } }), null);
assert.equal(cutEnd(plan, 0), 4);
assert.equal(cutEnd(plan, 1), 8, "the last cut of a scene ends with it");
assert.equal(cutLength(plan, 2), 4);
assert.equal(cutAt(plan, 5), 1);
assert.equal(cutAt(plan, 8), 2);
assert.ok(firstOfScene(plan, 0) && !firstOfScene(plan, 1) && firstOfScene(plan, 2));

// Trim: only inside the scene, neither cut shorter than 0.5 s or longer than its footage (src_02 is 5 s).
assert.equal(edgeRange(plan, 0), null);
assert.equal(edgeRange(plan, 2), null, "a scene's first cut follows the narration");
assert.deepEqual(edgeRange(plan, 1), { min: 3, max: 7.5 });
const trimmed = trimEdge(plan, 1, 6);
assert.equal(trimmed.cuts[1].at, 6);
assert.equal(trimmed.cuts[1].start, 2, "the footage stays where it was in the film");
assert.equal(cutLength(trimmed, 0), 6);
assert.equal(trimEdge(plan, 1, 1).cuts[1].at, 3, "kept in range");
assert.equal(trimEdge(plan, 0, 3), plan, "no left edge to move");
assert.equal(plan.cuts[1].at, 4, "the plan itself is not changed");

// Swap: each keeps its place and length; the footage (and its own cover) moves.
const swapped = swapCuts(plan, 0, 1);
assert.equal(swapped.cuts[0].source, "src_02");
assert.equal(swapped.cuts[0].at, 0);
assert.deepEqual(swapped.cuts[0].from, ["sc_001", 1]);
assert.ok(swapped.cuts[0].cover && !swapped.cuts[1].cover);
assert.equal(swapCuts(trimmed, 0, 1), null, "6 s of slot is longer than the 5 s source");
assert.equal(swapCuts(plan, 1, 1), null);
const map = swapCuts(plan, 0, 2);
assert.equal(map.cuts[0].kind, "map");

// Remove: the cut before takes the time; a scene's first cut gives it to the next; a scene's only cut stays.
const removed = removeCut(plan, 1);
assert.equal(removed.cuts.length, 2);
assert.equal(cutLength(removed, 0), 8);
const first = removeCut(plan, 0);
assert.equal(first, null, "src_02 (5 s) cannot fill the 8 s scene");
const longer = removeCut(replaceFootage(plan, 1, "src_01", 12), 0);
assert.equal(longer.cuts[0].at, 0);
assert.equal(longer.cuts[0].start, 8, "starts earlier in its footage");
assert.equal(removeCut(plan, 2), null);

// Replace: other footage, kept inside its source; a generated picture becomes footage.
const replaced = replaceFootage(plan, 0, "src_01", 19);
assert.equal(replaced.cuts[0].start, 16);
assert.equal(replaceFootage(plan, 2, "src_01", 0).cuts[2].kind, null);
assert.equal(replaceFootage(plan, 0, "src_09", 0), null);
assert.equal(replaceFootage(trimmed, 0, "src_02", 0), null);

// Own cover, the changed scenes and the request.
const covered = setCutCover(trimmed, 0, { band: null, logos: [[0.5, 0.5, 0.1, 0.1]] });
assert.deepEqual(changedScenes(plan, covered), ["sc_001"]);
assert.equal(changedCuts(plan, covered), 2);
assert.equal(changedCuts(plan, removed), 2, "one cut removed, the one before it longer");
assert.deepEqual(changedFlags(plan, removed), [true, false]);
assert.deepEqual(changedScenes(plan, plan), []);
assert.deepEqual(slicesRequest(covered, ["sc_001"]), [{ scene_id: "sc_001", slices: [
  { from: ["sc_001", 0], source_id: "src_01", start: 1, at: 0, cover: { band: null, logos: [[0.5, 0.5, 0.1, 0.1]] } },
  { from: ["sc_001", 1], source_id: "src_02", start: 2, at: 6, cover: { band: { top: 0.8, bottom: 0.9 }, logos: [[0.1, 0.1, 0.2, 0.2]] } }] }]);
assert.equal(setCutCover(covered, 0, null).cuts[0].cover, null);

// A cover for every cut of one source at once (Oscar 2026-11-08: "chỉnh riêng" or "ảnh hưởng các lát còn lại").
const shared = setSourceCover(plan, "src_01", { band: null, logos: [[0.2, 0.2, 0.1, 0.1]] });
assert.deepEqual(shared.cuts[0].cover, { band: null, logos: [[0.2, 0.2, 0.1, 0.1]] });
assert.equal(shared.cuts[1].cover, plan.cuts[1].cover, "another source keeps its cover");
assert.equal(shared.cuts[2].cover, null, "a generated picture has no cover");
assert.notEqual(shared.cuts[0].cover, setSourceCover(plan, "src_01", shared.cuts[0].cover).cuts[0].cover, "each cut gets its own copy");
assert.equal(setSourceCover(shared, "src_01", null).cuts[0].cover, null);
// One colour per source.
assert.equal(sourceHue(plan, "src_01"), SOURCE_HUES[0]);
assert.equal(sourceHue(plan, "src_02"), SOURCE_HUES[1]);
assert.notEqual(sourceHue(plan, "src_01"), sourceHue(plan, "src_02"));

console.log("docu_cuts tests passed");

// #1203: a still's motion and a footage cut's speed; a tutorial step keeps its planned speed and hold until changed.
{
  const { MOTION_NAMES, MOTION_PRESETS, SPEED_RANGE, reads, setCutMotion, setCutSpeed } = await import("../src/features/edit/docu_cuts.ts");
  const tutorial = cutsFrom({ plan: { duration: 12, sources: [{ id: "src_01", duration: 30, kind: "screen" }, { id: "src_02", duration: 10, kind: "still" }, { id: "src_03", duration: 9 }], scenes: [
    { scene_id: "sc_001", start: 0, end: 6, slices: [{ source_id: "src_01", start: 4, end: 10, at: 0, duration: 4, speed: 1.5, step: true }] },
    { scene_id: "sc_002", start: 6, end: 12, slices: [{ source_id: "src_02", start: 0, end: 3, at: 6, motion: { preset: "pan_left", amount: 0.2, ease: "smooth" } },
      { source_id: "src_03", start: 2, end: 5, at: 9 }] }] } });
  assert.deepEqual(tutorial.kinds, { src_01: "screen", src_02: "still" });
  const [step, picture, video] = tutorial.cuts;
  assert.deepEqual([step.speed, step.step, step.span, step.ownSpeed], [1.5, true, 6, false]);
  assert.deepEqual([picture.motion, picture.ownMotion, video.motion, video.speed, video.step, video.span], [{ preset: "pan_left", amount: 0.2, ease: "smooth" }, false, null, null, false, null]);
  assert.equal(reads(step, 4), 6, "a step reads its range, then holds");
  assert.equal(reads(step, 3), 4.5);
  assert.equal(reads(video, 3), 3);
  // Unchanged, nothing new is sent: the engine keeps the planned motion, speed and hold.
  assert.deepEqual(slicesRequest(tutorial, ["sc_001", "sc_002"]).flatMap(scene => scene.slices.map(item => Object.keys(item).sort().join(","))),
    ["at,cover,from,source_id,start", "at,cover,from,source_id,start", "at,cover,from,source_id,start"]);
  // A still's own motion keeps the planned strength.
  assert.equal(MOTION_PRESETS.length, Object.keys(MOTION_NAMES).length);
  const moved = setCutMotion(tutorial, 1, "zoom_out");
  assert.deepEqual(moved.cuts[1].motion, { preset: "zoom_out", amount: 0.2, ease: "smooth" });
  assert.deepEqual(setCutMotion(tutorial, 1, "none").cuts[1].motion, { preset: "none", ease: "smooth" });
  assert.deepEqual(changedScenes(tutorial, moved), ["sc_002"]);
  assert.deepEqual(slicesRequest(moved, ["sc_002"])[0].slices[0].motion, { preset: "zoom_out", amount: 0.2, ease: "smooth" });
  assert.equal(setCutMotion(tutorial, 1, "spin"), null);
  // A footage cut's own speed: sent, the step hold dropped; 1 plays it as filmed; too fast for its source is refused.
  const faster = setCutSpeed(tutorial, 2, 2);
  assert.deepEqual([faster.cuts[2].speed, faster.cuts[2].ownSpeed, faster.cuts[2].start], [2, true, 2]);
  assert.equal(slicesRequest(faster, ["sc_002"])[0].slices[1].speed, 2);
  assert.equal(setCutSpeed(tutorial, 2, 3).cuts[2].start, 0, "9 s of a 9 s source: it starts earlier");
  assert.equal(setCutSpeed(tutorial, 2, 3.5), null, "10.5 s of a 9 s source");
  const asFilmed = setCutSpeed(tutorial, 0, 1);
  assert.deepEqual([asFilmed.cuts[0].speed, asFilmed.cuts[0].step, asFilmed.cuts[0].ownSpeed], [null, false, true]);
  assert.equal(slicesRequest(asFilmed, ["sc_001"])[0].slices[0].speed, 1);
  assert.equal(setCutSpeed(tutorial, 1, 2), null, "a still has no speed");
  assert.equal(setCutSpeed(tutorial, 0, SPEED_RANGE[1] + 0.5), null);
  assert.equal(setCutSpeed(tutorial, 0, SPEED_RANGE[0] - 0.1), null);
  // Other footage plays as filmed; swapping moves the speed and the motion with their footage.
  const other = replaceFootage(faster, 2, "src_01", 0);
  assert.deepEqual([other.cuts[2].speed, other.cuts[2].ownSpeed], [null, false]);
  const swapped = swapCuts(tutorial, 1, 2);
  assert.deepEqual([swapped.cuts[1].source, swapped.cuts[1].motion, swapped.cuts[2].motion], ["src_03", null, { preset: "pan_left", amount: 0.2, ease: "smooth" }]);
  console.log("docu cut motion and speed tests passed");
}
