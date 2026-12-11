import type { QueueJob } from "../queue/model.ts";
import type { TextLook } from "../edit/model.ts";
import { ENGLISH, WORDS_PER_MINUTE, fitsLanguage, type FilmLanguage } from "./language.ts";

export const CHAPTER_ORDER = ["HOOK", "PROBLEM", "ENGINEERING_SOLUTION", "CRITICAL_EVALUATION"] as const;
export type ChapterType = typeof CHAPTER_ORDER[number];
export const CHAPTER_NAMES: Record<ChapterType, string> = {
  HOOK: "Mở đầu gây tò mò", PROBLEM: "Vấn đề", ENGINEERING_SOLUTION: "Giải pháp kỹ thuật", CRITICAL_EVALUATION: "Đánh giá",
};
export const CHAPTER_SHARES: Record<ChapterType, number> = {
  HOOK: 0.07, PROBLEM: 0.20, ENGINEERING_SOLUTION: 0.50, CRITICAL_EVALUATION: 0.23,
};
// clean (ADR-0062): every slice cropped to its own text-free window of the source, nothing covered.
export const FRAMING_PRESETS = ["none", "letterbox_235", "overscan_108", "clean"] as const;
export type FramingPreset = typeof FRAMING_PRESETS[number];
export const MOODS = ["cinematic_tension_drone", "epic_build", "curious_pulse", "reflective_ambient", "hopeful_rise", "dark_suspense",
  "dark_engineering", "outro_open_loop"] as const;
export const AMBIENT_SFX = ["wind_high_altitude", "heavy_machinery_hum", "water_turbine_roar", "data_beeps", "construction_site", "city_traffic", "flowing_water", "rain", "crowd_murmur", "industrial_metal",
  "desert_wind_sand", "electrical_hv_hum", "underground_cavern_rumble", "server_room_cooling", "ocean_waves_offshore", "steel_bridge_creak", "steam_pressure_hiss", "sub_zero_ice_crack"] as const;
export type Mood = typeof MOODS[number];
export type AmbientSfx = typeof AMBIENT_SFX[number];

export type DocuSource =
  | { kind: "job"; outputPath: string; title: string }
  | { kind: "file"; video: string; subtitles: string | null; title: string }
  /** A still picture (#1203, ADR-0071): its description is its only source line. */
  | { kind: "image"; image: string; description: string | null; title: string };
export type DocuRequest = {
  title: string; topic: string; targetMinutes: number; cinematicFramingPreset: FramingPreset;
  burnEndCredits: boolean; sources: DocuSource[]; outputRoot: string | null;
  /** The film's language (#1185): "en" or "de". */
  filmLanguage: FilmLanguage;
};
export type SourceForm = {
  kind: "job" | "file" | "image"; outputPath?: string; video?: string; subtitles?: string; image?: string; description?: string; title: string;
  /** What the page knows of a file from a licensed archive (shown in the list; the engine reads it again from info.json). */
  licence?: string; creator?: string;
};
export type DocuJob = Pick<QueueJob, "id" | "displayName" | "outputPath" | "status">;
/** ``kind``: "still" for a picture (its ``image``), "screen" for a screen recording; absent for a video. */
export type DocuSpecSource = {
  id: string; title: string; video: string; transcript: string; origin_url: string | null; credit: unknown | null;
  kind?: "still" | "screen"; image?: string;
};
export type DocuSpec = {
  schema_version: 1; title: string; topic: string; target_minutes: number; cinematic_framing_preset: FramingPreset;
  burn_end_credits: boolean; sources: DocuSpecSource[];
  /** "de" for a German film (#1183); absent for English, as in every earlier project. */
  language?: "de";
};
export type QuantityFact = { text: string; dimension: string; si: number; imperial: string | null; comparisons: string[] };
export type ContextSegment = {
  seg_id: string; start: number; end: number; original_text: string; extracted_keywords: string[]; quantities: QuantityFact[];
};
export type SourceContext = { schema_version?: number; source_id: string; title: string; video_path: string; duration: number; segments: ContextSegment[] };
export type SourceRef = { source_id: string; start: number; end: number };
// STEP (#1201): a tutorial step, a large banner for the whole scene (title: the instruction, value: the step number).
export const GRAPHIC_TYPES = ["METRIC_CALLOUT", "LOWER_THIRD", "LABEL", "CHART", "ROUTE", "STEP"] as const;
export type GraphicType = typeof GRAPHIC_TYPES[number];
export const GRAPHIC_NAMES: Record<GraphicType, string> = {
  METRIC_CALLOUT: "Thẻ số liệu", LOWER_THIRD: "Dòng chú thích dưới", LABEL: "Nhãn", CHART: "Biểu đồ", ROUTE: "Bản đồ lộ trình",
  STEP: "Bước hướng dẫn",
};
/** A chart's or a route's data (ADR-0070; the engine's limits are in engine/dubflow/docu/charts.py). */
export const CHART_STYLES = ["line", "bar", "table"] as const;
export type ChartStyle = typeof CHART_STYLES[number];
export const CHART_STYLE_NAMES: Record<ChartStyle, string> = { line: "Đường", bar: "Cột", table: "Bảng" };
export const ROUTE_MODES = ["road", "rail", "ship", "flight", "walk"] as const;
export type RouteMode = typeof ROUTE_MODES[number];
export const ROUTE_MODE_NAMES: Record<RouteMode, string> = { road: "Đường bộ", rail: "Đường sắt", ship: "Đường biển", flight: "Đường bay", walk: "Đi bộ" };
export const CHART_LIMITS = { points: { line: 12, bar: 8 }, minPoints: 2, columns: [2, 4], rows: [2, 6], stops: [2, 8], label: 40, unit: 24, cell: 40, stop: 40 } as const;
export type ChartPoint = { label: string; value: number };
export type ChartData = { style: "line" | "bar"; unit?: string; points: ChartPoint[] } | { style: "table"; columns: string[]; rows: string[][] };
export type RouteStop = { name: string; lat: number; lng: number };
export type RouteData = { mode: RouteMode; stops: RouteStop[] };
export type OnScreenGraphic = { type: GraphicType; title: string; value: string; subtext: string; chart?: ChartData; route?: RouteData } | null;
export type DocuScene = {
  scene_id: string; narration_text: string; matched_source_refs: SourceRef[]; visual_search_tags: string[];
  on_screen_graphic: OnScreenGraphic; ambient_sfx_tag: AmbientSfx | null;
  needs_review: boolean; review_notes: string[]; review_numbers: string[]; acknowledged_numbers: string[];
  [key: string]: unknown;
};
export type DocuChapter = { chapter_type: ChapterType; recommended_bgm_mood?: Mood; scenes: DocuScene[]; [key: string]: unknown };
export const DEFAULT_MOODS: Record<ChapterType, Mood> = {
  HOOK: "cinematic_tension_drone", PROBLEM: "dark_suspense", ENGINEERING_SOLUTION: "curious_pulse", CRITICAL_EVALUATION: "reflective_ambient",
};
export const MOOD_NAMES: Record<Mood, string> = {
  cinematic_tension_drone: "Căng thẳng điện ảnh", epic_build: "Hùng tráng dần", curious_pulse: "Tò mò, nhịp đều",
  reflective_ambient: "Trầm lắng", hopeful_rise: "Lạc quan", dark_suspense: "Hồi hộp, u tối",
  dark_engineering: "Mặt tối kỹ thuật", outro_open_loop: "Kết mở, hợp âm treo",
};
export const SFX_NAMES: Record<AmbientSfx, string> = {
  wind_high_altitude: "Gió trên cao", heavy_machinery_hum: "Máy móc hạng nặng", water_turbine_roar: "Tua-bin nước gầm",
  data_beeps: "Tiếng bíp dữ liệu", construction_site: "Công trường", city_traffic: "Giao thông thành phố",
  flowing_water: "Nước chảy", rain: "Mưa", crowd_murmur: "Đám đông rì rầm", industrial_metal: "Kim loại công nghiệp",
  desert_wind_sand: "Gió cát sa mạc", electrical_hv_hum: "Điện cao thế ù", underground_cavern_rumble: "Hang ngầm rền",
  server_room_cooling: "Phòng máy chủ", ocean_waves_offshore: "Sóng biển khơi", steel_bridge_creak: "Thép cầu kẽo kẹt",
  steam_pressure_hiss: "Hơi nước xì", sub_zero_ice_crack: "Băng giá nứt",
};
/** "sc_007" as the user reads it: "Cảnh 7". */
export function sceneName(sceneId: string): string {
  const number = /^sc_0*(\d+)$/.exec(sceneId)?.[1];
  return number ? `Cảnh ${number}` : sceneId;
}
export const FRAMING_NAMES: Record<string, string> = { none: "Không", letterbox_235: "Viền đen điện ảnh 2,35:1", overscan_108: "Phóng nhẹ 108% (cắt mép)", clean: "Khung sạch (cắt bỏ chữ, không che)" };
/**
 * What Claude did over MCP, as the user reads it: scene and source ids as
 * "Cảnh 22" / "Nguồn 4", framing presets by name, tool names (meant for
 * Claude, in parentheses) left out, decimals with a comma.
 */
export function readable(text: string, voiceName: (voiceId: string) => string | undefined = () => undefined): string {
  return text
    .replace(/\bgiọng ([a-z]{2}_[a-z]+)\b/g, (whole, id: string) => { const name = voiceName(id); return name ? `giọng ${name}` : whole; })
    .replace(/\s*\((?:[a-z]+_)+[a-z]+\)/g, "")
    .replace(/\bsc_0*(\d+)\b/g, "cảnh $1")
    .replace(/\bsrc_0*(\d+)\b/g, "nguồn $1")
    .replace(/\b(none|letterbox_235|overscan_108)\b|(?<=khung hình: )clean\b/g, (preset) => FRAMING_NAMES[preset] ?? preset)
    .replace(/(\d)\.(\d+) s\b/g, "$1,$2 giây")
    .replace("Platform requires verification in its browser.", "Nền tảng yêu cầu xác minh trong trình duyệt.");
}
/** "src_02" as the user reads it: "Nguồn 2". */
export function sourceName(sourceId: string): string {
  const number = /^src_0*(\d+)$/.exec(sourceId)?.[1];
  return number ? `Nguồn ${number}` : sourceId;
}
/** Engine notes and progress name sources by id ("Phụ đề gốc của src_01…"): show "Nguồn 1" instead. */
export function sourceNames(text: string): string {
  return text.replace(/\bsrc_\d+\b/g, (id) => sourceName(id));
}
/** Engine limits (engine/dubflow/docu/script.py). */
export const MAX_NARRATION = 600;
export const MAX_REFS = 6;
export type DocuScript = {
  project_title: string; target_Coordinates_3D: { lat: number; lng: number; location_name: string } | null;
  chapters: DocuChapter[]; review_notes?: string[]; [key: string]: unknown;
};
export type DocuRun = { dir: string; created: number; spec: DocuSpec; script: boolean };
export type NarrationVoice = { voiceId: string; name: string; gender: string; accent: string; description: string };
export type TimelineScene = { scene_id: string; chapter_type: string; start: number; end: number; slot_end: number; exact_duration_ms: number };
export type NarrationTimeline = { script_sha256: string; voice_id: string; speed: number; duration: number; scenes: TimelineScene[] };
export type NarrationStatus = { state: "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED"; done: number; total: number; message: string };
export type NarrationInfo = { audio: string | null; timeline: NarrationTimeline | null; status: NarrationStatus | null };
export const NARRATION_SPEEDS = [0.9, 0.95, 1, 1.05, 1.1] as const;
/** ``kind`` marks a generated picture (Tier-3): a map (the satellite fly-in or a route) or a data slide; footage has
 * none. ``ref`` names what it draws in the plan's ``graphics``. */
export type PlanSlice = {
  source_id: string; start: number; end: number; at: number; duration: number; tier: number; kind?: "map" | "infographic"; ref?: string;
  /** How the frame moves (ADR-0071): a still's Ken Burns preset, or a from/to window ({} when not a preset). */
  motion?: { preset?: string; amount?: number };
  /** Plays at this speed (#1201); ``step``: a tutorial step that holds its last frame. */
  speed?: number; step?: boolean;
};
export type PlanScene = { scene_id: string; start: number; end: number; warnings: string[]; slices: PlanSlice[] };
/** What a generated slice draws: ``kind`` map (the fly-in), route, a chart (line, bar, table) or a number card's slide. */
export type PlanGraphic = { kind: string; scene_id: string };
/** ``options``: the plan options it was made with, when not the defaults (#1202); ``replan_needed``: why it is out of
 * date (a scene graphic changed over MCP). */
export type VisualPlan = {
  script_sha256: string; duration: number; scenes: PlanScene[]; warnings: string[]; graphics: Record<string, PlanGraphic>;
  options?: Record<string, unknown>; replan_needed?: string[];
};
export type VisualInfo = { plan: VisualPlan | null; status: NarrationStatus | null };
/** mix "auto" (#1026, the default): every bus follows the narrator, the act and the pauses; "mega" (#632): voice compressor,
 * music bed -24 LUFS, effects capped at -15 dB; "standard": the earlier mix. */
export type RenderOptions = { graphics: boolean; captions: boolean; music: "generated" | "file" | "none"; music_path: string | null; sfx: boolean;
  mix: "auto" | "standard" | "mega"; caption_size: "normal" | "large" };
export type RenderOverlays = { graphics: boolean; captions: boolean; music: string; music_path: string | null; sfx: boolean; mix?: string; caption_size?: string };
export type RenderStatus = NarrationStatus & { overlays?: RenderOverlays };
export type RenderInfo = { video: string | null; status: RenderStatus | null; options: RenderOptions };
/** The last CapCut export (engine/dubflow/docu/capcut_draft.py). */
export type CapcutExport = { folder: string; name: string; clips: number; duration: number; captions: string };
/** An English label box set over MCP (apply_smart_label_overlay): scene, words, normalized centre and width. */
export type DocuLabel = { id: string; scene_id: string; text: string; x: number; y: number; w: number };
export type OpenDocuRun = { dir: string; spec: DocuSpec; contexts: SourceContext[]; script: DocuScript | null; narration: NarrationInfo; visual: VisualInfo; render: RenderInfo; capcut: CapcutExport | null; labels: DocuLabel[] };
export type McpConnection = { python: string; app: string; claudeCode: string; claudeDesktop: string };
export type CreateDocuResult = { dir: string; sources: Array<{ id: string; duration: number; segments: number }>; notes?: string[] };

const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/u;
const VIDEO_EXT = /\.(mp4|mov|mkv|webm|avi|m4v|flv)$/i;
/** Still pictures (engine/dubflow/docu/project.py IMAGE_SUFFIXES). */
export const IMAGE_EXT = /\.(jpe?g|png|webp|bmp|tiff?)$/i;
/** A still's description (engine/dubflow/docu/intake.py ``_check_sources``). */
export const MAX_DESCRIPTION = 2000;
const absolute = (value: string): boolean => /^(?:[a-z]:[\\/]|\\\\|\/)/i.test(value);
const validText = (value: string, limit: number, required = false): boolean =>
  [...value].length <= limit && !CONTROL.test(value) && (!required || Boolean(value.trim()));
const obj = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
const string = (value: unknown): string => typeof value === "string" ? value : "";

export function completedDocuJobs(jobs: readonly DocuJob[]): DocuJob[] {
  return jobs.filter(job => job.status.state === "COMPLETED" && Boolean(job.outputPath));
}

export function moveItem<T>(items: readonly T[], index: number, delta: number): T[] {
  const result = [...items], target = index + delta;
  if (index >= 0 && index < result.length && target >= 0 && target < result.length) [result[index], result[target]] = [result[target], result[index]];
  return result;
}

export function sourceTitle(job: DocuJob): string {
  return [...job.displayName.replace(/\.[^.]+$/, "")].slice(0, 120).join("") || "Video";
}

export function buildRequest(input: {
  title: string; topic: string; targetMinutes: number | string; cinematicFramingPreset: string;
  burnEndCredits: boolean; sources: readonly SourceForm[]; outputRoot: string | null; filmLanguage?: string;
}): DocuRequest | string {
  const minutes = typeof input.targetMinutes === "number" ? input.targetMinutes : Number(input.targetMinutes);
  if (!validText(input.title, 120, true)) return "Nhập tiêu đề dự án, tối đa 120 ký tự.";
  if (!validText(input.topic, 600)) return "Ghi chú chủ đề tối đa 600 ký tự.";
  if (!Number.isInteger(minutes) || minutes < 3 || minutes > 20) return "Thời lượng mục tiêu từ 3 đến 20 phút.";
  if (!(FRAMING_PRESETS as readonly string[]).includes(input.cinematicFramingPreset)) return "Kiểu khung hình không hợp lệ.";
  if (typeof input.burnEndCredits !== "boolean") return "Thiết lập credit cuối video không hợp lệ.";
  const filmLanguage = input.filmLanguage ?? "en";
  if (filmLanguage !== "en" && filmLanguage !== "de") return "Ngôn ngữ phim phải là tiếng Anh hoặc tiếng Đức.";
  if (input.outputRoot !== null && (!absolute(input.outputRoot) || !input.outputRoot.trim())) return "Thư mục lưu phải là đường dẫn tuyệt đối.";
  if (input.sources.length < 2 || input.sources.length > 15) return "Hãy chọn từ 2 đến 15 nguồn.";
  const sources: DocuSource[] = [];
  for (const [index, source] of input.sources.entries()) {
    if (!validText(source.title, 120, true)) return `Nguồn ${index + 1}: tiêu đề từ 1 đến 120 ký tự.`;
    if (source.kind === "job") {
      if (!source.outputPath || !absolute(source.outputPath) || !/[/\\]final_vi\.mp4$/i.test(source.outputPath)) {
        return `Nguồn ${index + 1}: chọn video DubFlow đã hoàn tất.`;
      }
      sources.push({ kind: "job", outputPath: source.outputPath, title: source.title.trim() });
    } else if (source.kind === "file") {
      // Without subtitles, DubFlow recognises the video's speech when the project is created (#485).
      if (!source.video || !absolute(source.video) || !VIDEO_EXT.test(source.video)
          || (source.subtitles && (!absolute(source.subtitles) || !/\.srt$/i.test(source.subtitles)))) {
        return `Nguồn ${index + 1}: chọn video hợp lệ (phụ đề, nếu có, phải là file SRT).`;
      }
      sources.push({ kind: "file", video: source.video, subtitles: source.subtitles || null, title: source.title.trim() });
    } else if (source.kind === "image") {
      if (!source.image || !absolute(source.image) || !IMAGE_EXT.test(source.image)) return `Nguồn ${index + 1}: chọn ảnh JPG, PNG, WEBP, BMP hoặc TIFF.`;
      const description = (source.description ?? "").trim();
      if (!validText(description, MAX_DESCRIPTION)) return `Nguồn ${index + 1}: mô tả ảnh tối đa ${MAX_DESCRIPTION} ký tự.`;
      sources.push({ kind: "image", image: source.image, description: description || null, title: source.title.trim() });
    } else return `Nguồn ${index + 1}: loại nguồn không hợp lệ.`;
  }
  return { title: input.title.trim(), topic: input.topic.trim(), targetMinutes: minutes,
    cinematicFramingPreset: input.cinematicFramingPreset as FramingPreset, burnEndCredits: input.burnEndCredits,
    sources, outputRoot: input.outputRoot?.trim() || null, filmLanguage };
}

/** YouTube allows mid-roll ads from 8 minutes; 8–12 also leaves room for all four acts. */
export const MIDROLL_MINUTES = 8;
export const MIDROLL_HINT = "Mẹo: Video từ 8–12 phút giúp bật quảng cáo giữa video (Mid-roll) trên YouTube và đủ thời lượng triển khai sâu 4 hồi.";

/** The non-blocking hint under the target length, or "" from 8 minutes up. */
export function midrollHint(minutes: number | string): string {
  const value = Number(minutes);
  return Number.isFinite(value) && value > 0 && value < MIDROLL_MINUTES ? MIDROLL_HINT : "";
}

export function chapterTargetSeconds(targetMinutes: number, chapter: ChapterType): number {
  return Math.round(targetMinutes * 60 * CHAPTER_SHARES[chapter]);
}

export function chapterWordBudget(targetMinutes: number, chapter: ChapterType, film: FilmLanguage = "en"): number {
  return Math.round(chapterTargetSeconds(targetMinutes, chapter) * WORDS_PER_MINUTE[film] / 60);
}

export function wordCount(text: string): number {
  return text.trim() ? text.trim().split(/\s+/u).length : 0;
}

export function estimatedSeconds(text: string, film: FilmLanguage = "en"): number {
  return Math.round(wordCount(text) * 60 / WORDS_PER_MINUTE[film]);
}

export function cleanString(value: unknown, limit: number): string {
  if (typeof value !== "string") return "";
  return [...value.replace(/[\u0000-\u001f\u007f-\u009f]/gu, " ").replace(/\s+/gu, " ").trim()].slice(0, limit).join("");
}

/** A graphic's words, a chart's label, cell or unit, a stop's name: no longer than `limit` characters, shortened at a
 * word with "…" when longer, never cut mid-word (#1269; textfit.cut_words in the engine). */
export function cutWords(value: unknown, limit: number): string {
  const text = cleanString(value, Number.MAX_SAFE_INTEGER);
  if ([...text].length <= limit) return text;
  let head = [...text].slice(0, Math.max(1, limit - 1)).join("");
  if (head.trim().includes(" ")) {
    head = head.trimEnd();
    head = head.slice(0, head.lastIndexOf(" "));
  }
  return head.replace(/[ ,;:–-]+$/u, "") + "…";
}

const finite = (value: unknown): number | null => typeof value === "number" && Number.isFinite(value) ? value : null;
const cellText = (value: unknown): string => cutWords(typeof value === "number" && Number.isFinite(value) ? String(value) : value, CHART_LIMITS.cell);

/** A chart's data as the engine reads it: its style, labelled numeric points (line, bar) or a table of text cells;
 * extra points, columns and rows cut. What is left too short is for the engine's check to flag. */
export function normalizeChart(value: unknown): ChartData {
  const chart = obj(value);
  const style = (CHART_STYLES as readonly string[]).includes(string(chart?.style)) ? chart!.style as ChartStyle : "line";
  if (style === "table") {
    const columns = (Array.isArray(chart?.columns) ? chart!.columns : []).slice(0, CHART_LIMITS.columns[1]).map(column => cutWords(column, CHART_LIMITS.label));
    const rows = (Array.isArray(chart?.rows) ? chart!.rows : []).filter(Array.isArray).slice(0, CHART_LIMITS.rows[1])
      .map(row => (row as unknown[]).slice(0, columns.length).map(cellText));
    return { style, columns, rows };
  }
  const points = (Array.isArray(chart?.points) ? chart!.points : []).flatMap(raw => {
    const point = obj(raw), label = cutWords(point?.label, CHART_LIMITS.label), number = finite(point?.value);
    return label && number !== null ? [{ label, value: number }] : [];
  }).slice(0, CHART_LIMITS.points[style]);
  const unit = cutWords(chart?.unit, CHART_LIMITS.unit);
  return { style, ...(unit ? { unit } : {}), points };
}

/** A route's data as the engine reads it: a known mode (else road) and named stops with coordinates (``lon`` read
 * too), at most 8. */
export function normalizeRoute(value: unknown): RouteData {
  const route = obj(value);
  const mode = (ROUTE_MODES as readonly string[]).includes(string(route?.mode)) ? route!.mode as RouteMode : "road";
  const stops = (Array.isArray(route?.stops) ? route!.stops : []).flatMap(raw => {
    const stop = obj(raw), name = cutWords(stop?.name, CHART_LIMITS.stop);
    const lat = finite(stop?.lat), lng = finite(stop?.lng ?? stop?.lon);
    return name && lat !== null && lng !== null && Math.abs(lat) <= 85 && Math.abs(lng) <= 180 ? [{ name, lat, lng }] : [];
  }).slice(0, CHART_LIMITS.stops[1]);
  return { mode, stops };
}

export function normalizeGraphic(value: unknown): OnScreenGraphic {
  const graphic = obj(value);
  if (!graphic || !(GRAPHIC_TYPES as readonly string[]).includes(string(graphic.type))) return null;
  const type = graphic.type as GraphicType;
  return { type, title: cutWords(graphic.title, 60), value: cutWords(graphic.value, 60), subtext: cutWords(graphic.subtext, 120),
    ...(type === "CHART" ? { chart: normalizeChart(graphic.chart) } : {}), ...(type === "ROUTE" ? { route: normalizeRoute(graphic.route) } : {}) };
}

/** A line of the editor's data box that could not be read, and why. */
export type BadLine = { line: number; text: string; reason: string };
const lines = (text: string) => text.split(/\r?\n/).map((raw, index) => ({ line: index + 1, text: raw.trim() })).filter(item => item.text);
const PLAIN_NUMBER = /^[-−]?\d+(?:\.\d+)?$/;
const plainNumber = (text: string): number | null => PLAIN_NUMBER.test(text) ? Number(text.replace("−", "-")) : null;
const tooLong = (text: string, limit: number) => [...text].length > limit;

/** The editor's data box for a chart: "label; value" per line, or a table's column names then one row per line. */
export function chartText(chart: ChartData): string {
  return chart.style === "table" ? [chart.columns, ...chart.rows].map(row => row.join("; ")).join("\n")
    : chart.points.map(point => `${point.label}; ${point.value}`).join("\n");
}

/** Read the editor's data box as a chart of ``style``; every line it cannot use is in ``bad``, and ``notes`` say what
 * the chart still needs. */
export function parseChartText(style: ChartStyle, text: string, unit = ""): { chart: ChartData; bad: BadLine[]; notes: string[] } {
  const bad: BadLine[] = [], notes: string[] = [];
  const read = lines(text);
  if (style === "table") {
    const [head, ...body] = read;
    const columns = head ? head.text.split(";").map(cell => cell.trim()) : [];
    if (head && (columns.length < CHART_LIMITS.columns[0] || columns.length > CHART_LIMITS.columns[1] || columns.some(column => !column))) {
      bad.push({ ...head, reason: `dòng đầu là ${CHART_LIMITS.columns[0]}–${CHART_LIMITS.columns[1]} tên cột, cách nhau bằng dấu ;` });
    } else if (head && columns.some(column => tooLong(column, CHART_LIMITS.label))) {
      bad.push({ ...head, reason: `tên cột dài quá ${CHART_LIMITS.label} ký tự sẽ được rút gọn (…)` });
    }
    const usable = columns.length >= CHART_LIMITS.columns[0] && columns.length <= CHART_LIMITS.columns[1] && columns.every(Boolean);
    const rows: string[][] = [];
    for (const item of body) {
      const cells = item.text.split(";").map(cell => cell.trim());
      if (!usable) continue;
      if (cells.length !== columns.length || cells.some(cell => !cell)) bad.push({ ...item, reason: `cần đúng ${columns.length} ô, cách nhau bằng dấu ;` });
      else if (rows.length >= CHART_LIMITS.rows[1]) bad.push({ ...item, reason: `bảng có tối đa ${CHART_LIMITS.rows[1]} hàng` });
      else {
        if (cells.some(cell => tooLong(cell, CHART_LIMITS.cell))) bad.push({ ...item, reason: `ô dài quá ${CHART_LIMITS.cell} ký tự sẽ được rút gọn (…)` });
        rows.push(cells);
      }
    }
    if (!head) notes.push("Dòng đầu là tên các cột, mỗi dòng sau là một hàng.");
    else if (usable && rows.length < CHART_LIMITS.rows[0]) notes.push(`Bảng cần ít nhất ${CHART_LIMITS.rows[0]} hàng.`);
    return { chart: normalizeChart({ style, columns: usable ? columns : [], rows }), bad, notes };
  }
  const points: ChartPoint[] = [];
  const most = CHART_LIMITS.points[style];
  for (const item of read) {
    const split = item.text.lastIndexOf(";");
    const label = split > 0 ? item.text.slice(0, split).trim() : "", raw = split > 0 ? item.text.slice(split + 1).trim() : "";
    const number = plainNumber(raw);
    if (!label || !raw) bad.push({ ...item, reason: "cần dạng: nhãn; giá trị" });
    else if (number === null) bad.push({ ...item, reason: "giá trị là số thuần, dấu chấm thập phân (ví dụ 3.1), không có đơn vị" });
    else if (style === "bar" && number < 0) bad.push({ ...item, reason: "biểu đồ cột không vẽ giá trị âm (hãy dùng biểu đồ đường)" });
    else if (points.length >= most) bad.push({ ...item, reason: `biểu đồ ${style === "line" ? "đường" : "cột"} có tối đa ${most} điểm` });
    else {
      if (tooLong(label, CHART_LIMITS.label)) bad.push({ ...item, reason: `nhãn dài quá ${CHART_LIMITS.label} ký tự sẽ được rút gọn (…)` });
      points.push({ label, value: number });
    }
  }
  if (points.length < CHART_LIMITS.minPoints) notes.push(`Biểu đồ cần ít nhất ${CHART_LIMITS.minPoints} điểm.`);
  return { chart: normalizeChart({ style, unit, points }), bad, notes };
}

/** The editor's stops box: "name; lat, lng" per line, in travel order. */
export function routeText(route: RouteData): string {
  return route.stops.map(stop => `${stop.name}; ${stop.lat}, ${stop.lng}`).join("\n");
}

/** Read the editor's stops box; every line it cannot use is in ``bad``. */
export function parseRouteText(mode: RouteMode, text: string): { route: RouteData; bad: BadLine[]; notes: string[] } {
  const bad: BadLine[] = [], notes: string[] = [], stops: RouteStop[] = [];
  for (const item of lines(text)) {
    const split = item.text.lastIndexOf(";");
    const name = split > 0 ? item.text.slice(0, split).trim() : "";
    const coords = split > 0 ? item.text.slice(split + 1).split(",").map(part => part.trim()) : [];
    const [lat, lng] = coords.length === 2 ? coords.map(plainNumber) : [null, null];
    if (!name || coords.length !== 2) bad.push({ ...item, reason: "cần dạng: tên; vĩ độ, kinh độ (ví dụ Berlin; 52.52, 13.405)" });
    else if (lat === null || lng === null) bad.push({ ...item, reason: "tọa độ là số thuần, dấu chấm thập phân" });
    else if (Math.abs(lat) > 85) bad.push({ ...item, reason: "vĩ độ nằm trong khoảng −85 đến 85" });
    else if (Math.abs(lng) > 180) bad.push({ ...item, reason: "kinh độ nằm trong khoảng −180 đến 180" });
    else if (stops.length >= CHART_LIMITS.stops[1]) bad.push({ ...item, reason: `lộ trình có tối đa ${CHART_LIMITS.stops[1]} điểm dừng` });
    else {
      if (tooLong(name, CHART_LIMITS.stop)) bad.push({ ...item, reason: `tên dài quá ${CHART_LIMITS.stop} ký tự sẽ được rút gọn (…)` });
      stops.push({ name, lat, lng });
    }
  }
  if (stops.length < CHART_LIMITS.stops[0]) notes.push(`Lộ trình cần ít nhất ${CHART_LIMITS.stops[0]} điểm dừng.`);
  return { route: normalizeRoute({ mode, stops }), bad, notes };
}

export function normalizeScene(value: unknown, knownSources: ReadonlySet<string>, index = 0): DocuScene | null {
  const scene = obj(value);
  if (!scene) return null;
  const narration = cleanString(scene.narration_text, MAX_NARRATION);
  if (!narration) return null;
  const refs = (Array.isArray(scene.matched_source_refs) ? scene.matched_source_refs : []).flatMap((raw) => {
    const ref = obj(raw);
    if (!ref) return [];
    const source_id = cleanString(ref.source_id, 20);
    const start = Number(ref.start), end = Number(ref.end);
    if (!knownSources.has(source_id) || !Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start) return [];
    return [{ source_id, start: Math.round(start * 1000) / 1000, end: Math.round(end * 1000) / 1000 }];
  }).slice(0, MAX_REFS);
  const graphic = normalizeGraphic(scene.on_screen_graphic);
  const sfx = AMBIENT_SFX.includes(scene.ambient_sfx_tag as AmbientSfx) ? scene.ambient_sfx_tag as AmbientSfx : null;
  const extra = Array.isArray(scene.visual_search_tags) ? scene.visual_search_tags : [];
  const tags = extra.map(tag => cleanString(tag, 60)).filter(Boolean).slice(0, 6);
  const { recommended_bgm_mood: _mood, ...rest } = scene;
  return {
    ...rest, scene_id: `sc_${String(index + 1).padStart(3, "0")}`, narration_text: narration,
    matched_source_refs: refs, visual_search_tags: tags, on_screen_graphic: graphic,
    ambient_sfx_tag: sfx, needs_review: Boolean(scene.needs_review),
    review_notes: (Array.isArray(scene.review_notes) ? scene.review_notes : []).map(note => cleanString(note, 240)).filter(Boolean).slice(0, 8),
    review_numbers: (Array.isArray(scene.review_numbers) ? scene.review_numbers : []).map(number => cleanString(number, 40)).filter(Boolean).slice(0, 24),
    acknowledged_numbers: (Array.isArray(scene.acknowledged_numbers) ? scene.acknowledged_numbers : []).map(number => cleanString(number, 40)).filter(Boolean).slice(0, 24),
  };
}

export function normalizeScript(value: unknown, knownSources: ReadonlySet<string>): DocuScript | null {
  const script = obj(value);
  if (!script || !Array.isArray(script.chapters)) return null;
  const inputChapters = new Map<string, Record<string, unknown>>();
  for (const raw of script.chapters) {
    const chapter = obj(raw);
    const type = string(chapter?.chapter_type ?? chapter?.type);
    if (chapter && CHAPTER_ORDER.includes(type as ChapterType) && !inputChapters.has(type)) inputChapters.set(type, chapter);
  }
  const chapters = CHAPTER_ORDER.map((chapterType) => {
    const raw = inputChapters.get(chapterType);
    const scenes = (Array.isArray(raw?.scenes) ? raw.scenes : []).map(scene => normalizeScene(scene, knownSources)).filter((scene): scene is DocuScene => Boolean(scene));
    const mood = MOODS.includes(raw?.recommended_bgm_mood as Mood) ? raw!.recommended_bgm_mood as Mood : DEFAULT_MOODS[chapterType];
    return { ...(raw ?? {}), chapter_type: chapterType, recommended_bgm_mood: mood, scenes };
  });
  const flattened = renumberScenes(chapters);
  const coords = obj(script.target_Coordinates_3D);
  const lat = Number(coords?.lat), lng = Number(coords?.lng);
  const target_Coordinates_3D = coords && Number.isFinite(lat) && Math.abs(lat) <= 90 && Number.isFinite(lng) && Math.abs(lng) <= 180
    ? { lat, lng, location_name: cleanString(coords.location_name, 100) } : null;
  return { ...script, project_title: cleanString(script.project_title, 100), target_Coordinates_3D,
    chapters: flattened, review_notes: (Array.isArray(script.review_notes) ? script.review_notes : []).map(note => cleanString(note, 240)).filter(Boolean).slice(0, 24) };
}

export function flattenScenes(chapters: readonly DocuChapter[]): Array<{ chapter: ChapterType; scene: DocuScene }> {
  return chapters.flatMap(chapter => chapter.scenes.map(scene => ({ chapter: chapter.chapter_type, scene })));
}

export function renumberScenes(chapters: readonly DocuChapter[]): DocuChapter[] {
  let index = 0;
  return chapters.map(chapter => ({ ...chapter, scenes: chapter.scenes.map(scene => ({ ...scene, scene_id: `sc_${String(++index).padStart(3, "0")}` })) }));
}

/**
 * Copy the checker's flags onto the scenes being edited. The checker drops
 * scenes without narration and renumbers the rest, so scenes pair up in order,
 * skipping empty ones; the user's text and ids stay as they are.
 */
export function applyFlags(chapters: readonly DocuChapter[], checked: readonly DocuChapter[]): void {
  const flagged = flattenScenes(checked).map(item => item.scene);
  let next = 0;
  for (const { scene } of flattenScenes(chapters)) {
    if (!scene.narration_text.trim()) { Object.assign(scene, { needs_review: false, review_notes: [], review_numbers: [] }); continue; }
    const flags = flagged[next++];
    if (!flags) break;
    scene.needs_review = Boolean(flags.needs_review);
    scene.review_notes = Array.isArray(flags.review_notes) ? flags.review_notes.map(note => cleanString(note, 240)) : [];
    scene.review_numbers = Array.isArray(flags.review_numbers) ? flags.review_numbers.map(number => cleanString(number, 60)) : [];
    scene.acknowledged_numbers = Array.isArray(flags.acknowledged_numbers) ? flags.acknowledged_numbers.map(number => cleanString(number, 60)) : [];
  }
}

/** Mostly plain Latin letters: English, not Vietnamese or Chinese (engine/dubflow/docu/script.py has the same rule; a voice
 * in another Latin-script language takes its own, ./language.ts, #1175). */
export function isEnglish(text: string): boolean {
  return fitsLanguage(text, ENGLISH);
}

export function hasNarration(chapters: readonly DocuChapter[]): boolean {
  return flattenScenes(chapters).some(({ scene }) => Boolean(scene.narration_text.trim()));
}

export function acknowledge(scene: DocuScene): DocuScene {
  const confirmed = new Set(scene.acknowledged_numbers);
  scene.review_numbers.forEach(number => confirmed.add(number));
  return { ...scene, acknowledged_numbers: [...confirmed] };
}

export function parseRuns(value: unknown): DocuRun[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap(raw => {
    const run = obj(raw), spec = obj(run?.spec);
    if (!run || !spec || typeof run.dir !== "string" || spec.schema_version !== 1 || !Array.isArray(spec.sources)) return [];
    return [{ dir: run.dir, created: Number(run.created) || 0, spec: spec as unknown as DocuSpec, script: Boolean(run.script) }];
  }).sort((a, b) => b.created - a.created);
}

export function parseVoices(value: unknown): { voices: NarrationVoice[]; defaultVoiceId: string } {
  const result = obj(value), voices = (Array.isArray(result?.voices) ? result.voices : []).flatMap(raw => {
    const voice = obj(raw);
    return voice && typeof voice.voiceId === "string" && voice.voiceId ? [{ voiceId: voice.voiceId, name: string(voice.name) || voice.voiceId,
      gender: string(voice.gender), accent: string(voice.accent), description: string(voice.description) }] : [];
  });
  const fallback = voices[0]?.voiceId ?? "";
  const preferred = string(result?.defaultVoiceId);
  return { voices, defaultVoiceId: voices.some(voice => voice.voiceId === preferred) ? preferred : fallback };
}

export function parseNarration(value: unknown): NarrationInfo {
  const info = obj(value), timeline = obj(info?.timeline), status = obj(info?.status);
  const scenes = (Array.isArray(timeline?.scenes) ? timeline.scenes : []).flatMap(raw => {
    const scene = obj(raw);
    return scene && typeof scene.scene_id === "string" && Number.isFinite(Number(scene.start)) && Number.isFinite(Number(scene.end))
      ? [{ scene_id: scene.scene_id, chapter_type: string(scene.chapter_type), start: Number(scene.start), end: Number(scene.end),
        slot_end: Number(scene.slot_end) || Number(scene.end), exact_duration_ms: Number(scene.exact_duration_ms) || 0 }] : [];
  });
  const states = ["RUNNING", "COMPLETED", "FAILED", "CANCELLED"];
  return {
    audio: typeof info?.audio === "string" ? info.audio : null,
    timeline: timeline && typeof timeline.script_sha256 === "string" ? { script_sha256: timeline.script_sha256, voice_id: string(timeline.voice_id),
      speed: Number(timeline.speed) || 1, duration: Number(timeline.duration) || 0, scenes } : null,
    status: status && states.includes(string(status.state)) ? { state: status.state as NarrationStatus["state"], done: Number(status.done) || 0,
      total: Number(status.total) || 0, message: string(status.message) } : null,
  };
}

function parseStatus(value: unknown): NarrationStatus | null {
  const status = obj(value);
  return status && ["RUNNING", "COMPLETED", "FAILED", "CANCELLED"].includes(string(status.state)) ? { state: status.state as NarrationStatus["state"],
    done: Number(status.done) || 0, total: Number(status.total) || 0, message: string(status.message) } : null;
}

export function parseVisual(value: unknown): VisualInfo {
  const info = obj(value), plan = obj(info?.plan);
  const strings = (items: unknown) => (Array.isArray(items) ? items : []).filter((item): item is string => typeof item === "string");
  const scenes = (Array.isArray(plan?.scenes) ? plan.scenes : []).flatMap(raw => {
    const scene = obj(raw);
    if (!scene || typeof scene.scene_id !== "string") return [];
    const slices = (Array.isArray(scene.slices) ? scene.slices : []).flatMap(item => {
      const piece = obj(item);
      return piece && typeof piece.source_id === "string" && [piece.start, piece.end, piece.at].every(v => Number.isFinite(Number(v)))
        ? [{ source_id: piece.source_id, start: Number(piece.start), end: Number(piece.end), at: Number(piece.at),
          duration: Number(piece.duration) || Number(piece.end) - Number(piece.start), tier: Number(piece.tier) || 0,
          ...(piece.kind === "map" || piece.kind === "infographic" ? { kind: piece.kind as "map" | "infographic" } : {}),
          ...(typeof piece.ref === "string" && piece.ref ? { ref: piece.ref } : {}), ...sliceMotion(piece) }] : [];
    });
    return [{ scene_id: scene.scene_id, start: Number(scene.start) || 0, end: Number(scene.end) || 0, warnings: strings(scene.warnings), slices }];
  });
  const graphics = Object.fromEntries(Object.entries(obj(plan?.graphics) ?? {}).flatMap(([ref, raw]) => {
    const item = obj(raw);
    return item && typeof item.kind === "string" ? [[ref, { kind: item.kind, scene_id: string(item.scene_id) }]] : [];
  }));
  const options = obj(plan?.options), replan = strings(plan?.replan_needed);
  return {
    plan: plan && typeof plan.script_sha256 === "string" ? { script_sha256: plan.script_sha256, duration: Number(plan.duration) || 0, scenes,
      warnings: strings(plan.warnings), graphics, ...(options ? { options } : {}), ...(replan.length ? { replan_needed: replan } : {}) } : null,
    status: parseStatus(info?.status),
  };
}

/** A slice's motion, speed and step hold from the plan (ADR-0071, #1201). */
function sliceMotion(piece: Record<string, unknown>): Pick<PlanSlice, "motion" | "speed" | "step"> {
  const motion = obj(piece.motion), speed = Number(piece.speed);
  return {
    ...(motion ? { motion: { ...(typeof motion.preset === "string" ? { preset: motion.preset } : {}),
      ...(typeof motion.amount === "number" && Number.isFinite(motion.amount) ? { amount: motion.amount } : {}) } } : {}),
    ...(Number.isFinite(speed) && speed > 0 && piece.speed !== null ? { speed } : {}), ...(piece.step === true ? { step: true } : {}),
  };
}

/** A still's motions as the page names them (engine/dubflow/docu/motion.py PRESETS). */
export const MOTION_NAMES: Record<string, string> = {
  zoom_in: "Phóng vào", zoom_out: "Thu ra", pan_left: "Lia sang trái", pan_right: "Lia sang phải", pan_up: "Lia lên", pan_down: "Lia xuống",
  none: "Đứng yên",
};

/** What the plan view says of a footage slice beyond its range: its motion, its speed, a tutorial step's hold. */
export function sliceNotes(piece: PlanSlice): string[] {
  const notes: string[] = [];
  if (piece.motion) notes.push(piece.motion.preset ? MOTION_NAMES[piece.motion.preset] ?? piece.motion.preset : "Khung chuyển động riêng");
  if (piece.speed && Math.abs(piece.speed - 1) > 1e-6) notes.push(`${String(Math.round(piece.speed * 100) / 100).replace(".", ",")}×`);
  if (piece.step) notes.push("bước hướng dẫn");
  return notes;
}

export function parseLabels(value: unknown): DocuLabel[] {
  const items = obj(value)?.labels;
  return (Array.isArray(items) ? items : []).flatMap(raw => {
    const label = obj(raw);
    const [x, y, w] = [Number(label?.x), Number(label?.y), Number(label?.w)];
    return label && typeof label.text === "string" && typeof label.scene_id === "string" && [x, y, w].every(Number.isFinite)
      ? [{ id: string(label.id), scene_id: label.scene_id, text: label.text, x, y, w }] : [];
  });
}

export function parseMcp(value: unknown): McpConnection | null {
  const info = obj(value);
  return info && typeof info.claudeCode === "string" && typeof info.claudeDesktop === "string"
    ? { python: string(info.python), app: string(info.app), claudeCode: info.claudeCode, claudeDesktop: info.claudeDesktop } : null;
}

export function parseCapcut(value: unknown): CapcutExport | null {
  const info = obj(value);
  return info && typeof info.folder === "string" && typeof info.name === "string"
    ? { folder: info.folder, name: info.name, clips: Number(info.clips) || 0, duration: Number(info.duration) || 0, captions: string(info.captions) } : null;
}

/** One MCP call; `client` is the agent that sent it ("Claude", "Codex"), absent from servers before 1.2.32. */
export type McpCall = { tool: string; label: string; project: string | null; started: string; finished?: string; state?: "done" | "failed"; message: string;
  client?: string };
export type McpActivity = { updated: string; current: McpCall | null; recent: McpCall[] };

/** ``control/mcp-activity.json`` from the MCP server: the call running now and the last ones. */
export function parseMcpActivity(value: unknown): McpActivity | null {
  const info = obj(value);
  if (!info || typeof info.updated !== "string") return null;
  const call = (item: unknown): McpCall | null => {
    const entry = obj(item);
    if (!entry || typeof entry.tool !== "string" || typeof entry.label !== "string") return null;
    return { tool: entry.tool, label: entry.label, project: typeof entry.project === "string" ? entry.project : null,
      started: typeof entry.started === "string" ? entry.started : "", finished: typeof entry.finished === "string" ? entry.finished : undefined,
      state: entry.state === "failed" ? "failed" : entry.state === "done" ? "done" : undefined, message: typeof entry.message === "string" ? entry.message : "",
      ...(typeof entry.client === "string" && entry.client.trim() ? { client: entry.client.trim().slice(0, 40) } : {}) };
  };
  const recent = Array.isArray(info.recent) ? info.recent.map(call).filter((item): item is McpCall => item !== null).slice(0, 30) : [];
  return { updated: info.updated, current: call(info.current), recent };
}

export function parseRenderOptions(value: unknown): RenderOptions {
  const info = obj(value);
  const musicPath = typeof info?.music_path === "string" && info.music_path ? info.music_path : null;
  const music = info?.music === "none" ? "none" : info?.music === "file" && musicPath ? "file" : "generated";
  // Scene ambience is on unless turned off (1.1.75 projects saved no choice).
  return { graphics: info?.graphics !== false, captions: info?.captions === true, music, music_path: musicPath, sfx: info?.sfx !== false,
    mix: info?.mix === "mega" ? "mega" : info?.mix === "standard" ? "standard" : "auto", caption_size: info?.caption_size === "large" ? "large" : "normal" };
}

export function parseRender(value: unknown): RenderInfo {
  const info = obj(value);
  const status = parseStatus(info?.status) as RenderStatus | null;
  const overlays = obj(obj(info?.status)?.overlays);
  if (status && overlays) status.overlays = { graphics: overlays.graphics === true, captions: overlays.captions === true, music: String(overlays.music ?? ""),
    music_path: typeof overlays.music_path === "string" && overlays.music_path ? overlays.music_path : null, sfx: overlays.sfx !== false,
    ...(typeof overlays.mix === "string" ? { mix: overlays.mix } : {}), ...(typeof overlays.caption_size === "string" ? { caption_size: overlays.caption_size } : {}) };
  return { video: typeof info?.video === "string" ? info.video : null, status, options: parseRenderOptions(info?.options) };
}

/** The draft was made with other cards, captions, music (or music file) or ambience than the ones now chosen. */
export function renderOptionsChanged(made: RenderOverlays | undefined, chosen: RenderOptions): boolean {
  if (!made) return false;
  return made.graphics !== chosen.graphics || made.captions !== chosen.captions || made.sfx !== chosen.sfx
    || (made.mix !== undefined && made.mix !== chosen.mix)
    // Large captions only matter when captions are burned in (a draft from before #1201 made normal ones).
    || (chosen.captions && (made.caption_size ?? "normal") !== chosen.caption_size)
    || (made.music !== "" && made.music !== chosen.music)
    || (made.music === "file" && chosen.music === "file" && made.music_path !== chosen.music_path);
}

/** The plan options the page sets (engine/dubflow/docu/planopts.py; MCP's set_plan_options sets every one). */
export type PlanOptions = {
  fly_in: boolean; max_slides: number | null; card_slides: boolean; max_routes: number; route_look: "satellite" | "chart"; still_motion: string;
  /** Each option's limits as the engine gives them (``maximum``), for the page's choices. */
  limits: { max_slides: number; max_routes: number };
  /** The values that are not the defaults: what a plan made with these options records as ``options``. */
  changed: Record<string, unknown>;
};

/** docu_plan_options' answer ({option: {value, default, maximum, …}}); null when it is not one. */
export function parsePlanOptions(value: unknown): PlanOptions | null {
  const info = obj(value);
  const entry = (name: string) => obj(info?.[name]);
  const names = ["fly_in", "max_slides", "card_slides", "max_routes", "route_look", "still_motion"];
  if (!info || names.some(name => !entry(name))) return null;
  const read = (name: string) => entry(name)!.value;
  const maxSlides = read("max_slides"), maxRoutes = Number(read("max_routes"));
  const changed = Object.fromEntries(Object.entries(info).flatMap(([name, raw]) => {
    const item = obj(raw);
    return item && "value" in item && JSON.stringify(item.value) !== JSON.stringify(item.default) ? [[name, item.value]] : [];
  }));
  return {
    fly_in: read("fly_in") !== false, max_slides: Number.isInteger(maxSlides) ? maxSlides as number : null, card_slides: read("card_slides") !== false,
    max_routes: Number.isInteger(maxRoutes) ? maxRoutes : 3, route_look: read("route_look") === "chart" ? "chart" : "satellite",
    still_motion: typeof read("still_motion") === "string" ? read("still_motion") as string : "auto",
    limits: { max_slides: Number(entry("max_slides")!.maximum) || 8, max_routes: Number(entry("max_routes")!.maximum) || 6 }, changed,
  };
}

const sorted = (value: unknown): unknown => Array.isArray(value) ? value.map(sorted)
  : obj(value) ? Object.fromEntries(Object.keys(value as object).sort().map(key => [key, sorted((value as Record<string, unknown>)[key])])) : value;

/** Why the plan should be made again although its script and narration still match: the plan options changed since
 * (engine/dubflow/docu/mcp_tools.py ``_replan_state``), or a scene's graphic was changed over MCP. */
export function replanReasons(plan: VisualPlan | null, options: PlanOptions | null): string[] {
  if (!plan) return [];
  // "đồ họa cảnh sc_007 đã đổi" as the user reads it: "đồ họa cảnh 7 đã đổi".
  const reasons = (plan.replan_needed ?? []).map(reason => reason.replace(/\bsc_0*(\d+)\b/g, "$1"));
  if (options && JSON.stringify(sorted(plan.options ?? {})) !== JSON.stringify(sorted(options.changed))) reasons.push("tùy chọn kế hoạch đã đổi");
  return reasons;
}

/** One licensed picture or film from "Kho ảnh/video có giấy phép" (engine/dubflow/docu/archives.py ``search``). */
export type ArchiveItem = {
  source: "commons" | "archive"; id: string; media: "image" | "video"; title: string; creator: string; date: string; description: string;
  licence: string; page_url: string; width: number | null; height: number | null;
};

export function parseArchiveResults(value: unknown): ArchiveItem[] {
  const results = obj(value)?.results;
  return (Array.isArray(results) ? results : []).flatMap(raw => {
    const item = obj(raw);
    if (!item || (item.source !== "commons" && item.source !== "archive") || typeof item.id !== "string" || !item.id) return [];
    const size = (key: string) => Number.isInteger(item[key]) ? item[key] as number : null;
    return [{ source: item.source, id: item.id, media: item.media === "video" ? "video" : "image", title: cleanString(item.title, 120) || item.id,
      creator: cleanString(item.creator, 120), date: cleanString(item.date, 40), description: cleanString(item.description, MAX_DESCRIPTION),
      licence: cleanString(obj(item.licence)?.name, 60), page_url: string(item.page_url), width: size("width"), height: size("height") }];
  });
}

/** The source docu_archive_download hands back, as the page's list holds it: a picture with its description, or a film. */
export function archiveSource(value: unknown): SourceForm | null {
  const answer = obj(value), source = obj(answer?.source);
  if (!source) return null;
  const title = cleanString(source.title, 120) || "Kho lưu trữ";
  const extra = { licence: cleanString(obj(answer?.licence)?.name, 60), creator: cleanString(source.creator, 120) };
  if (typeof source.image === "string" && absolute(source.image) && IMAGE_EXT.test(source.image)) {
    return { kind: "image", image: source.image, description: cleanString(source.description, MAX_DESCRIPTION), title, ...extra };
  }
  if (typeof source.video === "string" && absolute(source.video) && VIDEO_EXT.test(source.video)) return { kind: "file", video: source.video, title, ...extra };
  return null;
}

/** What the project's source list says of a source beyond its title: a still or a screen recording, who made it and
 * its licence (TASL, ADR-0071). */
export function sourceDetails(source: DocuSpecSource): string[] {
  const credit = obj(source.credit), licence = obj(credit?.licence);
  const details: string[] = [];
  if (source.kind === "still") details.push("Ảnh tĩnh");
  if (source.kind === "screen") details.push("Quay màn hình");
  const creator = cleanString(credit?.creator, 120), name = cleanString(licence?.name, 60);
  if (creator) details.push(creator);
  if (name) details.push(name);
  return details;
}

/** The chart kinds of a data slide (engine/dubflow/docu/infographic.py CHART_KINDS). */
export const CHART_KINDS: ReadonlySet<string> = new Set(CHART_STYLES);

/** What a generated slice of the plan shows, as the page names it. */
export function drawnName(piece: PlanSlice, plan: VisualPlan | null): string {
  const kind = piece.ref ? plan?.graphics[piece.ref]?.kind : undefined;
  if (piece.kind === "map") return kind === "route" ? "Bản đồ lộ trình" : "Bản đồ vệ tinh";
  return kind && CHART_KINDS.has(kind) ? "Biểu đồ" : "Đồ họa số liệu";
}

/** The scenes whose graphic a slice of the plan draws full screen (a data slide or a route map), so the film shows no
 * card for them (engine/dubflow/docu/roughcut.py slide_scenes): only graphics a slice still draws count. */
export function drawnScenes(plan: VisualPlan | null): Set<string> {
  if (!plan) return new Set();
  const placed = new Set(plan.scenes.flatMap(scene => scene.slices.flatMap(piece => piece.kind && piece.ref ? [piece.ref] : [])));
  return new Set(Object.entries(plan.graphics).flatMap(([ref, item]) => placed.has(ref) && item.kind !== "map" && item.scene_id ? [item.scene_id] : []));
}

/** A plan made before the script or its narration changed. */
export function planStale(script: DocuScript | null, timeline: NarrationTimeline | null, plan: VisualPlan | null): boolean {
  return Boolean(plan && (!script || script.script_sha256 !== plan.script_sha256 || !timeline || Math.abs(timeline.duration - plan.duration) > 0.01));
}

/** A narration made from a different script (the checker stamps each saved script with the hash of its spoken words). */
export function narrationStale(script: DocuScript | null, timeline: NarrationTimeline | null): boolean {
  return Boolean(timeline && (!script || typeof script.script_sha256 !== "string" || script.script_sha256 !== timeline.script_sha256));
}

export function parseOpen(value: unknown): OpenDocuRun | null {
  const result = obj(value), spec = obj(result?.spec);
  if (!result || typeof result.dir !== "string" || !spec || spec.schema_version !== 1 || !Array.isArray(result.contexts)) return null;
  const contexts = result.contexts.flatMap(raw => {
    const context = obj(raw);
    return context && typeof context.source_id === "string" && Array.isArray(context.segments)
      ? [context as unknown as SourceContext] : [];
  });
  const sourceIds = new Set(contexts.map(context => context.source_id));
  return { dir: result.dir, spec: spec as unknown as DocuSpec, contexts,
    script: result.script === null || result.script === undefined ? null : normalizeScript(result.script, sourceIds),
    narration: parseNarration(result.narration), visual: parseVisual(result.visual), render: parseRender(result.render),
    capcut: parseCapcut(result.capcut), labels: parseLabels(result.labels) };
}

export function sourceLines(contexts: readonly SourceContext[], charLimit = 120_000): string[] {
  type Line = { source_id: string; start: number; end: number; text: string };
  const original: Line[] = contexts.flatMap(context => context.segments.map(segment => ({ source_id: context.source_id,
    start: segment.start, end: segment.end, text: segment.original_text.trim() })));
  const format = (lines: readonly Line[]) => lines.map(line => `[${line.source_id}:${line.start.toFixed(1)}-${line.end.toFixed(1)}] ${line.text}`).join("\n");
  let packed = [...original];
  for (const minWindow of [8, 15]) {
    if (format(packed).length <= charLimit) break;
    const merged: Line[] = [];
    for (const line of packed) {
      const prior = merged.at(-1);
      if (prior && prior.source_id === line.source_id && line.start - prior.start >= 0 && line.end - prior.start <= minWindow) {
        prior.end = Math.max(prior.end, line.end);
        prior.text = `${prior.text} ${line.text}`.trim();
      } else merged.push({ ...line });
    }
    packed = merged;
  }
  const result = format(packed);
  if (result.length <= charLimit) return [result];
  const truncated = [...result].slice(0, charLimit).join("");
  return [truncated];
}

export function quantityLines(contexts: readonly SourceContext[]): string[] {
  return contexts.flatMap(context => context.segments.flatMap(segment => (segment.quantities ?? []).map(quantity =>
    `[${context.source_id}:${segment.start.toFixed(1)}-${segment.end.toFixed(1)}] ${quantity.text}${quantity.imperial ? ` = ${quantity.imperial}` : ""}${quantity.comparisons?.length ? `; ${quantity.comparisons.join("; ")}` : ""}`)));
}

/** A text for the editor's Chữ track: output time, length, words and look. */
export type Callout = { at: number; seconds: number; text: string; look: Partial<TextLook> };

/** Dark slate card (rgba(15, 23, 42, 0.9): the editor steps opacity by 0.05), neon accent; white words. */
const CARD = { font: "Segoe UI", color: "#FFFFFF", outline: "#38BDF8", outline_width: 2, box: "#0F172A", box_opacity: 0.9,
  bold: true, italic: false, animation: "pop", anim_duration: 0.4 } as const satisfies Partial<TextLook>;
const NUMBER_CARD: Partial<TextLook> = { ...CARD, size: 54, align: "center", x: 0.76, y: 0.2, w: 0.36 };
const CALLOUT_LOOKS: Record<GraphicType, Partial<TextLook>> = {
  METRIC_CALLOUT: NUMBER_CARD,
  LOWER_THIRD: { ...CARD, size: 46, align: "left", x: 0.3, y: 0.82, w: 0.5, animation: "slide-up" },
  LABEL: { ...CARD, size: 44, align: "center", x: 0.5, y: 0.5, w: 0.4, animation: "fade" },
  // A chart or a route that no slide or map draws shows as a number card (ADR-0070).
  CHART: NUMBER_CARD, ROUTE: NUMBER_CARD,
  // A tutorial step (#1201): a large banner, top left, for its whole scene.
  STEP: { ...CARD, size: 60, align: "left", x: 0.3, y: 0.17, w: 0.52, animation: "fade" },
};
/** The STEP banner's word (engine/dubflow/docu/overlays.py STEP_WORD). */
const STEP_WORD: Record<string, string> = { en: "STEP", de: "SCHRITT" };
export const CALLOUT_SECONDS = 5;

/**
 * The script's on-screen graphics as Chữ texts at their scene's narrated time
 * (a little after the scene starts, at most 5 s and never past the scene).
 * Scenes in ``skip`` (``drawnScenes``) show their figure full screen, so only
 * their lower third is a text, as in the film.
 */
export function calloutTexts(script: DocuScript | null, timeline: NarrationTimeline | null, labels: readonly DocuLabel[] = [],
  { graphics = true, skip = new Set<string>(), language = "en" }: { graphics?: boolean; skip?: ReadonlySet<string>; language?: string } = {}): Callout[] {
  if (!script || !timeline) return [];
  const slots = new Map(timeline.scenes.map(scene => [scene.scene_id, scene]));
  // Labels are burned into the rough cut already; in the editor they are Chữ texts to move or restyle.
  const boxes = labels.flatMap(label => {
    const scene = slots.get(label.scene_id);
    return scene ? [{ at: Math.round(scene.start * 1000) / 1000, seconds: Math.max(1, scene.slot_end - scene.start), text: label.text,
      look: { ...CALLOUT_LOOKS.LABEL, x: label.x, y: label.y, w: label.w, animation: "none" } as Partial<TextLook> }] : [];
  });
  return [...(graphics ? calloutsOf(script, timeline, skip, language) : []), ...boxes];
}

function calloutsOf(script: DocuScript, timeline: NarrationTimeline, skip: ReadonlySet<string>, language: string): Callout[] {
  const times = new Map(timeline.scenes.map(scene => [scene.scene_id, scene]));
  let steps = 0;
  return flattenScenes(script.chapters).flatMap(({ scene }) => {
    const graphic = scene.on_screen_graphic, timed = times.get(scene.scene_id);
    if (!graphic || !timed || (skip.has(scene.scene_id) && graphic.type !== "LOWER_THIRD")) return [];
    if (graphic.type === "STEP") {
      // "STEP n" over its instruction for the whole scene, numbered in film order unless its value is the number.
      steps += 1;
      const number = /^\d+$/.test(graphic.value.trim()) ? graphic.value.trim() : String(steps);
      const at = Math.round((timed.start + 0.2) * 1000) / 1000;
      const text = [`${STEP_WORD[language] ?? "STEP"} ${number}`, graphic.title.trim()].filter(Boolean).join("\n");
      return [{ at, seconds: Math.max(1, timed.slot_end - at), text, look: CALLOUT_LOOKS.STEP }];
    }
    const lines = graphic.type === "METRIC_CALLOUT" || graphic.type === "CHART" || graphic.type === "ROUTE" ? [graphic.value, graphic.title, graphic.subtext]
      : [graphic.title, graphic.value, graphic.subtext];
    const text = lines.map(line => line.trim()).filter(Boolean).join("\n");
    const at = Math.round((timed.start + 0.3) * 1000) / 1000, seconds = Math.min(CALLOUT_SECONDS, Math.max(1, timed.slot_end - at));
    return text ? [{ at, seconds, text, look: CALLOUT_LOOKS[graphic.type] }] : [];
  });
}
