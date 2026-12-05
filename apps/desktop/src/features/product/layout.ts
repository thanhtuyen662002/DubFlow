/**
 * The engine's template layout for the live preview. `layout.json` is printed
 * by `python -m engine.dubflow.product.layout`; tests/product checks it still
 * matches the engine, so the preview and the render share every position.
 */
import data from "./layout.json" with { type: "json" };
import type { Template } from "./model.ts";

export type TextPlace = {
  x: number; y: number; size: number; colour: string; bold: boolean; align: number; wrap: number;
  box: { colour: string; opacity: number; pad: number } | null;
  outline: number;
  /** The outline's colour when it is not black (#1113: a dark name on Bản tin's panel gets a white one). */
  outlineColour?: string;
  shadow: { offset: number; opacity: number } | null;
};
type Box = { x: number; y: number; width: number; height: number };

export type Layout = {
  width: number; height: number; font: string; fullFrameRatio: number;
  templates: {
    "ban-tin": {
      media: number; panel: string; accent: string; minContrast: number; strip: { y: number; height: number; colour: string };
      background: { panel: [number, number]; frame: [number, number] };
      title: TextPlace; caption: TextPlace; price: TextPlace; outlined: { title: TextPlace; caption: TextPlace };
    };
    "toan-man-hinh": { media: number; title: TextPlace; caption: TextPlace; price: TextPlace };
    "chi-chu": {
      media: number; gradient: [string, string]; scrim: number; background: { frame: [number, number] };
      cardBox: Box & { radius: number; opacity: number; bar: Box & { colour: string } };
      minCardMs: number; slide: { px: number; ms: number };
      title: TextPlace; card: TextPlace; counter: TextPlace; price: TextPlace; caption: TextPlace;
    };
  };
  /** Nhãn CTA (#1113): at the bottom all along, or in the middle over the last `endMs`. */
  cta: { endMs: number; fadeMs: number; maxChars: number; bottom: Record<Template, TextPlace>; end: Record<Template, TextPlace> };
  /** "Hiển thị giá" (#1168): from the start, over the last `endMs` (a quarter of a video under four times that), or never. */
  price: { displays: PriceDisplay[]; endMs: number; endShare: number; fadeMs: number };
  /** Toàn màn hình's 9:16 safe area (#1168): every text stacked inside it, keyed "<price shown><CTA at the bottom>" as 0/1. */
  safe: {
    bottom: number; right: number; left: number; gap: number; x: number; rise: number; covered: Box[];
    stacks: Record<"11" | "10" | "01" | "00", SafeStack>;
  };
};
export type PriceDisplay = "always" | "ending" | "hidden";
export type SafeStack = { caption: TextPlace; price: TextPlace | null; cta: TextPlace | null; ctaEnd: TextPlace; kineticBottom: number };

/** When the price comes on (ms), or null when it never shows (`layout.price_start`). */
export function priceStart(display: PriceDisplay, durationMs: number): number | null {
  if (display === "hidden") return null;
  if (display === "always") return 0;
  const window = durationMs < LAYOUT.price.endShare * LAYOUT.price.endMs ? Math.floor(durationMs / LAYOUT.price.endShare) : LAYOUT.price.endMs;
  return Math.max(0, durationMs - window);
}

/** The safe area's stack for a video with or without a price and a bottom CTA. */
export function safeStack(price: boolean, ctaBottom: boolean): SafeStack {
  return LAYOUT.safe.stacks[`${price ? 1 : 0}${ctaBottom ? 1 : 0}` as "11"];
}

export const LAYOUT = data as unknown as Layout;

/**
 * libass sizes Arial so its ascent plus descent (2288 of 2048 font units)
 * equals the ASS font size; CSS sizes the em square. A line is `size` tall.
 */
export const ASS_EM = 2048 / 2288;

/** Inline CSS for the block holding one text item, anchored like ASS `\an` at (x, y). */
export function anchorStyle(place: TextPlace): string {
  const row = Math.floor((place.align - 1) / 3); // 0 bottom, 1 middle, 2 top
  const column = (place.align - 1) % 3; // 0 left, 1 centre, 2 right
  const shift = row === 2 ? "0" : row === 1 ? "-50%" : "-100%";
  const left = column === 1 ? place.x - place.wrap / 2 : column === 0 ? place.x : place.x - place.wrap;
  const width = column === 1 ? `width: ${place.wrap}px; ` : "";
  return `left: ${left}px; top: ${place.y}px; ${width}transform: translateY(${shift}); text-align: ${["left", "center", "right"][column]}; `
    + `font: ${place.bold ? 700 : 400} ${(place.size * ASS_EM).toFixed(2)}px/${place.size}px ${LAYOUT.font}, sans-serif; color: ${place.colour}`;
}

function rgba(hex: string, opacity: number): string {
  const value = Number.parseInt(hex.slice(1), 16);
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${opacity})`;
}

/** Inline CSS for the text itself: the opaque box, the outline and the drop shadow libass draws. */
export function inkStyle(place: TextPlace): string {
  const shadows: string[] = [];
  if (place.outline) {
    for (let angle = 0; angle < 360; angle += 45) {
      const radians = (angle * Math.PI) / 180;
      shadows.push(`${(Math.cos(radians) * place.outline).toFixed(1)}px ${(Math.sin(radians) * place.outline).toFixed(1)}px 0 ${place.outlineColour ?? "#000"}`);
    }
  }
  if (place.shadow) shadows.push(`${place.shadow.offset}px ${place.shadow.offset}px 0 ${rgba("#000000", place.shadow.opacity)}`);
  const box = place.box
    ? `background: ${rgba(place.box.colour, place.box.opacity)}; padding: ${place.box.pad}px; box-decoration-break: clone; -webkit-box-decoration-break: clone; `
    : "";
  return `${box}text-shadow: ${shadows.join(", ") || "none"}`;
}

/** Equal slots for the highlight cards, each at least `minCardMs`; like `layout.card_times`. */
export function cardTimes(count: number, durationMs: number, minCardMs = LAYOUT.templates["chi-chu"].minCardMs): Array<[number, number]> {
  const shown = count && durationMs > 0 ? Math.min(count, Math.max(1, Math.floor(durationMs / minCardMs))) : 0;
  return Array.from({ length: shown }, (_, index) => [Math.floor((durationMs * index) / shown), Math.floor((durationMs * (index + 1)) / shown)]);
}

/** What the template shows as cards (Chỉ chữ): the highlights, or the name when there are none. */
export function cardTexts(name: string, features: readonly string[]): { title: string; cards: string[] } {
  const clean = (value: string) => value.replace(/\s+/g, " ").trim();
  const cards = features.map(clean).filter(Boolean);
  const title = clean(name);
  return !cards.length && title ? { title: "", cards: [title] } : { title, cards };
}

/** One caption: at most two lines in the template, like the engine's 48-character captions. */
export const MAX_CAPTION_CHARS = 48;

/** A script as the captions the engine would show, split at sentences and clauses. */
export function captionChunks(script: string): string[] {
  const chunks: string[] = [];
  for (const sentence of script.match(/[^.!?…\n]+[.!?…]*/g) ?? []) {
    const text = sentence.replace(/\s+/g, " ").trim();
    if (!/[\p{L}\p{N}]/u.test(text)) continue;
    let current = "";
    for (const word of text.split(" ")) {
      const candidate = current ? `${current} ${word}` : word;
      if (candidate.length <= MAX_CAPTION_CHARS || !current) current = candidate;
      else {
        chunks.push(current);
        current = word;
      }
    }
    if (current) chunks.push(current);
  }
  return chunks;
}

/** Where the preview's media fills, from the top: 1200 rows, the whole frame, or nothing. */
export function mediaHeight(template: Template): number {
  return LAYOUT.templates[template].media;
}
