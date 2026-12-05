/**
 * Âm thanh, màu Bản tin và nhãn CTA on the Bán hàng page (#1113). Each follows the engine (`render.py`, `layout.py`):
 * off, Bản tin's own colours and no label send nothing new, so the render is exactly the one before.
 */
import { LAYOUT, type PriceDisplay, type SafeStack, type TextPlace } from "./layout.ts";
import type { CoverStyle } from "../edit/cover.ts";
import type { CleanFootage } from "./clean.ts";
import { isImage, type MediaItem, type ProductSpec, type Template } from "./model.ts";
import { subtitleRequest, type SubtitleRequest } from "./subtitles.ts";

/** A clip's own sound is at most 30 % (`render.MAX_CLIP_SOUND`). */
export const MAX_CLIP_SOUND_PERCENT = 30;
export const DEFAULT_PANEL = LAYOUT.templates["ban-tin"].panel;
export const DEFAULT_ACCENT = LAYOUT.templates["ban-tin"].accent;
/** Below this contrast the name or the captions get an outline (`layout.MIN_CONTRAST`). */
export const MIN_CONTRAST = LAYOUT.templates["ban-tin"].minContrast;
export const CTA_MAX_CHARS = LAYOUT.cta.maxChars;
/** No emoji: the font of the render and of the preview may draw one differently. */
export const CTA_DEFAULT_TEXT = "Link mua ở bình luận";

export type CtaPosition = "bottom" | "end";
export const CTA_POSITIONS: ReadonlyArray<{ id: CtaPosition; label: string }> = [
  { id: "bottom", label: "Góc dưới khung hình, suốt video" },
  { id: "end", label: "Giữa khung hình, 3 giây cuối" },
];

export type Look = { panel: string; accent: string };
export type CtaChoice = { enabled: boolean; text: string; position: CtaPosition };
export type AudioRequest = { ducking: boolean; clipVolumes: number[] };
export type LookRequest = { panelColor: string; accentColor: string };
export type CtaRequest = { text: string; position: CtaPosition };

export function isCtaPosition(value: unknown): value is CtaPosition {
  return value === "bottom" || value === "end";
}

/** "#RRGGBB" in capitals, or null. */
export function hexColour(value: unknown): string | null {
  return typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value) ? value.toUpperCase() : null;
}

/** WCAG relative luminance of "#RRGGBB". */
export function luminance(hex: string): number {
  const value = Number.parseInt(hex.slice(1), 16);
  const channel = (byte: number) => {
    const c = byte / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel((value >> 16) & 255) + 0.7152 * channel((value >> 8) & 255) + 0.0722 * channel(value & 255);
}

/** WCAG contrast ratio of two colours, 1–21. */
export function contrast(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

/** Black or white, whichever reads better on `fill`. */
export function ink(fill: string): string {
  return contrast(fill, "#000000") >= contrast(fill, "#FFFFFF") ? "#000000" : "#FFFFFF";
}

/** The page's colours as the render uses them: null for Bản tin's own (or a malformed value). */
export function lookOf(panel: string, accent: string): Look | null {
  const [p, a] = [hexColour(panel), hexColour(accent)];
  if (!p || !a || (p === DEFAULT_PANEL && a === DEFAULT_ACCENT)) return null;
  return { panel: p, accent: a };
}

/** The low-contrast warnings under the colours (`layout.look_notes`); empty when they read well. */
export function lookNotes(look: Look | null): string[] {
  if (!look) return [];
  const ratio = (value: number) => value.toFixed(1);
  const notes: string[] = [];
  const title = contrast(look.accent, look.panel);
  if (title < MIN_CONTRAST) notes.push(`Màu chữ nổi và màu nền tương phản thấp (${ratio(title)}:1): tên sản phẩm được thêm viền.`);
  const caption = contrast("#FFFFFF", look.panel);
  if (caption < MIN_CONTRAST) notes.push(`Phụ đề trắng trên màu nền tương phản thấp (${ratio(caption)}:1): phụ đề được thêm viền.`);
  return notes;
}

/** Bản tin's name and caption in `look`'s colours (`layout.ban_tin_places`): outlined over a low-contrast panel. */
export function banTinPlaces(look: Look | null, outlined: boolean): { title: TextPlace; caption: TextPlace } {
  const layout = LAYOUT.templates["ban-tin"];
  const base = outlined ? layout.outlined : layout;
  if (!look) return { title: base.title, caption: base.caption };
  const title = outlined || contrast(look.accent, look.panel) < MIN_CONTRAST ? layout.outlined.title : layout.title;
  return {
    title: { ...title, colour: look.accent, ...(title.outline ? { outlineColour: ink(look.accent) } : {}) },
    caption: contrast("#FFFFFF", look.panel) < MIN_CONTRAST ? layout.outlined.caption : base.caption,
  };
}

/** Where the CTA label sits (`layout.cta_place`): filled with Bản tin's accent (else gold), inked black or white. */
export function ctaPlace(position: CtaPosition, template: Template, look: Look | null, safe: SafeStack | null = null): TextPlace {
  // Toàn màn hình's safe area (#1168) moves both: the bottom one into its stack, the end one into its column
  const place = safe && template === "toan-man-hinh" ? (position === "bottom" ? safe.cta ?? safe.ctaEnd : safe.ctaEnd) : LAYOUT.cta[position][template];
  const fill = look && template === "ban-tin" ? look.accent : place.box?.colour ?? DEFAULT_ACCENT;
  return { ...place, colour: ink(fill), box: place.box ? { ...place.box, colour: fill } : null };
}

/** Whether the CTA shows at `timeMs` of `totalMs`: all along at the bottom, the last 3 s in the middle. */
export function ctaShown(position: CtaPosition, timeMs: number, totalMs: number): boolean {
  return position === "bottom" || timeMs >= Math.max(0, totalMs - LAYOUT.cta.endMs);
}

/** The label's text as the render shows it: one line of at most 80 characters. */
export function ctaText(value: string): string {
  return [...value.replace(/\s+/g, " ").trim()].slice(0, CTA_MAX_CHARS).join("").trim();
}

/** A clip's level in percent: its own when set, else the page's; a photo has no sound. */
export function clipPercent(item: MediaItem, global: number): number {
  if (isImage(item.path)) return 0;
  const own = typeof item.sfx === "number" && Number.isFinite(item.sfx) ? Math.round(item.sfx * 100) : null;
  return Math.min(MAX_CLIP_SOUND_PERCENT, Math.max(0, own ?? Math.round(global)));
}

/** The request's `audio`: undefined when ducking is off and no clip in the video is heard (or for "Chỉ chữ"). */
export function audioRequest(ducking: boolean, globalPercent: number, media: readonly MediaItem[], template: Template): AudioRequest | undefined {
  const used = template === "chi-chu" ? [] : media.filter((item) => item.video);
  const levels = used.map((item) => clipPercent(item, globalPercent) / 100);
  const heard = levels.some((level) => level > 0);
  if (!ducking && !heard) return undefined;
  return { ducking, clipVolumes: heard ? levels : [] };
}

/** The request's `look`: undefined for Bản tin's own colours or another template. */
export function lookRequest(template: Template, look: Look | null): LookRequest | undefined {
  return template === "ban-tin" && look ? { panelColor: look.panel, accentColor: look.accent } : undefined;
}

/** The request's `cta`: undefined when it is off or has no text. */
export function ctaRequest(choice: CtaChoice): CtaRequest | undefined {
  const text = ctaText(choice.text);
  return choice.enabled && text ? { text, position: choice.position } : undefined;
}

/**
 * What Mẫu sends again when it makes a video once more (the options the earlier render was made with, `ProductSpec`), for
 * the photos and clips it now has: a clip keeps its sound and a photo its cover, whatever its new place; one added is
 * silent and not covered.
 */
export function rerenderOptions(spec: ProductSpec): {
  audio?: AudioRequest; look?: LookRequest; cta?: CtaRequest; cleanFootage?: CleanFootage; subtitles?: SubtitleRequest;
  priceDisplay?: PriceDisplay; safeArea?: boolean;
} {
  const visuals = spec.template === "chi-chu" ? [] : spec.visuals;
  const levels = visuals.map((path) => (isImage(path) ? 0 : Math.min(MAX_CLIP_SOUND_PERCENT / 100, Math.max(0, spec.sounds[path] ?? 0))));
  const heard = levels.some((level) => level > 0);
  const ducking = spec.ducking && spec.music !== null;
  const cta = spec.cta ? ctaRequest({ enabled: true, ...spec.cta }) : undefined;
  const look = lookRequest(spec.template, spec.look ? lookOf(spec.look.panel, spec.look.accent) : null);
  const clean = spec.clean && visuals.length ? {
    mode: spec.clean.mode, ...(spec.clean.coverStyle ? { coverStyle: spec.clean.coverStyle as unknown as CoverStyle } : {}),
    photos: visuals.flatMap((path, index) => (isImage(path) && spec.clean!.photos.includes(path) ? [index] : [])),
  } as CleanFootage : undefined;
  const subtitles = subtitleRequest(spec.subtitles);
  return {
    ...(ducking || heard ? { audio: { ducking, clipVolumes: heard ? levels : [] } } : {}),
    ...(look ? { look } : {}), ...(cta ? { cta } : {}), ...(clean ? { cleanFootage: clean } : {}), ...(subtitles ? { subtitles } : {}),
    // #1168: each sent only away from its old default
    ...(spec.priceDisplay !== "always" ? { priceDisplay: spec.priceDisplay } : {}),
    ...(spec.safeArea && spec.template === "toan-man-hinh" ? { safeArea: true } : {}),
  };
}

/** The line under "Tiếng gốc của clip"; `music` says whether the video has background music. */
export function soundHint(music: boolean, ducking: boolean, globalPercent: number, media: readonly MediaItem[], template: Template): string {
  const clips = template === "chi-chu" ? [] : media.filter((item) => item.video && !isImage(item.path));
  const heard = clips.filter((item) => clipPercent(item, globalPercent) > 0).length;
  const parts = music ? [ducking ? "Nhạc nền tự nhỏ lại khi có giọng đọc và nhỏ dần ở giây cuối." : "Nhạc nền giữ một mức suốt video."] : [];
  parts.push(template === "chi-chu" ? "Mẫu “Chỉ chữ” không có clip."
    : !clips.length ? "Chưa có clip nào trong video."
      : heard ? `${heard}/${clips.length} clip giữ tiếng gốc (tối đa ${MAX_CLIP_SOUND_PERCENT}%; ảnh không có tiếng; đổi riêng từng clip ở ô “Tiếng” trên clip).`
        : "Tiếng gốc của clip đang tắt; đổi riêng từng clip ở ô “Tiếng” trên clip.");
  return parts.join(" ");
}

/** The per-clip choices: the page's level, or a level of its own (one the project already has is kept). */
export function clipSoundOptions(own: number | null | undefined): Array<{ value: string; label: string }> {
  const levels = [0, 10, 20, 30];
  const current = typeof own === "number" && Number.isFinite(own) ? Math.round(own * 100) : null;
  if (current !== null && !levels.includes(current)) levels.push(current);
  return [{ value: "", label: "Tiếng: chung" },
    ...levels.sort((a, b) => a - b).map((level) => ({ value: String(level), label: level ? `Tiếng: ${level}%` : "Tiếng: tắt" }))];
}
