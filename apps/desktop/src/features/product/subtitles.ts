/**
 * Hiệu ứng phụ đề (#1141) on the Bán hàng page, the Mẫu card and the live preview. The engine
 * (`engine/dubflow/product/subtitles.py`) draws the five styles with libass; this side stores the choice in
 * `product.json` (`subtitle_options`, like `product_project.rs::subtitle_options`), sends it with the render request and
 * chunks, times and places the words the same way for the preview, from the numbers in `layout.json`
 * (`tests/product/fixtures/subtitle_chunks.json` holds both sides to the same chunks).
 */
import { LAYOUT, captionChunks, type TextPlace } from "./layout.ts";
import { contrast, ink } from "./sound_look.ts";

export type SubtitleStyle = "classic" | "karaoke_pop" | "word_box" | "pop_chunk" | "slide_fade";
export type SubtitlePosition = "auto" | "lower" | "center" | "upper";
/** `subtitle_options` as stored. */
export type SubtitleOptions = {
  style: SubtitleStyle; text_color: string; highlight_color: string; position: SubtitlePosition; font_scale: number; emphasize_keywords: boolean;
  /** "Nền tối mờ sau chữ" (#1168): a translucent black box behind each animated chunk (the classic captions ignore it). */
  backdrop: boolean;
};
/** The render request's `subtitles` (`product.rs::SubtitleOptions`). */
export type SubtitleRequest = {
  style: SubtitleStyle; textColor: string; highlightColor: string; position: SubtitlePosition; fontScale: number; emphasizeKeywords: boolean;
  backdrop?: boolean;
};

type Look = { size: number; minWords: number; maxWords: number; outline: number; shadow: number; grow: number; pop: number; gap: number; pad: number };
type SubtitleData = {
  styles: SubtitleStyle[]; positions: SubtitlePosition[]; defaultText: string; defaultHighlight: string; minScale: number; maxScale: number;
  side: number; em: number; advance: Record<string, number>; fallbackAdvance: number; horn: Record<string, string>;
  looks: Record<Exclude<SubtitleStyle, "classic">, Look>;
  y: Record<string, Record<string, number>>; classicY: Record<string, number>; holdMs: number; popMs: [number, number]; colourMs: number;
  bounce: number[]; slide: number[]; boxMoveMs: number; boxHeight: number; shadowAlpha: number; pauses: Record<string, number>;
  backdrop: { alpha: number; height: number; pad: number; radius: number };
  strong: { outline: number; shadow: number; shadowAlpha: number }; tightFadeMs: number;
  units: string[]; maxKeywordShare: number; maxMarkedRun: number;
  chunkCost: { chunk: number; missing: number; lone: number; insideClause: number };
  clauseEnd: string; strip: string; lead: number; gap: number; tail: number;
};

export const SUBTITLES = (LAYOUT as unknown as { subtitles: SubtitleData }).subtitles;
const D = SUBTITLES;
const SAFE_WIDTH = LAYOUT.width - 2 * D.side;
const UNITS = new Set(D.units);
const DIGITS = "0123456789";
const MARK = "**";

export const SUBTITLE_STYLES: ReadonlyArray<{ id: SubtitleStyle; label: string; description: string }> = [
  { id: "classic", label: "Cổ điển", description: "Phụ đề như trước: tối đa 2 dòng, không hiệu ứng." },
  { id: "karaoke_pop", label: "Nảy sáng từng chữ", description: "3–5 chữ một dòng; chữ đang đọc đổi màu và nảy nhẹ." },
  { id: "word_box", label: "Khung nổi từng chữ", description: "Một khung màu chạy theo chữ đang đọc." },
  { id: "pop_chunk", label: "Bật nảy từng cụm", description: "Mỗi cụm 3–5 chữ bật nảy vào; con số được tô màu." },
  { id: "slide_fade", label: "Trượt mượt", description: "Cụm 4–6 chữ trượt lên và hiện dần." },
];
export const SUBTITLE_POSITIONS: ReadonlyArray<{ id: SubtitlePosition; label: string }> = [
  { id: "auto", label: "Tự động theo mẫu" }, { id: "lower", label: "Phần ba dưới" }, { id: "center", label: "Giữa khung hình" },
  { id: "upper", label: "Phía trên" },
];
export const SUBTITLE_SCALES: ReadonlyArray<{ value: number; label: string }> = [
  { value: 0.85, label: "Nhỏ (85%)" }, { value: 1, label: "Vừa (100%)" }, { value: 1.15, label: "Lớn (115%)" }, { value: 1.3, label: "Rất lớn (130%)" },
];
export const DEFAULT_SUBTITLES: SubtitleOptions = {
  style: "classic", text_color: D.defaultText, highlight_color: D.defaultHighlight, position: "auto", font_scale: 1, emphasize_keywords: true,
  backdrop: false,
};

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function colour(value: unknown): string | null {
  return typeof value === "string" && /^#[0-9a-fA-F]{6}$/.test(value) ? value.toUpperCase() : null;
}

/** 2 decimals, half away from zero (Rust's `f64::round`). */
function round2(value: number): number {
  const scaled = value * 100;
  return (Math.sign(scaled) * Math.floor(Math.abs(scaled) + 0.5)) / 100;
}

export function isSubtitleStyle(value: unknown): value is SubtitleStyle {
  return typeof value === "string" && (D.styles as string[]).includes(value);
}

export function isSubtitlePosition(value: unknown): value is SubtitlePosition {
  return typeof value === "string" && (D.positions as string[]).includes(value);
}

/** `subtitle_options` as stored (`subtitles.py::normalize`): unknown values fall back, the scale is clamped and rounded. */
export function normalizeSubtitleOptions(value: unknown): SubtitleOptions {
  const item = record(value);
  const scale = typeof item.font_scale === "number" && Number.isFinite(item.font_scale)
    ? round2(Math.min(D.maxScale, Math.max(D.minScale, item.font_scale))) : 1;
  return {
    style: isSubtitleStyle(item.style) ? item.style : "classic",
    text_color: colour(item.text_color) ?? D.defaultText,
    highlight_color: colour(item.highlight_color) ?? D.defaultHighlight,
    position: isSubtitlePosition(item.position) ? item.position : "auto",
    font_scale: scale,
    emphasize_keywords: typeof item.emphasize_keywords === "boolean" ? item.emphasize_keywords : true,
    // absent in a project from before #1168: off, as it rendered then
    backdrop: typeof item.backdrop === "boolean" ? item.backdrop : false,
  };
}

/** Whether the captions are the classic ones of before: every value at its default (the backdrop counts only for an
 * animated style, the only ones that draw it). */
export function isDefaultSubtitles(options: SubtitleOptions): boolean {
  const value = normalizeSubtitleOptions(options);
  if (value.style === "classic") value.backdrop = false;
  return (Object.keys(DEFAULT_SUBTITLES) as Array<keyof SubtitleOptions>).every((key) => value[key] === DEFAULT_SUBTITLES[key]);
}

/** The request's `subtitles`: undefined for the classic captions with every value at its default. */
export function subtitleRequest(options: SubtitleOptions): SubtitleRequest | undefined {
  const value = normalizeSubtitleOptions(options);
  if (isDefaultSubtitles(value)) return undefined;
  return {
    style: value.style, textColor: value.text_color, highlightColor: value.highlight_color, position: value.position,
    fontScale: value.font_scale, emphasizeKeywords: value.emphasize_keywords,
    // #1168: sent only when it is on (the classic captions never draw it), so a request of before is unchanged
    ...(value.style !== "classic" && value.backdrop ? { backdrop: true } : {}),
  };
}

/** A render spec's `subtitles` (snake keys, as `product.rs` wrote it) as stored options; the default when absent. */
export function specSubtitles(value: unknown): SubtitleOptions {
  return normalizeSubtitleOptions(value);
}

/** The low-contrast warnings under "Hiệu ứng phụ đề" for Bản tin's panel (`panel` "#RRGGBB"); empty when they read well. */
export function subtitleNotes(options: SubtitleOptions, template: string, panel: string): string[] {
  if (template !== "ban-tin") return [];
  const ratio = (value: number) => value.toFixed(1);
  const minimum = LAYOUT.templates["ban-tin"].minContrast;
  const notes: string[] = [];
  const text = contrast(options.text_color, panel);
  if (text < minimum) {
    notes.push(`Màu chữ phụ đề và màu nền Bản tin tương phản thấp (${ratio(text)}:1): chữ được thêm viền nhưng vẫn khó đọc, nên chọn màu khác.`);
  }
  if (options.style !== "classic" || options.emphasize_keywords) {
    const high = contrast(options.highlight_color, panel);
    if (high < minimum) notes.push(`Màu tô sáng và màu nền Bản tin tương phản thấp (${ratio(high)}:1): từ được tô sáng sẽ khó thấy.`);
  }
  return notes;
}

// ---- **từ khóa** marks -------------------------------------------------------------------------------------------------

function markSpans(text: string): number[] {
  const found: number[] = [];
  let at = text.indexOf(MARK);
  while (at >= 0) {
    found.push(at);
    at = text.indexOf(MARK, at + MARK.length);
  }
  return found.slice(0, found.length - (found.length % 2));
}

export function hasMarks(text: string): boolean {
  return markSpans(text).length > 0;
}

/** The script as the voice reads it and the SRT shows it: without the `**` of its marks. */
export function unmarked(text: string): string {
  const spans = new Set(markSpans(text));
  let out = "";
  for (let at = 0; at < text.length;) {
    if (spans.has(at)) {
      at += MARK.length;
      continue;
    }
    out += text[at];
    at += 1;
  }
  return out;
}

// ---- [display|spoken] (#1153) ------------------------------------------------------------------------------------------
// Captions show `display`, the voice reads `spoken` (engine/dubflow/product/speech.py). The preview shows the display and
// times it by what is read; it does not say numbers in words as VieNeu is given them (its syllable count weighs digits).

const PAIR = /\[([^[\]|\n]+)\|([^[\]|\n]+)\]/g;
const STAND_IN = 0xe000;
const LAST_STAND_IN = 0xf8ff;
const isStandIn = (ch: string): boolean => {
  const code = ch.charCodeAt(0);
  return code >= STAND_IN && code <= LAST_STAND_IN;
};
const squeeze = (value: string): string => value.split(/\s+/u).filter(Boolean).join(" ");

/** A pair's display (marks kept) and spoken part, or null when it is not one (as `speech._pair`). */
function pair(display: string, spoken: string): [string, string] | null {
  const shown = squeeze(display);
  const said = squeeze(unmarked(spoken));
  if (!unmarked(shown).trim() || shown.length > 120 || said.length > 240 || !/[\p{L}\p{N}]/u.test(said)) return null;
  return [shown, said];
}

/** The script as the captions show it: each `[display|spoken]` as its display, with its `**` marks. */
export function shownScript(text: string): string {
  return text.replace(PAIR, (whole: string, display: string, spoken: string) => pair(display, spoken)?.[0] ?? whole);
}

/** The script with each `[display|spoken]` as its spoken part. */
export function spokenScript(text: string): string {
  return text.replace(PAIR, (whole: string, display: string, spoken: string) => pair(display, spoken)?.[1] ?? whole);
}

/** The script's characters (spaces left out) and whether each was marked; the spoken words take their mark in order. */
export class Marks {
  private chars: Array<[string, boolean]> = [];
  private at = 0;

  constructor(text: string) {
    const value = text.normalize("NFC");
    const spans = new Set(markSpans(value));
    let inside = false;
    for (let at = 0; at < value.length;) {
      if (spans.has(at)) {
        inside = !inside;
        at += MARK.length;
        continue;
      }
      const ch = String.fromCodePoint(value.codePointAt(at)!);
      if (!/\s/u.test(ch)) this.chars.push([ch, inside]);
      at += ch.length;
    }
  }

  /** Whether `word` (the next spoken word) was marked; moves past it. */
  take(word: string): boolean {
    let hit = false;
    for (const ch of word.normalize("NFC").replace(/\s/gu, "")) {
      let look = this.at;
      while (look < this.chars.length && this.chars[look][0] !== ch && look - this.at < 12) look += 1;
      if (look < this.chars.length && this.chars[look][0] === ch) {
        hit = hit || this.chars[look][1];
        this.at = look + 1;
      }
    }
    return hit;
  }
}

// ---- widths and words ---------------------------------------------------------------------------------------------------

export function charUnits(ch: string): number {
  if (ch in D.advance) return D.advance[ch];
  const parts = Array.from(ch.normalize("NFD"));
  if (!parts.length || /^\p{M}$/u.test(parts[0])) return 0;
  const base = parts[0];
  if (parts.includes("̛") && base in D.horn) return D.advance[D.horn[base]];
  return D.advance[base] ?? D.fallbackAdvance;
}

export function units(text: string): number {
  let total = 0;
  for (const ch of text.normalize("NFC")) total += charUnits(ch);
  return total;
}

export function px(value: number, size: number): number {
  return value * D.em * size / 1000;
}

function stripChars(value: string, chars: string, left = true): string {
  const points = Array.from(value);
  let start = 0;
  let end = points.length;
  if (left) while (start < end && chars.includes(points[start])) start += 1;
  while (end > start && chars.includes(points[end - 1])) end -= 1;
  return points.slice(start, end).join("");
}

function core(word: string): string {
  return stripChars(word, D.strip);
}

function isNumber(word: string): boolean {
  return Array.from(word).some((ch) => DIGITS.includes(ch));
}

function allDigits(text: string): boolean {
  return text.length > 0 && Array.from(text).every((ch) => DIGITS.includes(ch));
}

export function numberSyllables(digits: string): number {
  let rest = digits.replace(/^0+/, "");
  if (!rest) return 1;
  if (rest.length > 12) return rest.length;
  const triples: string[] = [];
  while (rest) {
    triples.unshift(rest.slice(-3));
    rest = rest.slice(0, -3);
  }
  let count = 0;
  triples.forEach((triple, position) => {
    const leading = position === 0;
    if (Number(triple) === 0) return;
    const [hundreds, tens, ones] = Array.from(triple.padStart(3, "0")).map(Number);
    if (hundreds || !leading) count += 2;
    if (tens >= 2) count += 2;
    else if (tens === 1) count += 1;
    else if (ones && (hundreds || !leading)) count += 1;
    if (ones) count += 1;
    if (position < triples.length - 1) count += 1;
  });
  return count;
}

function numberWordSyllables(text: string): number {
  const points = Array.from(text);
  const slice = (from: number, to: number) => points.slice(from, to).join("");
  let count = 0;
  let letters = 0;
  for (let at = 0; at < points.length;) {
    const ch = points[at];
    if (DIGITS.includes(ch)) {
      let end = at;
      while (end < points.length && (DIGITS.includes(points[end])
        || (".,".includes(points[end]) && allDigits(slice(end + 1, end + 4)) && !allDigits(slice(end + 4, end + 5))))) end += 1;
      const run = slice(at, end);
      const grouped = run.replace(/[.,]/g, "");
      if (/[.,]/.test(run) && run.replace(/,/g, ".").split(".").slice(1).every((part) => part.length === 3)) {
        count += numberSyllables(grouped);
      } else {
        const [whole, ...rest] = run.replace(/,/g, ".").split(".");
        const fraction = rest.join("");
        count += numberSyllables(whole) + (fraction ? 1 + numberSyllables(fraction) : 0);
      }
      at = end;
      continue;
    }
    if (ch === "%") count += 2;
    else if (/\p{L}/u.test(ch)) letters += 1;
    else if (ch === "." || ch === ",") count += 1;
    at += 1;
  }
  return Math.max(1, count + Math.min(letters, 4));
}

/** About how many syllables the voice speaks `word` in (`subtitles.py::syllables`). */
export function syllables(word: string): number {
  const text = core(word).normalize("NFC");
  if (!text) return 0.5;
  if (isNumber(text)) return numberWordSyllables(text);
  const plain = Array.from(text).filter((ch) => /\p{L}/u.test(ch)).join("");
  const length = Array.from(plain).length;
  const ascii = /^[\x00-\x7f]*$/.test(plain);
  if (ascii && /^[A-Z]+$/.test(plain) && length > 1 && length <= 5) return length;
  if (ascii && length > 7) return round2(length / 3);
  return 1 + Math.min(0.3, 0.06 * Math.max(0, length - 3));
}

function closing(word: string): string {
  return stripChars(word, "\"'“”‘’)]", false);
}

export function pause(word: string): number {
  const tail = closing(word);
  return tail ? D.pauses[tail.slice(-1)] ?? 0 : 0;
}

function endsClause(word: string): boolean {
  return D.clauseEnd.includes(closing(word).slice(-1));
}

/** The sentence's words; a token without a letter or digit joins the word before it. */
export function sentenceWords(sentence: string): string[] {
  const words: string[] = [];
  for (const token of sentence.split(/\s+/u).filter(Boolean)) {
    if (/[\p{L}\p{N}\uE000-\uF8FF]/u.test(token) || !words.length) words.push(token);
    else words[words.length - 1] = `${words[words.length - 1]} ${token}`;
  }
  return words;
}

function halfUp(value: number): number {
  return Math.floor(value + 0.5);
}

/** Each word's [start, end] inside the speech from `start` to `end` ms: by syllables, with pauses after clauses. */
export function timeWords(words: readonly string[], start: number, end: number, given?: readonly number[]): Array<[number, number]> {
  if (!words.length) return [];
  const weights = given ? [...given] : words.map(syllables);
  const gaps = [...words.slice(0, -1).map(pause), 0];
  const total = weights.reduce((sum, value) => sum + value, 0) + gaps.reduce((sum, value) => sum + value, 0);
  const span = Math.max(1, end - start);
  const out: Array<[number, number]> = [];
  let cursor = 0;
  weights.forEach((weight, index) => {
    const begin = start + span * cursor / total;
    cursor += weight;
    out.push([halfUp(begin), halfUp(start + span * cursor / total)]);
    cursor += gaps[index];
  });
  return out;
}

// ---- chunks -------------------------------------------------------------------------------------------------------------

function unit(word: string): boolean {
  return UNITS.has(core(word).toLowerCase());
}

/** Word indexes that stay together: a number with its unit, "phần trăm" after a number, a run of marked words. */
export function groups(words: readonly string[], marked?: readonly boolean[]): number[][] {
  const out: number[][] = [];
  for (let index = 0; index < words.length;) {
    const group = [index];
    const after = index + 1;
    if (isNumber(words[index]) && !endsClause(words[index]) && after < words.length && unit(words[after])) {
      group.push(after);
      if (core(words[after]).toLowerCase() === "phần" && !endsClause(words[after]) && after + 1 < words.length
        && core(words[after + 1]).toLowerCase() === "trăm") group.push(after + 1);
    } else if (marked && marked[index]) {
      while (group.length < D.maxMarkedRun && group[group.length - 1] + 1 < words.length && marked[group[group.length - 1] + 1]
        && !endsClause(words[group[group.length - 1]]) && !isNumber(words[group[group.length - 1] + 1])) {
        group.push(group[group.length - 1] + 1);
      }
    }
    out.push(group);
    index = group[group.length - 1] + 1;
  }
  return out;
}

type Dynamic = Exclude<SubtitleStyle, "classic">;

export function fontSize(style: Dynamic, scale: number): number {
  return halfUp(D.looks[style].size * scale);
}

export function limitUnits(style: Dynamic, size: number): number {
  const look = D.looks[style];
  const room = SAFE_WIDTH / look.grow - 2 * look.outline - 2 * look.pad * D.em * size;
  return room * 1000 / (D.em * size);
}

export function gapUnits(style: Dynamic): number {
  return D.advance[" "] + halfUp(D.looks[style].gap * 1000);
}

export function chunkWidth(words: readonly string[], style: Dynamic): number {
  const look = D.looks[style];
  const widths = words.map(units);
  const grow = halfUp((widths.length ? Math.max(...widths) : 0) * (look.pop - 1));
  return widths.reduce((sum, value) => sum + value, 0) + gapUnits(style) * Math.max(0, words.length - 1) + grow;
}

function chunkCost(words: readonly string[], indexes: readonly number[], style: Dynamic, single: boolean): number {
  const look = D.looks[style];
  const count = indexes.length;
  const middle = Math.floor((look.minWords + look.maxWords) / 2);
  let cost = D.chunkCost.chunk + (count - middle) ** 2 + D.chunkCost.missing * Math.max(0, look.minWords - count);
  if (count === 1 && !single) cost += D.chunkCost.lone;
  cost += D.chunkCost.insideClause * indexes.slice(0, -1).filter((index) => endsClause(words[index])).length;
  return cost;
}

/** A sentence's words in chunks (`subtitles.py::chunks`): the cheapest split of fitting chunks, longer ones first on a tie. */
export function chunks(words: readonly string[], style: Dynamic, scale = 1, marked?: readonly boolean[]): number[][] {
  const look = D.looks[style];
  const limit = limitUnits(style, fontSize(style, scale));
  const parts = groups(words, marked);
  const single = words.length === 1;
  const best: Array<[number, number] | null> = new Array(parts.length + 1).fill(null);
  best[0] = [0, 0];
  for (let end = 1; end <= parts.length; end += 1) {
    for (let begin = 0; begin < end; begin += 1) {
      const from = best[begin];
      if (!from) continue;
      const indexes = parts.slice(begin, end).flat();
      if (end - begin > 1 && (indexes.length > look.maxWords || chunkWidth(indexes.map((i) => words[i]), style) > limit)) continue;
      const cost = from[0] + chunkCost(words, indexes, style, single);
      const current = best[end];
      if (!current || cost <= current[0]) best[end] = [cost, begin];
    }
  }
  const out: number[][] = [];
  for (let end = parts.length; end > 0;) {
    const begin = best[end]![1];
    out.unshift(parts.slice(begin, end).flat());
    end = begin;
  }
  return out;
}

/** The chunk's numbers to colour, at most 40 % of its words (a number alone when its unit would go over). */
export function keywords(words: readonly string[], chunk: readonly number[]): number[] {
  const allowed = Math.floor(D.maxKeywordShare * chunk.length);
  const chosen = new Set<number>();
  const inChunk = new Set(chunk);
  for (const group of groups(words)) {
    if (!group.every((index) => inChunk.has(index)) || !isNumber(words[group[0]])) continue;
    if (chosen.size + group.length <= allowed) group.forEach((index) => chosen.add(index));
    else if (chosen.size + 1 <= allowed) chosen.add(group[0]);
    else break;
  }
  return [...chosen].sort((a, b) => a - b);
}

/** The centre x of each word of a chunk centred on the frame. */
export function layoutChunk(words: readonly string[], style: Dynamic, size: number): number[] {
  const widths = words.map((word) => px(units(word), size));
  const gap = px(gapUnits(style), size);
  const total = widths.reduce((sum, value) => sum + value, 0) + gap * Math.max(0, words.length - 1);
  const out: number[] = [];
  let x = LAYOUT.width / 2 - total / 2;
  for (const width of widths) {
    out.push(x + width / 2);
    x += width + gap;
  }
  return out;
}

/** Toàn màn hình's 9:16 safe area (#1168) the preview draws: the bottom of the dynamic captions' band and the centre of
 * the safe column (`layout.Safe`). */
export type SafeBand = { kineticBottom: number; x: number };

export function kineticY(template: string, position: SubtitlePosition, safe: SafeBand | null = null, size = 0): number {
  if (safe && template === "toan-man-hinh" && (position === "auto" || position === "lower")) {
    return safe.kineticBottom - halfUp((LAYOUT as unknown as { safe: { rise: number } }).safe.rise * size);
  }
  const ys = D.y[template] ?? D.y["ban-tin"];
  return ys[position] ?? ys.auto;
}

/** "Nền tối mờ sau chữ" behind a chunk centred on (x, y), like `subtitles.backdrop_box`. */
export function backdropBox(words: readonly string[], style: Dynamic, size: number, x: number, y: number): { left: number; top: number; width: number; height: number; radius: number } {
  const width = halfUp(px(chunkWidth(words, style), size) * D.looks[style].grow + 2 * D.backdrop.pad * size);
  const height = halfUp(D.backdrop.height * size);
  return { left: halfUp(x - width / 2), top: y - Math.floor(height / 2), width, height, radius: halfUp(height * D.backdrop.radius) };
}

// ---- the preview ----------------------------------------------------------------------------------------------------------

function sentencesOf(script: string): string[] {
  return (script.match(/[^.!?…\n]+[.!?…]*/g) ?? []).map((item) => item.replace(/\s+/g, " ").trim())
    .filter((item) => /[\p{L}\p{N}\uE000-\uF8FF]/u.test(item));
}

/** The sentences' words as shown, each with the syllables it takes to read: a `[display|spoken]` takes its spoken
 * part's, shared between the words it shows (as `subtitles.line_words`). */
function shownWords(script: string): Array<{ words: string[]; weights: number[] }> {
  const pieces: Array<[string, string]> = [];
  const masked = unmarked(script).replace(PAIR, (whole: string, display: string, spoken: string) => {
    const found = pair(display, spoken);
    if (!found || STAND_IN + pieces.length > LAST_STAND_IN) return whole;
    pieces.push([unmarked(found[0]), found[1]]);
    return String.fromCharCode(STAND_IN + pieces.length - 1);
  });
  const expand = (text: string, spoken: boolean) => [...text].map((ch) => (isStandIn(ch) ? pieces[ch.charCodeAt(0) - STAND_IN][spoken ? 1 : 0] : ch)).join("");
  return sentencesOf(masked).map((sentence) => {
    const words: string[] = [];
    const weights: number[] = [];
    for (const word of sentenceWords(sentence)) {
      if (![...word].some(isStandIn)) {
        words.push(word);
        weights.push(syllables(word));
        continue;
      }
      const shown = sentenceWords(expand(word, false));
      const read = expand(word, true).split(/\s+/u).filter(Boolean).reduce((sum, part) => sum + syllables(part), 0);
      for (const part of shown) {
        words.push(part);
        weights.push(read / shown.length);
      }
    }
    return { words, weights };
  });
}

type TimedWord = { text: string; start: number; end: number; marked: boolean };

/** The script's sentences with each word's time in a narration of about `totalMs` (lead, sentences by weight, gaps, tail).
 * The words are those the captions show (`[display|spoken]` as its display), timed by what is read. */
export function previewWords(script: string, totalMs: number): TimedWord[][] {
  const marks = new Marks(shownScript(script));
  const said = shownWords(script);
  const sentences = said.map((item) => item.words);
  const weights = said.map(({ words, weights: own }) => own.reduce((sum, value) => sum + value, 0) + words.slice(0, -1).reduce((sum, word) => sum + pause(word), 0));
  const spoken = Math.max(sentences.length * 200, totalMs - D.lead - D.tail - D.gap * Math.max(0, sentences.length - 1));
  const sum = weights.reduce((total, value) => total + value, 0) || 1;
  let cursor = D.lead;
  return sentences.map((words, index) => {
    const length = Math.round(spoken * weights[index] / sum);
    const times = timeWords(words, cursor, cursor + length, said[index].weights);
    cursor += length + D.gap;
    return words.map((word, at) => ({ text: word, start: times[at][0], end: times[at][1], marked: marks.take(word) }));
  });
}

export type KineticWord = { text: string; x: number; colour: string; on: boolean };
export type KineticFrame = {
  style: Dynamic; y: number; size: number; outline: number; outlineColour: string; shadow: number; pop: number;
  /** The x the chunk is centred on: the frame's middle, or the safe area's column (#1168). */
  centre: number;
  /** The shadow's opacity (#1168: darker in Toàn màn hình's safe area). */
  shadowOpacity: number;
  /** "Nền tối mờ sau chữ" (#1168) behind the chunk, or null. */
  backdrop: { left: number; top: number; width: number; height: number; radius: number; opacity: number } | null;
  /** Which chunk is on screen: a new key starts its entrance again. */
  key: string;
  words: KineticWord[];
  /** word_box: the box under the spoken word, and where it moves in from. */
  box: { left: number; top: number; width: number; height: number; radius: number; colour: string; ink: string; from: { left: number; width: number } | null } | null;
};

/** What a dynamic style shows at `timeMs` of a preview `totalMs` long (null between chunks). */
export function kineticFrame(script: string, options: SubtitleOptions, template: string, timeMs: number, totalMs: number,
  safe: SafeBand | null = null): KineticFrame | null {
  if (options.style === "classic") return null;
  const style = options.style;
  const look = D.looks[style];
  const size = fontSize(style, options.font_scale);
  // #1168: Toàn màn hình's safe area centres the captions in its column and draws them stronger
  const inSafe = safe !== null && template === "toan-man-hinh";
  const centre = inSafe ? safe.x : LAYOUT.width / 2;
  const shift = centre - LAYOUT.width / 2;
  const y = kineticY(template, options.position, inSafe ? safe : null, size);
  const sentences = previewWords(script, totalMs);
  const starts: Array<{ s: number; chunk: number[]; start: number }> = [];
  sentences.forEach((sentence, s) => {
    const words = sentence.map((word) => word.text);
    for (const chunk of chunks(words, style, options.font_scale, sentence.map((word) => word.marked))) starts.push({ s, chunk, start: sentence[chunk[0]].start });
  });
  for (let position = 0; position < starts.length; position += 1) {
    const { s, chunk, start } = starts[position];
    const sentence = sentences[s];
    const last = sentence[chunk[chunk.length - 1]].end;
    const following = position + 1 < starts.length ? starts[position + 1].start : totalMs;
    const end = Math.max(start + 10, Math.min(following - last < D.holdMs ? following : last + D.holdMs, totalMs));
    if (timeMs < start || timeMs >= end) continue;
    const words = sentence.map((word) => word.text);
    const coloured = new Set([...(options.emphasize_keywords ? keywords(words, chunk) : []), ...chunk.filter((index) => sentence[index].marked)]);
    const xs = layoutChunk(chunk.map((index) => words[index]), style, size).map((x) => x + shift);
    const ons = chunk.map((index) => sentence[index].start);
    const offs = [...ons.slice(1), end];
    const active = ons.findIndex((on, k) => timeMs >= on && timeMs < offs[k]);
    const perWord = style === "karaoke_pop" || style === "word_box";
    const frame: KineticFrame = {
      style, y, centre, size, outline: look.outline + (inSafe ? D.strong.outline : 0), outlineColour: ink(options.text_color),
      shadow: look.shadow + (inSafe ? D.strong.shadow : 0),
      shadowOpacity: Number((1 - (inSafe ? D.strong.shadowAlpha : D.shadowAlpha) / 255).toFixed(3)),
      backdrop: options.backdrop
        ? { ...backdropBox(chunk.map((index) => words[index]), style, size, centre, y), opacity: Number((1 - D.backdrop.alpha / 255).toFixed(3)) }
        : null,
      pop: look.pop, key: `${s}-${chunk[0]}${perWord ? `-${active}` : ""}`,
      words: chunk.map((index, k) => ({
        text: words[index], x: xs[k], on: perWord && k === active,
        colour: (perWord && k === active) || coloured.has(index) ? options.highlight_color : options.text_color,
      })),
      box: null,
    };
    if (style === "word_box" && active >= 0) {
      const width = (k: number) => Math.max(1, halfUp(px(units(words[chunk[k]]), size) + 2 * look.pad * D.em * size));
      const height = halfUp(size * D.boxHeight);
      frame.box = {
        left: xs[active] - width(active) / 2, top: frame.y - height / 2, width: width(active), height, radius: halfUp(height * 0.28),
        colour: options.highlight_color, ink: ink(options.highlight_color),
        from: active > 0 ? { left: xs[active - 1] - width(active - 1) / 2, width: width(active - 1) } : null,
      };
      frame.words[active].colour = frame.box.ink;
    }
    return frame;
  }
  return null;
}

/** The classic caption's place with the chosen colour, size and (Toàn màn hình) position, like `_classic_track`. */
export function classicPlace(base: TextPlace, options: SubtitleOptions, template: string, outlinedCaption: TextPlace | null, panel: string | null): TextPlace {
  let place = base;
  if (template === "toan-man-hinh" && options.position in D.classicY) place = { ...place, y: D.classicY[options.position], align: 5 };
  // (`base` is the safe area's caption when it is on, #1168: its x and margins carry over to center and upper)
  if (template === "ban-tin" && outlinedCaption && panel && !place.outline
    && contrast(options.text_color, panel) < LAYOUT.templates["ban-tin"].minContrast) {
    place = { ...outlinedCaption, outlineColour: ink(options.text_color) };
  }
  return { ...place, colour: options.text_color, size: halfUp(place.size * options.font_scale) };
}

/** The classic caption at `timeMs`: its words and which are marked (the preview's captions, `layout.captionChunks`). */
export function classicWordsAt(script: string, timeMs: number, totalMs: number): Array<{ text: string; marked: boolean }> | null {
  const shown = shownScript(script);
  const captions = captionChunks(unmarked(shown));
  if (!captions.length) return null;
  const marks = new Marks(shown);
  const marked = captions.map((caption) => caption.split(" ").map((word) => ({ text: word, marked: marks.take(word) })));
  const length = captions.reduce((sum, caption) => sum + caption.length, 0);
  let at = (timeMs / totalMs) * length;
  for (let index = 0; index < captions.length; index += 1) {
    at -= captions[index].length;
    if (at < 0) return marked[index];
  }
  return marked[marked.length - 1];
}

// ---- the controls (the Bán hàng page and the Mẫu card) --------------------------------------------------------------

const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const escape = (value: string) => value.replace(/[&<>"']/g, (ch) => ESCAPES[ch]);

/** The "Hiệu ứng phụ đề" group; its elements' ids start with `prefix` ("product-subtitle", "tpl-subtitle"). */
export function subtitleControlsHtml(prefix: string): string {
  const styles = SUBTITLE_STYLES.map((item) => `<button type="button" role="radio" aria-checked="false" data-style="${item.id}">`
    + `<span class="product-subtitle-sample" data-sample="${item.id}" aria-hidden="true"><i>Giá</i> <i>chỉ</i> <i>99k</i></span>`
    + `<b>${escape(item.label)}</b><span class="hint">${escape(item.description)}</span></button>`).join("");
  const positions = SUBTITLE_POSITIONS.map((item) => `<option value="${item.id}">${escape(item.label)}</option>`).join("");
  return `<span class="product-label">Hiệu ứng phụ đề</span>`
    + `<div id="${prefix}-styles" class="product-subtitle-styles" role="radiogroup" aria-label="Kiểu phụ đề">${styles}</div>`
    + `<div class="product-subtitle-row">`
    + `<label>Màu chữ <input id="${prefix}-text" type="color" value="#ffffff" /></label>`
    + `<label>Màu tô sáng <input id="${prefix}-highlight" type="color" value="#ffd400" /></label>`
    + `<label>Vị trí <select id="${prefix}-position" aria-label="Vị trí phụ đề">${positions}</select></label>`
    + `<label>Cỡ chữ <select id="${prefix}-scale" aria-label="Cỡ chữ phụ đề"></select></label>`
    + `<button id="${prefix}-reset" class="link" type="button">Mặc định</button></div>`
    + `<label class="product-check"><input id="${prefix}-keywords" type="checkbox" checked /> Tự động tô màu con số &amp; từ khóa</label>`
    + `<label class="product-check"><input id="${prefix}-backdrop" type="checkbox" /> Nền tối mờ sau chữ</label>`
    + `<p class="hint">Muốn tô sáng một cụm từ, viết nó giữa hai dấu sao trong kịch bản, ví dụ <code>**giảm 50%**</code>. `
    + `Giọng đọc và file phụ đề .srt bỏ dấu sao. Muốn phụ đề hiện một kiểu mà giọng đọc một kiểu, viết `
    + `<code>[chữ hiện|cách đọc]</code>, ví dụ <code>[Baseus|Bây sớt]</code>. Giá, số và đơn vị viết bằng số (169K, 15%, 65W) `
    + `thì phụ đề hiện số, giọng VieNeu đọc thành chữ.</p>`
    + `<p id="${prefix}-hint" class="hint" role="status"></p>`;
}

function control<T extends HTMLElement>(root: ParentNode, id: string): T {
  const found = root.querySelector<T>(`#${id}`);
  if (!found) throw new Error(`missing #${id}`);
  return found;
}

/** The group's choice. */
export function readSubtitleControls(prefix: string, root: ParentNode = document): SubtitleOptions {
  const chosen = root.querySelector<HTMLElement>(`#${prefix}-styles [aria-checked="true"]`)?.dataset.style;
  return normalizeSubtitleOptions({
    style: chosen, text_color: control<HTMLInputElement>(root, `${prefix}-text`).value,
    highlight_color: control<HTMLInputElement>(root, `${prefix}-highlight`).value,
    position: control<HTMLSelectElement>(root, `${prefix}-position`).value,
    font_scale: Number(control<HTMLSelectElement>(root, `${prefix}-scale`).value),
    emphasize_keywords: control<HTMLInputElement>(root, `${prefix}-keywords`).checked,
    backdrop: control<HTMLInputElement>(root, `${prefix}-backdrop`).checked,
  });
}

/** The group showing `options` for `template` (Bản tin's `panel` for the contrast warning). */
export function showSubtitleControls(prefix: string, value: SubtitleOptions, template: string, panel: string, root: ParentNode = document): void {
  const options = normalizeSubtitleOptions(value);
  for (const button of root.querySelectorAll<HTMLElement>(`#${prefix}-styles [data-style]`)) {
    button.setAttribute("aria-checked", String(button.dataset.style === options.style));
  }
  const set = (input: HTMLInputElement | HTMLSelectElement, next: string) => {
    if (input.value !== next) input.value = next;
  };
  set(control<HTMLInputElement>(root, `${prefix}-text`), options.text_color.toLowerCase());
  set(control<HTMLInputElement>(root, `${prefix}-highlight`), options.highlight_color.toLowerCase());
  const scale = control<HTMLSelectElement>(root, `${prefix}-scale`);
  const scales = SUBTITLE_SCALES.some((item) => item.value === options.font_scale) ? SUBTITLE_SCALES
    : [...SUBTITLE_SCALES, { value: options.font_scale, label: `${Math.round(options.font_scale * 100)}%` }].sort((a, b) => a.value - b.value);
  const html = scales.map((item) => `<option value="${item.value}">${escape(item.label)}</option>`).join("");
  if (scale.innerHTML !== html) scale.innerHTML = html;
  set(scale, String(options.font_scale));
  const position = control<HTMLSelectElement>(root, `${prefix}-position`);
  set(position, options.position);
  position.disabled = template !== "toan-man-hinh";
  control<HTMLInputElement>(root, `${prefix}-keywords`).checked = options.emphasize_keywords;
  const backdrop = control<HTMLInputElement>(root, `${prefix}-backdrop`);
  backdrop.checked = options.backdrop;
  backdrop.disabled = options.style === "classic";
  backdrop.closest("label")?.setAttribute("title", options.style === "classic"
    ? "Chỉ các kiểu phụ đề động có nền tối mờ (phụ đề Cổ điển của mẫu Toàn màn hình đã có hộp nền riêng)."
    : "Hộp đen mờ sau mỗi cụm chữ để chữ trắng và từ tô sáng nổi rõ trên nền trắng hoặc rối mắt.");
  control<HTMLElement>(root, `${prefix}-styles`).dataset.template = template;
  control<HTMLElement>(root, `${prefix}-reset`).hidden = isDefaultSubtitles(options);
  const where = template === "ban-tin" ? "Mẫu Bản tin: phụ đề nằm trong khung dưới, giữa tên và giá."
    : template === "chi-chu" ? "Mẫu Chỉ chữ: phụ đề nằm dưới ô giá." : "";
  const about = SUBTITLE_STYLES.find((item) => item.id === options.style)?.description ?? "";
  control<HTMLElement>(root, `${prefix}-hint`).textContent = [about, where, ...subtitleNotes(options, template, panel)].filter(Boolean).join(" ");
}

/** Calls `changed` with the new choice whenever the user changes the group. */
export function wireSubtitleControls(prefix: string, changed: (options: SubtitleOptions) => void, root: ParentNode = document): void {
  control<HTMLElement>(root, `${prefix}-styles`).addEventListener("click", (event) => {
    const button = (event.target as HTMLElement).closest<HTMLElement>("[data-style]");
    if (!button) return;
    const before = readSubtitleControls(prefix, root);
    for (const item of root.querySelectorAll<HTMLElement>(`#${prefix}-styles [data-style]`)) item.setAttribute("aria-checked", String(item === button));
    const next = readSubtitleControls(prefix, root);
    // #1168: picking an animated style over Toàn màn hình's footage turns the backdrop on (it can be turned off again)
    const template = control<HTMLElement>(root, `${prefix}-styles`).dataset.template;
    if (before.style === "classic" && next.style !== "classic" && template === "toan-man-hinh") next.backdrop = true;
    changed(next);
  });
  for (const name of ["text", "highlight"]) control<HTMLInputElement>(root, `${prefix}-${name}`).addEventListener("input", () => changed(readSubtitleControls(prefix, root)));
  for (const name of ["position", "scale", "keywords", "backdrop"]) control<HTMLElement>(root, `${prefix}-${name}`).addEventListener("change", () => changed(readSubtitleControls(prefix, root)));
  // the backdrop is a choice of its own: "Mặc định" keeps it
  control<HTMLElement>(root, `${prefix}-reset`).addEventListener("click", () => changed({ ...DEFAULT_SUBTITLES, backdrop: readSubtitleControls(prefix, root).backdrop }));
}
