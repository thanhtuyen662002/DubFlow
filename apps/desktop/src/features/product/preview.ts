/**
 * The live 9:16 preview: the chosen template drawn in HTML at the engine's
 * 1080×1920 coordinates (the page scales it down), with the first photo or
 * clip, the background, the name, price, highlight cards and a caption.
 */
import {
  anchorStyle, ASS_EM, cardTexts, cardTimes, inkStyle, LAYOUT, priceStart, safeStack, type PriceDisplay, type SafeStack, type TextPlace,
} from "./layout.ts";
import type { Focus, Template } from "./model.ts";
import { banTinPlaces, ctaPlace, ctaShown, ctaText, type CtaPosition, type Look } from "./sound_look.ts";
import {
  classicPlace, classicWordsAt, hasMarks, isDefaultSubtitles, kineticFrame, SUBTITLES, type KineticFrame, type SubtitleOptions,
} from "./subtitles.ts";

export type PreviewState = {
  template: Template;
  name: string;
  price: string;
  features: readonly string[];
  /** The caption shown now (a placeholder when there is no script yet). */
  caption: string;
  /** The first photo or clip in the video; `url` is null while it loads or when it cannot be shown. */
  media: { url: string | null; label: string } | null;
  /** The chosen background; `box` says whether it fills the panel or the whole frame. */
  background: { url: string | null; width: number; height: number; focus: Focus; box: "panel" | "frame" } | null;
  /** Where the mock playback is, for the card on screen. */
  timeMs: number;
  totalMs: number;
  /** Bản tin's colours (#1113); absent or null, its own. */
  look?: Look | null;
  /** The CTA label (#1113); absent or null when it is off. */
  cta?: { text: string; position: CtaPosition } | null;
  /** "Hiệu ứng phụ đề" (#1141) and the script it plays (with its `**marks**`); absent, the plain caption above. */
  subtitles?: SubtitleOptions | null;
  script?: string;
  /** "Hiển thị giá" (#1168); absent, from the start as before. */
  priceDisplay?: PriceDisplay;
  /** Toàn màn hình's "Vùng an toàn 9:16" (#1168); absent, the places of before. */
  safeArea?: boolean;
  /** Shade what TikTok, Reels and Shorts cover (#1168). */
  guide?: boolean;
};

export type PreviewLayers = { base: string; card: string; caption: string };

const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

export function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ESCAPES[character]);
}

/** Text the way the engine's ASS keeps it: one line of words, no override braces. */
function plain(value: string): string {
  return value.replace(/\\/g, "/").replace(/\{/g, "(").replace(/\}/g, ")").replace(/\s+/g, " ").trim();
}

function text(place: TextPlace, value: string, className = ""): string {
  if (!plain(value)) return "";
  return `<div class="pv-text ${className}" style="${anchorStyle(place)}"><span style="${inkStyle(place)}">${escapeHtml(plain(value))}</span></div>`;
}

function picture(url: string | null, focus: Focus, label: string): string {
  return url
    ? `<img src="${escapeHtml(url)}" alt="" draggable="false" style="object-position: ${(focus.x * 100).toFixed(2)}% ${(focus.y * 100).toFixed(2)}%">`
    : `<span class="pv-missing">${escapeHtml(label)}</span>`;
}

function backgroundLayer(state: PreviewState): string {
  const background = state.background;
  if (!background) return "";
  const top = background.box === "panel" ? LAYOUT.templates["ban-tin"].media : 0;
  return `<div class="pv-bg" data-box="${background.box}" style="top: ${top}px; height: ${LAYOUT.height - top}px" title="Kéo để chọn phần ảnh giữ lại">`
    + `${picture(background.url, background.focus, "Đang tải ảnh nền…")}</div>`;
}

function mediaLayer(state: PreviewState, height: number): string {
  const media = state.media;
  const inner = media ? picture(media.url, { x: 0.5, y: 0.5 }, media.label) : `<span class="pv-missing">Chưa có ảnh hoặc clip</span>`;
  return `<div class="pv-media" style="height: ${height}px">${inner}</div>`;
}

/** The current highlight card for Chỉ chữ, or "" for the other templates and when there is nothing to show. */
function cardLayer(state: PreviewState): string {
  if (state.template !== "chi-chu") return "";
  const layout = LAYOUT.templates["chi-chu"];
  const { cards } = cardTexts(state.name, state.features);
  const slots = cardTimes(cards.length, state.totalMs);
  if (!slots.length) return "";
  const time = Math.min(Math.max(0, state.timeMs), state.totalMs - 1);
  const index = Math.max(0, slots.findIndex(([start, end]) => time >= start && time < end));
  const { cardBox: box } = layout;
  const counter = slots.length > 1 ? text(layout.counter, `${index + 1}/${slots.length}`) : "";
  return `<div class="pv-card" data-card="${index}" style="--slide: ${layout.slide.px}px; --slide-ms: ${layout.slide.ms}ms">`
    + `<div class="pv-card-box" style="left: ${box.x}px; top: ${box.y}px; width: ${box.width}px; height: ${box.height}px; border-radius: ${box.radius}px; background: rgba(0, 0, 0, ${box.opacity})"></div>`
    + `<div class="pv-card-box" style="left: ${box.x + box.bar.x}px; top: ${box.y + box.bar.y}px; width: ${box.bar.width}px; height: ${box.bar.height}px; border-radius: ${box.bar.width / 2}px; background: ${box.bar.colour}"></div>`
    + `${counter}${text(layout.card, cards[index])}</div>`;
}

/** A classic caption with its marked words in the highlight colour. */
function richText(place: TextPlace, words: ReadonlyArray<{ text: string; marked: boolean }>, highlight: string): string {
  const shown = words.map((word) => ({ ...word, text: plain(word.text) })).filter((word) => word.text);
  if (!shown.length) return "";
  const inner = shown.map((word) => (word.marked ? `<span style="color: ${highlight}">${escapeHtml(word.text)}</span>` : escapeHtml(word.text))).join(" ");
  return `<div class="pv-text pv-caption" style="${anchorStyle(place)}"><span style="${inkStyle(place)}">${inner}</span></div>`;
}

function rgba(hex: string, opacity: number): string {
  const value = Number.parseInt(hex.slice(1), 16);
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${opacity})`;
}

/** A dynamic style's chunk the way libass draws it: Arial Bold, the outline, the shadow, the box and the animation. */
function kineticHtml(frame: KineticFrame): string {
  const font = `font: 700 ${(frame.size * ASS_EM).toFixed(2)}px/${frame.size}px ${LAYOUT.font}, sans-serif`;
  const shadows: string[] = [];
  for (let angle = 0; angle < 360; angle += 45) {
    const radians = (angle * Math.PI) / 180;
    shadows.push(`${(Math.cos(radians) * frame.outline).toFixed(1)}px ${(Math.sin(radians) * frame.outline).toFixed(1)}px 0 ${frame.outlineColour}`);
  }
  shadows.push(`${frame.shadow}px ${frame.shadow}px 0 ${rgba("#000000", frame.shadowOpacity)}`);
  const ink = `text-shadow: ${shadows.join(", ")}`;
  const backdrop = frame.backdrop
    ? `<div class="pv-kbackdrop" style="left: ${frame.backdrop.left}px; top: ${frame.backdrop.top}px; width: ${frame.backdrop.width}px; `
      + `height: ${frame.backdrop.height}px; border-radius: ${frame.backdrop.radius}px; background: ${rgba("#000000", frame.backdrop.opacity)}"></div>`
    : "";
  if (frame.style === "pop_chunk" || frame.style === "slide_fade") {
    const words = frame.words.map((word) => `<span style="color: ${word.colour}">${escapeHtml(plain(word.text))}</span>`).join(" ");
    // the line is centred on the frame, or on the safe area's column (#1168)
    const left = frame.centre === LAYOUT.width / 2 ? "" : `left: ${frame.centre - LAYOUT.width / 2 + 100}px; `;
    return `${backdrop}<div class="pv-kline pv-k-${frame.style}" data-key="${frame.key}" style="${left}top: ${frame.y}px; ${font}; ${ink}">${words}</div>`;
  }
  const box = frame.box
    ? `<div class="pv-kbox" style="left: ${frame.box.left.toFixed(1)}px; top: ${frame.box.top.toFixed(1)}px; width: ${frame.box.width}px; `
      + `height: ${frame.box.height}px; border-radius: ${frame.box.radius}px; background: ${frame.box.colour}`
      + (frame.box.from ? `; --dx: ${(frame.box.from.left - frame.box.left).toFixed(1)}px; --sx: ${(frame.box.from.width / frame.box.width).toFixed(3)}` : "")
      + `"></div>` : "";
  const words = frame.words.map((word) => {
    const flat = frame.style === "word_box" && word.on;
    return `<span class="pv-kw${word.on ? " on" : ""}" style="left: ${word.x.toFixed(1)}px; top: ${frame.y}px; color: ${word.colour}; ${font}; `
      + `${flat ? "text-shadow: none" : ink}; --pop: ${frame.pop}">${escapeHtml(plain(word.text))}</span>`;
  }).join("");
  return `<div class="pv-kinetic pv-k-${frame.style}" data-key="${frame.key}">${backdrop}${box}${words}</div>`;
}

/** The caption layer: the plain caption of before, or the chosen subtitle style playing the script. */
function captionLayer(state: PreviewState, place: TextPlace, safe: SafeStack | null): string {
  const options = state.subtitles ?? null;
  const script = state.script ?? "";
  if (!options || (isDefaultSubtitles(options) && !hasMarks(script))) return text(place, state.caption, "pv-caption");
  if (options.style === "classic") {
    const layout = LAYOUT.templates["ban-tin"];
    const panel = state.template === "ban-tin" ? state.look?.panel ?? layout.panel : null;
    const chosen = classicPlace(place, options, state.template, layout.outlined.caption, panel);
    const words = script.trim() ? classicWordsAt(script, state.timeMs, state.totalMs) : null;
    return words ? richText(chosen, words, options.highlight_color) : text(chosen, state.caption, "pv-caption");
  }
  const band = safe ? { kineticBottom: safe.kineticBottom, x: LAYOUT.safe.x } : null;
  const frame = kineticFrame(script.trim() ? script : state.caption, options, state.template, state.timeMs, state.totalMs, band);
  return frame ? kineticHtml(frame) : "";
}

/** The CTA label over everything, like the render's layer 4, while it shows. */
function ctaLayer(state: PreviewState, safe: SafeStack | null): string {
  const cta = state.cta;
  if (!cta || !ctaText(cta.text) || !ctaShown(cta.position, state.timeMs, state.totalMs)) return "";
  const look = state.template === "ban-tin" ? state.look ?? null : null;
  return text(ctaPlace(cta.position, state.template, look, safe), ctaText(cta.text), `pv-cta pv-cta-${cta.position}`);
}

/** The price over the video's end (#1168 "ending"), fading in like the render's `\fad`. */
function timedPrice(state: PreviewState, place: TextPlace): string {
  const start = priceStart(state.priceDisplay ?? "always", state.totalMs);
  if (start === null || state.timeMs < start) return "";
  return text(place, state.price, "pv-price-end").replace('style="', `style="--fade: ${LAYOUT.price.fadeMs}ms; `);
}

/** The parts of the frame TikTok, Reels and Shorts cover with their own buttons and text (#1168). */
function guideLayer(): string {
  return LAYOUT.safe.covered.map((box) => `<div class="pv-covered" style="left: ${box.x}px; top: ${box.y}px; width: ${box.width}px; height: ${box.height}px">`
    + `<span>${escapeHtml((box as { label?: string }).label ?? "")}</span></div>`).join("");
}

/** The preview as three layers, so a new card or caption does not redraw (and re-animate) the rest. */
export function previewLayers(state: PreviewState): PreviewLayers {
  const parts: string[] = [];
  let caption: TextPlace;
  let price: TextPlace;
  const display = state.priceDisplay ?? "always";
  const hasCtaBottom = !!state.cta && !!ctaText(state.cta.text) && state.cta.position === "bottom";
  const safe = state.template === "toan-man-hinh" && state.safeArea ? safeStack(display !== "hidden" && !!plain(state.price), hasCtaBottom) : null;
  if (state.template === "ban-tin") {
    const layout = LAYOUT.templates["ban-tin"];
    const look = state.look ?? null;
    const places = banTinPlaces(look, Boolean(state.background));
    parts.push(`<div class="pv-fill" style="background: ${look?.panel ?? layout.panel}"></div>`, backgroundLayer(state), mediaLayer(state, layout.media),
      `<div class="pv-fill" style="top: ${layout.strip.y}px; height: ${layout.strip.height}px; background: ${look?.accent ?? layout.strip.colour}"></div>`,
      text(places.title, state.name));
    caption = places.caption;
    price = layout.price;
  } else if (state.template === "toan-man-hinh") {
    const layout = LAYOUT.templates["toan-man-hinh"];
    parts.push(mediaLayer(state, layout.media), text(layout.title, state.name));
    caption = safe ? safe.caption : layout.caption;
    price = safe?.price ?? layout.price;
  } else {
    const layout = LAYOUT.templates["chi-chu"];
    parts.push(`<div class="pv-fill" style="background: linear-gradient(180deg, ${layout.gradient[0]}, ${layout.gradient[1]})"></div>`);
    if (state.background) parts.push(backgroundLayer(state), `<div class="pv-fill pv-scrim" style="background: rgba(0, 0, 0, ${layout.scrim})"></div>`);
    parts.push(text(layout.title, cardTexts(state.name, state.features).title));
    caption = layout.caption;
    price = layout.price;
  }
  // a price from the start stays in the base layer as before; one over the end comes and goes with the time
  if (display === "always") parts.push(text(price, state.price));
  const timed = display === "always" ? "" : timedPrice(state, price);
  return {
    base: parts.join(""), card: cardLayer(state),
    caption: timed + captionLayer(state, caption, safe) + ctaLayer(state, safe) + (state.guide ? guideLayer() : ""),
  };
}
