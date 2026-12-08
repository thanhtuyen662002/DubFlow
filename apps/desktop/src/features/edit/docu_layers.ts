/**
 * A documentary opened as layers (Issue #525): what its film burns in (number
 * cards, English captions, the music bed) and what the editor puts back in
 * the draft once the film is rendered clean. A film the auto mix made (#1026)
 * comes back as the layered draft of ADR-0063 instead: every music span,
 * ambience and cue, the cards, the captions and the act and scene markers.
 */
import { calloutTexts, drawnScenes, type Callout, type OpenDocuRun } from "../docu/model.ts";
import { filmLanguage } from "../docu/language.ts";

export type Burned = { graphics: boolean; captions: boolean; music: string; sfx?: boolean; layered?: boolean };
/** What docu_layers answers: what was burned before, the kept bed, and the full render kept for a layered draft. */
export type Split = Burned & { bed: string | null; music_path?: string | null; full?: string | null };
/** What the reopened draft gets. */
export type Layers = { texts: Callout[]; burnCaptions: boolean; bed: string | null };

/** What the last render burned in, or null when the picture is already clean. */
export function burned(open: OpenDocuRun | null): Burned | null {
  const overlays = open?.render.status?.state === "COMPLETED" ? open.render.status.overlays : undefined;
  if (!overlays) return null;
  const music = overlays.music && overlays.music !== "none" ? overlays.music : "none";
  // the auto mix reports each of its sounds, so its sound effects come back as layers too
  const layered = overlays.mix === "auto";
  const sfx = layered && overlays.sfx === true;
  if (!overlays.graphics && !overlays.captions && music === "none" && !sfx) return null;
  return layered ? { graphics: overlays.graphics, captions: overlays.captions, music, sfx, layered } : { graphics: overlays.graphics, captions: overlays.captions, music };
}

/** "số liệu, phụ đề và nhạc nền". */
export function burnedWords(value: Burned): string {
  const parts = [value.graphics ? "số liệu" : "", value.captions ? "phụ đề" : "", value.music !== "none" ? "nhạc nền" : "",
    value.sfx ? "tiếng động" : ""].filter(Boolean);
  return parts.length > 1 ? `${parts.slice(0, -1).join(", ")} và ${parts.at(-1)}` : parts[0] ?? "";
}

/** The number cards as Chữ texts (only those the film drew: none where a slide or a route map shows the figure), the
 * captions as burned Phụ đề, the bed as a sound. */
export function layersFrom(open: OpenDocuRun | null, split: Split): Layers {
  const texts = split.graphics && open
    ? calloutTexts(open.script, open.narration.timeline, [], { graphics: true, skip: drawnScenes(open.visual.plan), language: filmLanguage(open.spec) }) : [];
  return { texts, burnCaptions: split.captions, bed: split.bed };
}
