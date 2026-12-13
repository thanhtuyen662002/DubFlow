import type { JobStatus } from "../features/job_status/status.ts";
import { parseSourceCredit, type SourceCredit } from "../features/credit/model.ts";

/**
 * Browser-only stand-in for the Tauri host so the UI can be designed with
 * `npm run dev`. It simulates the supervisor status file; it never runs media.
 */
type Running = { startedAt: number; dubbing: boolean; cancelled: boolean };

const running = new Map<string, Running>();
/** Tách phụ đề in the browser preview: when it started, per video, and its language. */
const previewExtracts = new Map<string, { at: number; language: string; cancelled: boolean }>();
const previewSplits = new Map<string, number>();
const DURATION_MS = 24_000;
const STEPS: Array<[number, string]> = [
  [0.02, "Đang kiểm tra media nguồn"],
  [0.08, "Đang trích xuất audio"],
  [0.18, "Đang nhận dạng lời thoại"],
  [0.44, "Đang dịch cục bộ sang tiếng Việt"],
  [0.66, "Đã tạo subtitle SRT/ASS"],
  [0.7, "Đang lồng tiếng Việt"],
  [0.86, "Đang render video H.264/AAC"],
  [0.88, "Đang kiểm tra codec, thời lượng và khả năng đọc output"],
];

const voices = [
  ["vi-truc-ly-vieneu3-v1", "Trúc Ly", "Nữ", "Nam", "tự nhiên", "Giọng nữ miền Nam, tự nhiên cho đối thoại phim."],
  ["vi-adam-bua-vieneu3-v1", "Adam Bựa", "Nam", "Bắc", "tự nhiên", "Giọng nam miền Bắc, trẻ trung."],
  ["vi-minh-khang-vieneu3-v1", "Minh Khang", "Nam", "Nam", "kể chuyện", "Giọng nam trầm, phù hợp thuyết minh."],
  ["vi-thu-ha-vieneu3-v1", "Thu Hà", "Nữ", "Bắc", "tin tức", "Giọng nữ miền Bắc rõ ràng, chuẩn đọc tin."],
  ["vi-bao-ngoc-vieneu3-v1", "Bảo Ngọc", "Nữ", "Trung", "tự nhiên", "Giọng nữ miền Trung mềm mại."],
].map(([voice_id, name, gender, accent, style, description]) => ({
  voice_id, name, gender, accent, style, description, voice_version: "1.0.0", approved: true,
}));

function status(id: string): { status: JobStatus; output_path: string | null } | null {
  const job = running.get(id);
  if (!job) return null;
  const fraction = Math.min(1, (Date.now() - job.startedAt) / DURATION_MS);
  const base: JobStatus = {
    schema_version: 1, state: "RUNNING", reason: "progress", message: "",
    checkpoint_id: null,
    progress: { completed_units: String(Math.min(999, Math.round(fraction * 1000))), total_units: "1000", heartbeat_sequence: "1" },
    retry: { attempt: "1", max_attempts: "3", condition_fingerprint: null },
    resource: { kind: "CPU", held: true, release_requested: false },
  };
  if (job.cancelled) {
    return { status: { ...base, state: "FAILED", reason: "cancelled", message: "Đã hủy theo yêu cầu", resource: { ...base.resource, held: false } }, output_path: null };
  }
  if (fraction >= 1) {
    return {
      status: { ...base, state: "COMPLETED", reason: job.dubbing ? "completed_partial_dubbing" : "completed", message: job.dubbing ? "Đã xuất video; 1 câu chưa lồng tiếng được. Audio gốc được giữ ở các đoạn lỗi." : "Hoàn tất video Vietsub", progress: { ...base.progress, completed_units: "1000" }, resource: { ...base.resource, held: false } },
      output_path: `D:\\Videos\\DubFlow Output\\${id}\\final_vi.mp4`,
    };
  }
  let message = STEPS[0][1];
  for (const [from, label] of STEPS) if (fraction >= from) message = label;
  return { status: { ...base, message }, output_path: null };
}

const reviewCues = [
  ["c1", 1010, 10630, "Twitter来自维基百科,自由的百科全书", "Twitter từ Wikipedia, bách khoa toàn thư mở", false],
  ["c2", 11890, 19150, "Twitter是一个社交网络及微博客服务", "Twitter là một mạng xã hội và dịch vụ blog nhỏ.", false],
  ["c3", 38970, 45610, "每则更新文字会显示在用户页面上,并会实时提供给每位用户", "Mỗi bản cập nhật văn bản sẽ được hiển thị trên trang người dùng và sẽ có sẵn cho mỗi người dùng một cách đúng lúc", true],
  ["c4", 64570, 72810, "目前,只有美国、加拿大和英国提供免费的手机短信更新", "Hiện chỉ Mỹ, Canada và Anh miễn phí cập nhật qua tin nhắn điện thoại.", false],
].map((row) => {
  const [cue_id, start_ms, end_ms, source_text, machine_text, dub_failed] = row as [string, number, number, string, string, boolean];
  return { cue_id, start_ms, end_ms, source_text, machine_text, dub_failed };
});
let savedOverrides: Record<string, string> = {};
/** Phụ đề "Áp dụng": what each line's voice speaks where it differs from the subtitle, and the look. */
let savedVoice: Record<string, string> = {};
let savedSubtitleStyle: unknown = null;
// Che: a new job's cover.json (edge stretch) and the caption scan's regions:
// one line at slightly different widths through the video, and a short upper line.
let savedCover: unknown = { style: { mode: "stretch", direction: "top", strip_px: 4, color: "#000000", block: 24, feather: 0 }, regions: [], disabled_auto: [], fixed: null };
const previewCaptions = [
  ...Array.from({ length: 37 }, (_, index) => ({ x: 0.22 + (index % 4) * 0.01, y: 0.84, w: 0.56 - (index % 4) * 0.02, h: 0.085, start_ms: 4000 * index + 1200, end_ms: 4000 * index + 3600 })),
  ...[52_000, 71_000, 109_000].map((start) => ({ x: 0.3, y: 0.74, w: 0.4, h: 0.07, start_ms: start, end_ms: start + 2500 })),
].map((region, index) => ({ ...region, index }));
const linkFetches = new Map<string, { url: string; title: string | null; startedAt: number }>();
let douyinSession = false;
let bilibiliSession: "none" | "half" | "done" = "none";
/** The discovery page "open" in the panel, or null. */
let previewDiscoveryUrl: string | null = null;

/**
 * A pretend download: 3 s preparing, then ~45 MB over 9 s. Bilibili links
 * report their size; other links do not, so both bar styles show. Douyin
 * fails for want of a session until one is "saved".
 */
function fetchStatus(scanId: string) {
  const fetch = linkFetches.get(scanId);
  if (!fetch) return null;
  const elapsed = Date.now() - fetch.startedAt;
  const provider = /bilibili|b23\.tv/.test(fetch.url) ? "bilibili" : /douyin/.test(fetch.url) ? "douyin" : "generic";
  const base = { scan_id: scanId, url: fetch.url, provider, title: fetch.title, detail: null as string | null, queue_position: null, started_at_ms: fetch.startedAt,
    downloaded_bytes: 0, total_bytes: null as number | null, media_path: null as string | null, error: null as string | null, error_code: null as string | null };
  if (provider === "douyin" && !douyinSession) {
    return elapsed > 3000
      ? { ...base, state: "failed", error_code: "AUTH_REQUIRED", error: "Douyin yêu cầu đăng nhập để tải video này. Bấm “Đăng nhập Douyin”, đăng nhập rồi thử lại." }
      : { ...base, state: "preparing", detail: "Đang mở trang video…" };
  }
  if (elapsed < 3000) return { ...base, state: "preparing", detail: elapsed < 1500 ? "Đang mở trang video…" : "Đang đọc thông tin video…" };
  const total = 47_065_346;
  // Uneven pace so the speed and time left move a little.
  const t = (elapsed - 3000) / 9000;
  const done = Math.min(total, Math.round(total * (t + Math.sin(t * 9) * 0.02)));
  const known = provider === "bilibili" ? total : null;
  return t >= 1
    ? { ...base, state: "done", downloaded_bytes: total, total_bytes: total, media_path: `C:/DubFlow/source-media/${scanId}.mp4` }
    : { ...base, state: "downloading", downloaded_bytes: Math.max(0, done), total_bytes: known };
}

/** Pretend disk usage per cleanup category, in bytes. */
const GB = 1_073_741_824;
const previewStorage: Record<string, number> = { work: 3.4 * GB, versions: 10.5 * GB, profiles: 0.62 * GB, link_cache: 2.4 * GB };
/** Every other report shows the link cache as busy, so both states can be designed. */
let previewLinkBusy = true;
/** The first clean of old versions finds one in use. */
let previewVersionInUse = true;

function previewStorageReport() {
  const downloading = [...linkFetches.keys()].some((scan) => !["done", "failed"].includes(String(fetchStatus(scan)?.state)));
  previewLinkBusy = !previewLinkBusy;
  const busy = downloading || previewLinkBusy;
  return {
    categories: Object.entries(previewStorage).map(([id, bytes]) => ({
      id, bytes: id === "link_cache" && busy ? 0 : Math.round(bytes), items: bytes > 0 ? (id === "versions" ? 12 : id === "profiles" ? 9 : 3) : 0,
      busy: id === "link_cache" && busy,
    })),
    total_used: Math.round(3.6 * GB + Object.values(previewStorage).reduce((sum, bytes) => sum + bytes, 0)),
    install_free_bytes: Math.round(96.2 * GB), output_free_bytes: Math.round(123.1 * GB),
  };
}

function previewStorageClean(categories: string[], olderThanDays: unknown) {
  // The automatic clean only finds older videos' work files.
  if (typeof olderThanDays === "number") {
    const freed = Math.min(2.3 * GB, previewStorage.work);
    previewStorage.work -= freed;
    return { freed_bytes: Math.round(freed), skipped: [] };
  }
  let freed = 0;
  const skipped: string[] = [];
  for (const id of categories) {
    if (id === "link_cache" && previewLinkBusy) { skipped.push("Bộ đệm tải link (đang tải link)"); continue; }
    if (id === "versions" && previewVersionInUse) {
      previewVersionInUse = false;
      freed += 9.6 * GB;
      previewStorage.versions -= 9.6 * GB;
      skipped.push("Bản cài 1.1.18");
      continue;
    }
    freed += previewStorage[id] ?? 0;
    previewStorage[id] = 0;
  }
  return { freed_bytes: Math.round(freed), skipped };
}

let picked = 0;
const sourceCredits = new Map<string, SourceCredit>();
const packages = new Map<string, { started: number; cancelled: boolean }>();
const compilations = new Map<string, { started: number; cancelled: boolean; total: number }>();
let docuPicks = 0;
type PreviewDocuProject = { dir: string; created: number; spec: Record<string, unknown>; contexts: Array<Record<string, unknown>>; script: Record<string, unknown> | null };
const PREVIEW_DOCU_DIR = "D:\\Videos\\DubFlow Output\\Phim tai lieu - Three Gorges\\run-00000000d049";
const previewDocuProject: PreviewDocuProject = {
  dir: PREVIEW_DOCU_DIR, created: 1_793_500_200,
  spec: { schema_version: 1, title: "Three Gorges Dam", topic: "Engineering scale and community impact", target_minutes: 11,
    cinematic_framing_preset: "none", burn_end_credits: false, sources: [
      { id: "src_01", title: "Building the Three Gorges Dam", video: "D:\\Documentary\\three-gorges-build.mp4", transcript: "D:\\Documentary\\three-gorges-build.srt", origin_url: null, credit: null },
      { id: "src_02", title: "Inside the world's largest dam", video: "D:\\Documentary\\three-gorges-tour.mp4", transcript: "D:\\Documentary\\three-gorges-tour.srt", origin_url: "https://example.org/dam", credit: { url: "https://example.org/dam", creator: "Engineering Archive" } },
    ] },
  contexts: [
    { schema_version: 1, source_id: "src_01", title: "Building the Three Gorges Dam", video_path: "D:\\Documentary\\three-gorges-build.mp4", duration: 945.5,
      segments: [
        { seg_id: "src_01_seg_001", start: 12, end: 18.5, original_text: "工程建设期间，数百万人搬迁，三峡大坝改变了长江的水流。", extracted_keywords: ["三峡大坝"], quantities: [] },
        { seg_id: "src_01_seg_002", start: 41, end: 49.4, original_text: "水库总库容达到四百亿立方米。", extracted_keywords: ["水库"], quantities: [{ text: "400亿立方米", dimension: "volume", si: 40000000000, imperial: "1.41 trillion cubic feet", comparisons: ["about 11 times the volume of Lake Mead"] }] },
      ] },
    { schema_version: 1, source_id: "src_02", title: "Inside the world's largest dam", video_path: "D:\\Documentary\\three-gorges-tour.mp4", duration: 620.2,
      segments: [
        { seg_id: "src_02_seg_001", start: 3.2, end: 9.8, original_text: "发电站安装了三十二台水轮发电机组。", extracted_keywords: ["发电站"], quantities: [{ text: "32台机组", dimension: "count", si: 32, imperial: "32 generating units", comparisons: [] }] },
        { seg_id: "src_02_seg_002", start: 27.5, end: 35, original_text: "工程师必须平衡防洪、发电和航运需求。", extracted_keywords: ["工程师"], quantities: [] },
      ] },
  ],
  script: { project_title: "The Three Gorges Dam: A River Rewritten", target_Coordinates_3D: { lat: 30.8231, lng: 111.003, location_name: "Yichang, China" },
    review_notes: ["Một số con số cần người dùng xác nhận."], chapters: [
      { chapter_type: "HOOK", scenes: [{ scene_id: "sc_001", narration_text: "A wall across the Yangtze changed the scale of a river—and the lives built around it.", matched_source_refs: [{ source_id: "src_01", start: 12, end: 18.5 }], visual_search_tags: ["dam spillway", "Yangtze River"], on_screen_graphic: null, ambient_sfx_tag: "water_turbine_roar", recommended_bgm_mood: "cinematic_tension_drone", needs_review: true, review_notes: ["Cần xác minh con số 40 triệu người trong lời dẫn."], review_numbers: ["40 million"], acknowledged_numbers: [] }] },
      { chapter_type: "PROBLEM", scenes: [] }, { chapter_type: "ENGINEERING_SOLUTION", scenes: [] }, { chapter_type: "CRITICAL_EVALUATION", scenes: [] },
    ] },
};
const docuProjects = new Map<string, PreviewDocuProject>([[PREVIEW_DOCU_DIR, previewDocuProject]]);
/** Simulated narration per project: a run finishes after a few polls. */
const docuNarration = new Map<string, { polls: number; total: number; script: string; cancelled: boolean } | null>();
const previewDocuHash = (script: unknown): string => {
  const spoken = JSON.stringify(((script as { chapters?: Array<{ scenes?: Array<{ scene_id?: string; narration_text?: string }> }> })?.chapters ?? [])
    .map(chapter => (chapter.scenes ?? []).map(scene => [scene.scene_id, scene.narration_text])));
  let hash = 0;
  for (const char of spoken) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return hash.toString(16).padStart(64, "0");
};
/** Simulated rough cuts: a few polls, then the sample video stands in for documentary.mp4. */
const docuRenders = new Map<string, { polls: number; cancelled: boolean }>();
// Cài đặt › Agent AI (MCP) › Codex: the table the host writes into ~/.codex/config.toml (Codex runs DubFlow 1.1.46 until "Cập nhật Codex").
let codexMockAdded = false;
const codexMockConfig = [
  "# DubFlow 1.1.47: every DubFlow tool, run without asking (as for Claude). Cài đặt › Agent AI (MCP) › Thêm vào Codex rewrites this table.",
  "[mcp_servers.dubflow]", "command = 'D:\\Tools\\DubFlow\\versions\\1.1.47\\runtime\\python.exe'", 'args = ["-B", "-m", "engine.dubflow.mcp"]',
  'env_vars = ["DUBFLOW_THREADS"]', "startup_timeout_sec = 60", "tool_timeout_sec = 3600", "tool_input_schema_max_bytes = 32768",
  'default_tools_approval_mode = "approve"', "", "[mcp_servers.dubflow.env]", "PYTHONPATH = 'D:\\Tools\\DubFlow\\versions\\1.1.47\\app'", "",
].join("\n");
// … › Antigravity: the entry for ~/.gemini/config/mcp_config.json and its allow rule (not added until "Thêm vào Antigravity").
let antigravityMockAdded = false;
const antigravityMockConfig = JSON.stringify({ mcpServers: { dubflow: { command: "D:\\Tools\\DubFlow\\versions\\1.1.47\\runtime\\python.exe",
  args: ["-B", "-m", "engine.dubflow.mcp"], env: { PYTHONPATH: "D:\\Tools\\DubFlow\\versions\\1.1.47\\app" }, timeoutSeconds: 3600 } } }, null, 2);
/** Documentaries split into layers in Chỉnh sửa (Issue #525): rendered clean since. */
const docuSplit = new Set<string>();
function previewRender(dir: string): Record<string, unknown> {
  const run = docuRenders.get(dir);
  const overlays = docuSplit.has(dir) ? { graphics: false, captions: false, music: "none" } : { graphics: true, captions: false, music: "generated" };
  // The sample film was rendered with its number cards and music before the preview started.
  if (!run && dir === PREVIEW_DOCU_DIR) return { video: `${dir}\\documentary.mp4`, status: { state: "COMPLETED", done: 6, total: 6, message: "Đã dựng bản nháp", overlays } };
  if (!run) return { video: null, status: null };
  if (run.cancelled) return { video: null, status: { state: "CANCELLED", done: 0, total: 6, message: "Đã hủy dựng bản nháp" } };
  run.polls += 1;
  if (run.polls < 4) return { video: null, status: { state: "RUNNING", done: run.polls, total: 6, message: `Đang dựng lát cắt ${run.polls}/5` } };
  return { video: "D:\\Videos\\DubFlow Output\\Phim tai lieu - Three Gorges\\documentary.mp4", status: { state: "COMPLETED", done: 6, total: 6, message: "Đã dựng bản nháp", overlays } };
}
/** Simulated visual plans: three polls, then slices alternating the two sources across each scene's slot. */
const docuPlans = new Map<string, { polls: number; cancelled: boolean }>();
/** Che › "Che có sẵn trong phim" (Issue #520): bands and logos set by hand, per project and source. */
const docuCovers = new Map<string, Map<string, { band: [number, number] | null; logos: number[][] }>>();
function previewCoverSources(dir: string): Array<Record<string, unknown>> {
  const project = docuProjects.get(dir);
  const edits = docuCovers.get(dir);
  return ((project?.spec.sources ?? []) as Array<{ id: string }>).map((source, index) => {
    const edit = edits?.get(source.id);
    const band = edit ? edit.band : index === 0 ? [0.78, 0.97] : null;
    return { id: source.id, duration: 60, framing: { band: band ? { top: band[0], bottom: band[1], share: 0.9 } : null, clear: !band,
      zoom: band ? 1.14 : 1, shift: 0, letterbox: 0, logos: edit ? edit.logos : index === 0 ? [[0.03, 0.04, 0.2, 0.09]] : [] } };
  });
}
/** The sample film's cuts (Issue #630): scenes of about 20 s, cuts of 2–5 s, a map in the second scene; edited by docu_slices. */
type SampleScene = { scene_id: string; start: number; end: number; warnings: string[]; slices: Array<Record<string, unknown>> };
let sampleScenes: SampleScene[] | null = null;
function previewSampleScenes(): SampleScene[] {
  if (sampleScenes) return sampleScenes;
  const scenes: SampleScene[] = [];
  let source = 0;
  for (let start = 0, number = 1; start < 640.4 - 1; number += 1) {
    const end = Math.min(640.4, start + 18 + (number % 4) * 2);
    const slices: Array<Record<string, unknown>> = [];
    for (let at = start, step = 0; at < end - 0.05; step += 1) {
      const duration = Math.min(2 + ((number + step) % 4), end - at), id = `src_0${source % 2 + 1}`, from = (source * 7) % 50;
      slices.push({ source_id: id, start: from, end: from + duration, at: Math.round(at * 1000) / 1000, duration, tier: 0,
        ...(number === 2 && step === 1 ? { kind: "map", ref: "g1" } : {}) });
      at += duration; source += 1;
    }
    scenes.push({ scene_id: `sc_${String(number).padStart(3, "0")}`, start, end, warnings: [], slices });
    start = end;
  }
  sampleScenes = scenes;
  return scenes;
}
function previewVisual(dir: string): Record<string, unknown> {
  const run = docuPlans.get(dir);
  // The sample film was planned and rendered before the preview started.
  if (!run && dir === PREVIEW_DOCU_DIR) return { status: null, plan: { script_sha256: "", duration: 640.4, scenes: previewSampleScenes(), warnings: [], sources: previewCoverSources(dir) } };
  if (!run) return { plan: null, status: null };
  if (run.cancelled) return { plan: null, status: { state: "CANCELLED", done: 0, total: 5, message: "Đã hủy lập kế hoạch hình ảnh" } };
  run.polls += 1;
  if (run.polls < 3) return { plan: null, status: { state: "RUNNING", done: run.polls * 2, total: 5, message: run.polls === 1 ? "Đang tách cảnh src_01…" : "Đang dò phụ đề gốc của src_02…" } };
  const narration = previewNarration(dir) as { timeline: { duration: number; scenes: Array<{ scene_id: string; start: number; slot_end: number }> } | null };
  const project = docuProjects.get(dir)!;
  let source = 0;
  const scenes = (narration.timeline?.scenes ?? []).map((scene, index) => {
    const slices = [];
    for (let at = index ? scene.start : 0; at < scene.slot_end - 0.05;) {
      const duration = Math.min(4, scene.slot_end - at), id = `src_0${source % 2 + 1}`, start = 12 + at * 2;
      slices.push({ source_id: id, start, end: start + duration, at, duration, tier: index === 1 ? 1 : 0 });
      at += duration; source += 1;
    }
    return { scene_id: scene.scene_id, start: index ? scene.start : 0, end: scene.slot_end, slices,
      warnings: index === 1 ? ["Một số lát cắt lấy ngay quanh đoạn nguồn kịch bản gợi ý"] : [] };
  });
  return { status: { state: "COMPLETED", done: 5, total: 5, message: "Đã lập kế hoạch" },
    plan: { script_sha256: String(project.script?.script_sha256 ?? ""), duration: narration.timeline?.duration ?? 0, scenes, sources: previewCoverSources(dir),
      warnings: ["Phụ đề gốc của src_01 vẫn lộ một phần sau khi phóng 114%; nên chọn khung Viền đen điện ảnh 2,35:1 cho dự án"] } };
}
function previewNarration(dir: string): Record<string, unknown> {
  const run = docuNarration.get(dir);
  if (!run) return { audio: null, timeline: null, status: null };
  if (run.cancelled) return { audio: null, timeline: null, status: { state: "CANCELLED", done: 0, total: run.total, message: "Đã hủy tạo lời đọc" } };
  run.polls += 1;
  const done = Math.min(run.total, run.polls * 2);
  if (done < run.total) return { audio: null, timeline: null, status: { state: "RUNNING", done, total: run.total, message: `Đang đọc câu ${done}/${run.total}` } };
  const project = docuProjects.get(dir)!;
  const scenes = ((project.script?.chapters ?? []) as Array<{ chapter_type: string; scenes: Array<{ scene_id: string; narration_text: string }> }>)
    .flatMap(chapter => chapter.scenes.map(scene => ({ ...scene, chapter_type: chapter.chapter_type })));
  let at = 0;
  const timed = scenes.map(scene => {
    const seconds = Math.max(2, scene.narration_text.split(/\s+/).length * 0.4), start = at;
    at += seconds + 0.8;
    return { scene_id: scene.scene_id, chapter_type: scene.chapter_type, start, end: start + seconds, slot_end: at, exact_duration_ms: Math.round(seconds * 1000) };
  });
  return { audio: "D:\\Documentary\\narration.wav", status: { state: "COMPLETED", done: run.total, total: run.total, message: "Đã tạo lời đọc" },
    timeline: { script_sha256: run.script, voice_id: "am_michael", speed: 1, duration: at, scenes: timed } };
}
const shorts = new Map<string, { started: number; cancelled: boolean; items: Array<{ title: string }> }>();
const reframes = new Map<string, { started: number; cancelled: boolean }>();
/** Edit drafts and exports per finished video (Cắt ghép, Chèn). */
const editProjects = new Map<string, unknown>();
/** Drafts the editor read but could not use, kept aside on its first save (the app's `project.unreadable-*.json`). */
const editAside = new Map<string, unknown[]>();
/** Tách giọng in the browser preview: when each video's started. */
const previewSeparations = new Map<string, number>();
type PreviewSegment = { media?: number; start: number; end: number; speed: number; volume: number };
type PreviewExport = {
  path: string; srt_path: string; created: number; duration: number; quality: string; segments: PreviewSegment[];
  media?: string[]; transitions?: Array<{ after: number; type: string; duration: number }>; overlays?: unknown[];
  audio?: unknown[]; main_volume?: number; texts?: unknown[];
};

/** Finished videos the browser preview offers in "Chèn › Từ DubFlow" (it has no real queue jobs to insert). */
let previewClimax: string | null = null;

export const PREVIEW_EDIT_LIBRARY = [
  { id: "preview-intro", title: "Mở đầu kênh Phim Hay", outputPath: "D:\\Videos\\DubFlow Output\\Mo dau kenh - vi\\run-1\\final_vi.mp4" },
  { id: "preview-trailer", title: "Trailer phim cổ trang tập 2", outputPath: "D:\\Videos\\DubFlow Output\\Trailer co trang - vi\\run-1\\final_vi.mp4" },
];
const editExports = new Map<string, PreviewExport[]>([[PREVIEW_EDIT_LIBRARY[1].outputPath, [{
  path: "D:\\Videos\\Trailer co trang (sửa 1).mp4", srt_path: "D:\\Videos\\Trailer co trang (sửa 1).srt", created: 1_790_000_000, duration: 42.5,
  quality: "source", segments: [{ start: 0, end: 42.5, speed: 1, volume: 1 }],
}]]]);

/** Facts of a local video for "Chèn": portrait clips and a silent one, so every case can be designed. */
/** A speech-like waveform: phrases of varying loudness with short pauses, 50 levels a second for 15 minutes. */
function previewPeaks(path: string): ArrayBuffer {
  let seed = 7;
  for (const char of path) seed = (seed * 31 + char.charCodeAt(0)) >>> 0;
  const random = (): number => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  const levels = new Uint8Array(50 * 900);
  let phrase = 0, loud = 0;
  for (let index = 0; index < levels.length; index++) {
    if (phrase <= 0) {
      phrase = 20 + Math.floor(random() * 120);
      loud = random() < 0.18 ? 0 : 140 + random() * 100;
    }
    phrase -= 1;
    levels[index] = loud ? Math.max(0, Math.min(255, loud - random() * 70)) : random() * 30;
  }
  return levels.buffer;
}

function previewMediaInfo(path: string) {
  const name = path.split(/[\\/]/).pop() ?? path;
  let hash = 0;
  for (const char of path) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  const portrait = /doc|dọc|douyin|short/i.test(path);
  const silent = /khong-tieng|im-lang|silent/i.test(path);
  // A picture (Issue #521): an hour long, no sound.
  if (/\.(png|jpe?g|webp|bmp)$/i.test(path)) {
    return { path, title: name.replace(/\.[^.]*$/, ""), duration: 3600, width: 512, height: 512, fps: 30, has_audio: false, size_bytes: 40_000 };
  }
  return {
    path, title: name.replace(/\.[^.]*$/, ""), duration: /final_vi/i.test(name) ? 60 + hash % 120 : 8 + hash % 50,
    width: portrait ? 1080 : 1280, height: portrait ? 1920 : 720, fps: hash % 2 ? 30 : 25, has_audio: !silent, size_bytes: 9_000_000 + hash % 40_000_000,
  };
}
// Âm thanh (Issue #420): the sound-effect pack "downloads" in about three seconds.
const SFX_PACK_BYTES = 2_194_688;
let sfxDownloadStarted = 0;
const PREVIEW_AUDIO_FOLDER = "D:\\Âm thanh\\Hiệu ứng của tôi";
const PREVIEW_AUDIO_FILES = ["nhac-nen-vui-tuoi.mp3", "tieng-cuoi-khan-gia.wav", "trong-don-dap.m4a", "chuong-bao-thuc.ogg", "nhac-kich-tinh-ngan.mp3"];
function previewSfxStatus() {
  const elapsed = sfxDownloadStarted ? Date.now() - sfxDownloadStarted : -1;
  const installed = elapsed >= 3500;
  const state = elapsed < 0 || installed ? "idle" : elapsed < 3000 ? "downloading" : "installing";
  return { installed, version: installed ? "v1" : "", count: installed ? 199 : 0, size_bytes: SFX_PACK_BYTES, state,
    received: state === "downloading" ? Math.floor(SFX_PACK_BYTES * elapsed / 3000) : installed ? SFX_PACK_BYTES : 0, error: null };
}
function previewAudioSeconds(path: string): number {
  let hash = 0;
  for (const char of path) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return 1.5 + (hash % 900) / 10;
}
const editRuns = new Map<string, { started: number; cancelled: boolean; entry: PreviewExport; recorded: boolean; checkStopped?: boolean }>();
const EDIT_EXPORT_MS = 5000;
/** Kiểm tra kỹ thuật after a preview export: RUNNING this long, then DONE with one point to look at. */
const EDIT_CHECK_MS = 2000;

function previewExportCheck(run: { started: number; entry: PreviewExport; checkStopped?: boolean }) {
  const elapsed = Date.now() - run.started - EDIT_EXPORT_MS;
  const base = { schema_version: 1, kind: "export_check", advisory: true, video: run.entry.path, warnings: [] as string[], unmeasured: [] as string[],
    black: [] as number[][], frozen: [] as number[][], checked_at: Math.floor(Date.now() / 1000) };
  if (run.checkStopped) return { ...base, state: "STOPPED", percent: 0, checks: [] };
  if (elapsed < EDIT_CHECK_MS) return { ...base, state: "RUNNING", percent: Math.floor(elapsed / EDIT_CHECK_MS * 100), checks: [] };
  return { ...base, state: "DONE", percent: 100, warnings: ["black"], unmeasured: ["subtitle_frame"], black: [[4, 7]], checks: [
    { id: "decode", label: "Giải mã", ok: true, detail: "đọc hết 12,0 giây, không có lỗi" },
    { id: "duration", label: "Thời lượng", ok: true, detail: "video 12000 ms, bản sửa 12000 ms" },
    { id: "audio", label: "Âm thanh", ok: true, detail: "đỉnh -12.7 dBTP" },
    { id: "black", label: "Hình đen", ok: false, detail: "đen 3,0 giây ở 0:04–0:07" },
    { id: "subtitle_frame", label: "Phụ đề trong khung", ok: null, detail: "không có phụ đề in vào hình" },
  ] };
}

function previewEditStatus(outputPath: string) {
  const run = editRuns.get(outputPath);
  const exports = editExports.get(outputPath) ?? [];
  if (!run) return { status: null, exports };
  const elapsed = Date.now() - run.started;
  if (run.cancelled) return { status: { schema_version: 1, state: "CANCELLED", percent: 0, message: "Đã hủy xuất video.", output_path: null }, exports };
  if (elapsed < EDIT_EXPORT_MS) {
    const percent = Math.floor(elapsed / EDIT_EXPORT_MS * 100);
    return { status: { schema_version: 1, state: "RUNNING", percent, message: `Đang xuất video… ${percent}%`, output_path: run.entry.path }, exports };
  }
  if (!run.recorded) {
    run.recorded = true;
    exports.push(run.entry);
    editExports.set(outputPath, exports);
  }
  const checked = exports.map((entry) => entry === run.entry ? { ...entry, check: previewExportCheck(run) } : entry);
  return { status: { schema_version: 1, state: "COMPLETED", percent: 100, message: "Đã xuất video.", output_path: run.entry.path }, exports: checked };
}
/** Phiên bản và mẫu saved in the browser preview (kept for the page's life). */
let previewVersions: Array<{ id: string; name: string; saved_at: number; summary: string | null; project: unknown }> = [];

/** Project folders deleted in the preview (Phim tài liệu, Tổng hợp, Bán hàng). */
const deletedRuns = new Set<string>();

/** Settings profiles in the preview (ADR-0061): kept in the browser's storage, so a switch survives its reload. */
type PreviewProfile = { id: string; name: string; note: string; created_at: number; updated_at: number; revision: number; updated_by: string;
  settings: Record<string, string> };
const PREVIEW_PROFILES_KEY = "dubflow.preview.profiles";
function previewProfiles(): { active: string; list: PreviewProfile[] } {
  try {
    const value = JSON.parse(window.localStorage.getItem(PREVIEW_PROFILES_KEY) ?? "null") as { active: string; list: PreviewProfile[] } | null;
    if (value && Array.isArray(value.list)) return value;
  } catch { /* a fresh store */ }
  return { active: "", list: [] };
}
function savePreviewProfiles(value: { active: string; list: PreviewProfile[] }): void {
  window.localStorage.setItem(PREVIEW_PROFILES_KEY, JSON.stringify(value));
}
function profileOut(profile: PreviewProfile, active: string, full = true): Record<string, unknown> {
  const { settings, ...rest } = profile;
  return { ...rest, keys: Object.keys(settings).length, active: profile.id === active, ...(full ? { settings } : {}) };
}
function newPreviewProfile(name: string, note: string, settings: Record<string, string>): PreviewProfile {
  const now = Date.now();
  const id = `p-${Math.floor(Math.random() * 0xffffffff).toString(16).padStart(8, "0")}`;
  return { id, name, note, created_at: now, updated_at: now, revision: 1, updated_by: "app", settings };
}
function previewProfileCall(command: string, args: Record<string, unknown>): unknown {
  const store = previewProfiles();
  const find = (id: unknown) => {
    const found = store.list.find((profile) => profile.id === id);
    if (!found) throw new Error("Không tìm thấy hồ sơ này");
    return found;
  };
  const cleanName = (value: unknown) => {
    const name = String(value ?? "").split(/\s+/).filter(Boolean).join(" ");
    if (!name || name.length > 60) throw new Error("Tên hồ sơ cần 1–60 ký tự");
    return name;
  };
  const taken = (name: string, except?: string) => store.list.some((profile) => profile.id !== except && profile.name.toLowerCase() === name.toLowerCase());
  switch (command) {
    case "profiles_list": return { active: store.active, profiles: store.list.map((profile) => profileOut(profile, store.active, false)) };
    case "profiles_state": {
      const active = store.list.find((profile) => profile.id === store.active);
      return { active: active?.id ?? null, name: active?.name ?? null, revision: active?.revision ?? 0, count: store.list.length };
    }
    case "profiles_boot": {
      if (!store.list.length) {
        const first = newPreviewProfile("Hồ sơ chính", "", { ...(args.local as Record<string, string>) });
        store.list.push(first, newPreviewProfile("Kênh Du lịch", "Phim 16:9, giọng nữ", { "dubflow.accent.v1": "teal" }));
        store.active = first.id;
        savePreviewProfiles(store);
      }
      return profileOut(find(store.active), store.active);
    }
    case "profile_read": return profileOut(find(args.id), store.active);
    case "profile_save": {
      const profile = find(args.id);
      if (profile.revision !== args.baseRevision) return { saved: false, profile: profileOut(profile, store.active) };
      profile.settings = { ...(args.settings as Record<string, string>) };
      profile.revision += 1;
      profile.updated_at = Date.now();
      profile.updated_by = "app";
      savePreviewProfiles(store);
      return { saved: true, revision: profile.revision };
    }
    case "profile_create": {
      const name = cleanName(args.name);
      if (taken(name)) throw new Error("Đã có hồ sơ cùng tên");
      const settings = args.copyFrom ? { ...find(args.copyFrom).settings } : {};
      const profile = newPreviewProfile(name, String(args.note ?? "").trim(), settings);
      store.list.push(profile);
      savePreviewProfiles(store);
      return profileOut(profile, store.active);
    }
    case "profile_rename": {
      const profile = find(args.id);
      const name = cleanName(args.name);
      if (taken(name, profile.id)) throw new Error("Đã có hồ sơ cùng tên");
      profile.name = name;
      if (typeof args.note === "string") profile.note = args.note.trim();
      savePreviewProfiles(store);
      return profileOut(profile, store.active, false);
    }
    case "profile_activate": {
      store.active = find(args.id).id;
      savePreviewProfiles(store);
      return profileOut(find(store.active), store.active);
    }
    case "profile_delete": {
      if (args.id === store.active) throw new Error("Không xóa được hồ sơ đang dùng; hãy chuyển sang hồ sơ khác trước");
      find(args.id);
      store.list = store.list.filter((profile) => profile.id !== args.id);
      savePreviewProfiles(store);
      return undefined;
    }
  }
  return undefined;
}

export async function previewInvoke<T>(command: string, args: Record<string, unknown> = {}): Promise<T> {
  await new Promise((resolve) => setTimeout(resolve, command.startsWith("profile") ? 5 : 120));
  if (command.startsWith("profile")) return previewProfileCall(command, args) as T;
  switch (command) {
    case "project_delete": {
      const dir = String(args.dir);
      deletedRuns.add(dir); docuProjects.delete(dir); productRuns.delete(dir); compilations.delete(dir);
      return undefined as T;
    }
    case "docu_runs":
      return [...docuProjects.values()].sort((a, b) => b.created - a.created).map(project => ({ dir: project.dir, created: project.created,
        spec: project.spec, script: Boolean(project.script) })) as T;
    case "docu_open": {
      const project = docuProjects.get(String(args.dir));
      if (!project) throw new Error("Không tìm thấy dự án phim tài liệu");
      return JSON.parse(JSON.stringify({ dir: project.dir, spec: project.spec, contexts: project.contexts, script: project.script, narration: previewNarration(project.dir), visual: previewVisual(project.dir), render: previewRender(project.dir) })) as T;
    }
    case "docu_create": {
      const request = args.request as { title: string; topic: string; targetMinutes: number; cinematicFramingPreset: string; burnEndCredits: boolean; sources: Array<Record<string, string>>; filmLanguage?: string };
      const dir = `D:\\Videos\\DubFlow Output\\Phim tai lieu - ${request.title.replace(/[<>:"/\\|?*]/g, " ").slice(0, 40)}\\run-${(docuProjects.size + 1).toString(16).padStart(12, "0")}`;
      const sources = request.sources.map((source, index) => ({ id: `src_${String(index + 1).padStart(2, "0")}`, title: source.title,
        video: source.video ?? source.outputPath ?? `D:\\Documentary\\source-${index + 1}.mp4`, transcript: source.subtitles ?? `D:\\Documentary\\source-${index + 1}.srt`, origin_url: null, credit: null }));
      const project: PreviewDocuProject = { dir, created: Math.floor(Date.now() / 1000), spec: { schema_version: 1, title: request.title, topic: request.topic,
        target_minutes: request.targetMinutes, cinematic_framing_preset: request.cinematicFramingPreset, burn_end_credits: request.burnEndCredits, sources,
        ...(request.filmLanguage === "de" ? { language: "de" } : {}) },
        contexts: sources.map(source => ({ schema_version: 1, source_id: source.id, title: source.title, video_path: source.video, duration: 60,
          segments: [{ seg_id: `${source.id}_seg_001`, start: 0, end: 12, original_text: "工程师必须解决复杂的施工和环境问题。", extracted_keywords: ["工程"], quantities: [] }] })), script: null };
      docuProjects.set(dir, project);
      return { dir, sources: project.contexts.map(context => ({ id: context.source_id, duration: context.duration, segments: (context.segments as unknown[]).length })) } as T;
    }
    case "docu_brief": {
      // engine/dubflow/docu/intake.py script_brief, the part the page reads (#1185).
      const project = docuProjects.get(String(args.dir));
      if (!project) throw new Error("Không tìm thấy dự án phim tài liệu");
      const german = project.spec.language === "de", minutes = Number(project.spec.target_minutes), words = german ? 122 : 150;
      const shares = { HOOK: 0.07, PROBLEM: 0.20, ENGINEERING_SOLUTION: 0.50, CRITICAL_EVALUATION: 0.23 };
      return { project: { title: project.spec.title, topic: project.spec.topic, target_minutes: minutes, ...(german ? { language: "de" } : {}) },
        rules: german ? "Investigative engineering documentary for a German-speaking (DACH) audience. Natural spoken standard German; metric units and euros."
          : "Investigative engineering documentary for a US audience. Natural spoken English; imperial units and US dollars.",
        chapters: Object.entries(shares).map(([chapter_type, share]) => ({ chapter_type, purpose: `Act ${chapter_type}.`,
          target_seconds: Math.round(minutes * 60 * share), word_budget: Math.round(minutes * 60 * share * words / 60) })),
        source_lines: project.contexts.flatMap(context => (context.segments as Array<Record<string, unknown>>).map(segment =>
          `[${context.source_id}:${Number(segment.start).toFixed(1)}-${Number(segment.end).toFixed(1)}] ${segment.original_text}`)).join("\n"),
        quantity_facts: "(none found)" } as T;
    }
    case "docu_check_script": {
      const project = docuProjects.get(String(args.dir));
      if (!project) throw new Error("Không tìm thấy dự án phim tài liệu");
      const script = JSON.parse(JSON.stringify(args.script)) as Record<string, unknown>;
      const chapters = Array.isArray(script.chapters) ? script.chapters as Array<Record<string, unknown>> : [];
      for (const chapter of chapters) for (const scene of Array.isArray(chapter.scenes) ? chapter.scenes as Array<Record<string, unknown>> : []) {
        const numbers = Array.isArray(scene.review_numbers) ? scene.review_numbers.map(String) : [];
        const acknowledged = Array.isArray(scene.acknowledged_numbers) ? scene.acknowledged_numbers.map(String) : [];
        scene.needs_review = numbers.some(number => !acknowledged.includes(number));
        if (!scene.needs_review) scene.review_notes = [];
      }
      script.script_sha256 = previewDocuHash(script);
      project.script = script;
      return script as T;
    }
    case "docu_voices": return { defaultVoiceId: "am_michael", voices: [
      { voiceId: "am_michael", name: "Michael", gender: "Nam", accent: "Mỹ", description: "trầm ấm, hợp phim tài liệu" },
      { voiceId: "af_heart", name: "Heart", gender: "Nữ", accent: "Mỹ", description: "tự nhiên, ấm" },
      { voiceId: "bm_george", name: "George", gender: "Nam", accent: "Anh", description: "giọng Anh trang trọng" }] } as T;
    case "docu_narrate": {
      const project = docuProjects.get(String(args.dir));
      if (!project?.script) throw new Error("Hãy viết và lưu kịch bản trước khi tạo lời đọc");
      docuNarration.set(project.dir, { polls: 0, total: 8, script: String(project.script.script_sha256 ?? ""), cancelled: false });
      return undefined as T;
    }
    case "docu_narration_status": return previewNarration(String(args.dir)) as T;
    case "docu_plan": docuPlans.set(String(args.dir), { polls: 0, cancelled: false }); return undefined as T;
    case "docu_plan_status": return previewVisual(String(args.dir)) as T;
    case "docu_cover": {
      const dir = String(args.dir);
      const edits = docuCovers.get(dir) ?? new Map();
      edits.set(String(args.source), { band: (args.band as [number, number] | null) ?? null, logos: (args.logos as number[][]) ?? [] });
      docuCovers.set(dir, edits);
      return { state: "COMPLETED", plan: true, warnings: [] } as T;
    }
    case "docu_slices": {
      const scenes = previewSampleScenes();
      for (const edited of args.scenes as Array<{ scene_id: string; slices: Array<{ source_id: string; start: number; at: number; cover: unknown }> }>) {
        const scene = scenes.find((item) => item.scene_id === edited.scene_id);
        if (!scene) throw new Error(`Không có cảnh ${edited.scene_id} trong kế hoạch hình ảnh`);
        scene.slices = edited.slices.map((piece, index) => {
          const end = edited.slices[index + 1]?.at ?? scene.end;
          return { source_id: piece.source_id, start: piece.start, end: piece.start + end - piece.at, at: piece.at, duration: end - piece.at, tier: -1,
            ...(piece.cover ? { cover: piece.cover } : {}) };
        });
      }
      return { state: "COMPLETED", scenes: (args.scenes as unknown[]).length, slices: scenes.reduce((sum, scene) => sum + scene.slices.length, 0) } as T;
    }
    case "docu_render": docuRenders.set(String(args.dir), { polls: 0, cancelled: false }); return undefined as T;
    case "docu_layers": {
      const dir = String(args.dir);
      docuSplit.add(dir);
      docuRenders.set(dir, { polls: 0, cancelled: false });
      return { graphics: true, captions: false, music: "generated", bed: `${dir}\\music_bed.wav` } as T;
    }
    // The layered draft (ADR-0063): built from the full render kept before the split.
    case "docu_edit_draft": return { state: "COMPLETED", audio: 62, texts: 11, markers: 43, subtitle_lines: 137, installed: true } as T;
    case "docu_render_status": return previewRender(String(args.dir)) as T;
    case "docu_render_options": {
      // A cancelled split puts the cards and music back.
      if (args.graphics || args.music !== "none") docuSplit.delete(String(args.dir));
      return { graphics: !!args.graphics, captions: !!args.captions, music: String(args.music), music_path: args.musicPath ?? null, sfx: args.sfx !== false, mix: args.mix === "mega" ? "mega" : args.mix === "standard" ? "standard" : "auto" } as T;
    }
    case "docu_capcut": return { state: "COMPLETED", folder: "C:\\Users\\me\\AppData\\Local\\CapCut\\User Data\\Projects\\com.lveditor.draft\\DubFlow - Three Gorges",
      name: "DubFlow - Three Gorges", clips: 18, duration: 64.1, captions: "D:\\Videos\\captions_en.srt" } as T;
    case "docu_launch_capcut": return undefined as T;
    case "docu_mcp_activity": {
      // A Claude session working over MCP: busy for 12 s, idle for 8 s.
      const project = [...docuProjects.values()][0];
      const now = Date.now(), busy = now % 20_000 < 12_000;
      const at = (ms: number) => new Date(now - ms).toISOString();
      return { schema_version: 1, updated: at(0),
        current: busy ? { tool: "render_rough_cut", label: "Dựng bản nháp", project: project?.dir ?? null, started: at(now % 20_000), client: "Codex" } : null,
        recent: [
          { tool: "set_framing", label: "Đổi khung hình: letterbox_235", project: project?.dir ?? null, started: at(60_000), finished: at(59_000), state: "done", message: "Dựng lại bản nháp (render_rough_cut) để thấy khung mới" },
          { tool: "replace_timeline_clip", label: "Thay lát cắt sc_022 #2 bằng src_04 từ 112.5 s", project: project?.dir ?? null, started: at(90_000), finished: at(89_500), state: "done", message: "Dựng lại bản nháp (render_rough_cut) để thấy thay đổi" },
          { tool: "discover_videos", label: "Tìm video trên bilibili: 湖北养猪大楼", project: null, started: at(300_000), finished: at(297_000), state: "failed", message: "bilibili: Platform requires verification in its browser." },
        ] } as T;
    }
    case "docu_mcp_connection": return { python: "D:\\Tools\\DubFlow\\versions\\1.1.47\\runtime\\python.exe", app: "D:\\Tools\\DubFlow\\versions\\1.1.47\\app",
      claudeCode: "claude mcp add dubflow --scope user -e PYTHONPATH=\"D:\\Tools\\DubFlow\\versions\\1.1.47\\app\" -- \"D:\\Tools\\DubFlow\\versions\\1.1.47\\runtime\\python.exe\" -B -m engine.dubflow.mcp",
      claudeDesktop: JSON.stringify({ mcpServers: { dubflow: { command: "D:\\Tools\\DubFlow\\versions\\1.1.47\\runtime\\python.exe", args: ["-B", "-m", "engine.dubflow.mcp"],
        env: { PYTHONPATH: "D:\\Tools\\DubFlow\\versions\\1.1.47\\app" } } } }, null, 2) } as T;
    case "codex_mcp_connection": return { config: codexMockConfig, codex: { state: codexMockAdded ? "current" : "other", path: "C:\\Users\\demo\\.codex\\config.toml",
      version: codexMockAdded ? "1.1.47" : "1.1.46" } } as T;
    case "codex_mcp_install": codexMockAdded = true; return { path: "C:\\Users\\demo\\.codex\\config.toml", backup: "C:\\Users\\demo\\.codex\\config.toml.dubflow-bak", replaced: true,
      codex: { state: "current", path: "C:\\Users\\demo\\.codex\\config.toml", version: "1.1.47" } } as T;
    case "antigravity_mcp_connection": return { config: antigravityMockConfig,
      antigravity: antigravityMockAdded ? { state: "current", path: "C:\\Users\\demo\\.gemini\\config\\mcp_config.json", version: "1.1.47" }
        : { state: "missing", path: "C:\\Users\\demo\\.gemini\\config\\mcp_config.json" } } as T;
    case "antigravity_mcp_install": antigravityMockAdded = true; return { path: "C:\\Users\\demo\\.gemini\\config\\mcp_config.json",
      backup: "C:\\Users\\demo\\.gemini\\config\\mcp_config.json.dubflow-bak", replaced: false,
      allowed_in: ["C:\\Users\\demo\\.gemini\\config\\config.json"],
      antigravity: { state: "current", path: "C:\\Users\\demo\\.gemini\\config\\mcp_config.json", version: "1.1.47" } } as T;
    case "docu_render_cancel": { const run = docuRenders.get(String(args.dir)); if (run) run.cancelled = true; return undefined as T; }
    case "docu_plan_cancel": { const run = docuPlans.get(String(args.dir)); if (run) run.cancelled = true; return undefined as T; }
    case "docu_narration_cancel": { const run = docuNarration.get(String(args.dir)); if (run) run.cancelled = true; return undefined as T; }
    case "docu_pick_file": {
      // Each video picked is another file, so a project can be made from picked files alone (2 sources at least).
      if (args.kind === "video") docuPicks++;
      const name = docuPicks > 1 ? `local-source-${docuPicks}` : "local-source";
      return (args.kind === "video" ? `D:\\Documentary\\${name}.mp4` : `D:\\Documentary\\${name}.srt`) as T;
    }
    // No agent installs a layered draft in the preview.
    case "edit_draft_mark": return { mark: null } as T;
    case "edit_project_load": {
      const path = String(args.outputPath);
      const product = /[\\/]video-(\d+)\.mp4$/i.exec(path);
      if (product) {
        // A re-made video (Mẫu) is a little longer when its script changed.
        const run = productRuns.get(path.replace(/[\\/]video-\d+\.mp4$/i, ""));
        return { duration: run?.durationMs ? run.durationMs / 1000 : 31.4, width: 1080, height: 1920, fps: 30, size_bytes: 9_800_000, has_audio: true,
          project: editProjects.get(path) ?? null, kind: "product", reviewable: false, variant: Number(product[1]),
          cues: [{ start_ms: 300, end_ms: 2600, text: "Nồi chiên không dầu 5 lít" }, { start_ms: 2850, end_ms: 6200, text: "chiên giòn mà không cần dầu" }] } as T;
      }
      if (/[\\/]compilation\.mp4$/i.test(path)) {
        return { duration: 202.5, width: 1920, height: 1080, fps: 30, size_bytes: 88_000_000, has_audio: true, project: editProjects.get(path) ?? null,
          kind: "compilation", reviewable: false, variant: null, cues: [] } as T;
      }
      if (/[\\/]documentary\.mp4$/i.test(path)) {
        return { duration: 640.4, width: 1920, height: 1080, fps: 30, size_bytes: 412_000_000, has_audio: true, project: editProjects.get(path) ?? null,
          kind: "docu", reviewable: false, variant: null, cues: [] } as T;
      }
      if (!/[\\/]final_vi\.mp4$/i.test(path)) {
        // Chỉnh sửa › Mở video trên máy: any video.
        return { duration: 96.8, width: 1920, height: 1080, fps: 30, size_bytes: 61_000_000, has_audio: true, project: editProjects.get(path) ?? null,
          kind: "file", reviewable: false, variant: null, cues: [] } as T;
      }
      return {
        duration: 154.2, width: 1024, height: 576, fps: 25, size_bytes: 46_000_000, has_audio: true,
        project: editProjects.get(path) ?? null, kind: "job", reviewable: true, variant: null,
        cues: reviewCues.map(({ cue_id, start_ms, end_ms, machine_text }) => ({ start_ms, end_ms, text: savedOverrides[cue_id] ?? machine_text })),
      } as T;
    }
    case "edit_stems": {
      // A dubbing job has its Vietnamese voice and original sound; Tách giọng adds the accompaniment.
      const path = String(args.outputPath);
      const dir = path.replace(/[\\/][^\\/]*$/, "");
      const run = previewSeparations.get(path);
      const progress = run ? Math.min(100, (Date.now() - run) / 60) : 0;
      const done = run !== undefined && progress >= 100;
      const job = /[\\/]final_vi\.mp4$/i.test(path);
      const splitAt = previewSplits.get(path);
      const splitProgress = splitAt === undefined ? 0 : Math.min(100, (Date.now() - splitAt) / 40);
      const splitDone = splitProgress >= 100;
      return {
        voice: job ? `${dir}\\editable\\dialogue_stem.wav` : null,
        source: job ? `${dir}\\editable\\source_audio.wav` : done ? `${dir}\\.dubflow-work\\edit\\stems\\source.wav` : null,
        // A job's own accompaniment came from the older model until Tách giọng runs again.
        background: done ? `${dir}\\.dubflow-work\\edit\\stems\\background.wav` : job ? `${dir}\\editable\\background_stem.wav` : null,
        separation: run === undefined ? null : done ? { state: "COMPLETED", progress: 100, message: "Đã tách giọng, nhạc và tiếng động." }
          : { state: "RUNNING", progress, message: progress < 8 ? "Đang tải bộ tách giọng lần đầu: 31/67 MB" : "Đang tách giọng gốc khỏi nhạc nền…" },
        outdated: job && !done,
        // Tách giọng also splits the accompaniment; a job's older one splits on request (edit_split).
        ...(done || (splitAt !== undefined && splitDone) ? { music: `${dir}\\.dubflow-work\\edit\\stems\\music.wav`, sfx: `${dir}\\.dubflow-work\\edit\\stems\\sfx.wav` } : {}),
        split: splitAt === undefined ? null : splitDone ? { state: "COMPLETED", progress: 100, message: "Đã tách nhạc và tiếng động." }
          : { state: "RUNNING", progress: splitProgress, message: "Đang tách nhạc và tiếng động…" },
      } as T;
    }
    case "edit_subs_extract": previewExtracts.set(String(args.outputPath), { at: Date.now(), language: String(args.language ?? "zh"), cancelled: false }); return undefined as T;
    case "edit_subs_extract_cancel": {
      const run = previewExtracts.get(String(args.outputPath));
      if (run) run.cancelled = true;
      return undefined as T;
    }
    case "edit_subs_extract_status": {
      const run = previewExtracts.get(String(args.outputPath));
      if (!run) return { state: "NONE" } as T;
      if (run.cancelled) return { state: "CANCELLED", progress: 0, message: "Đã hủy tách phụ đề." } as T;
      const progress = Math.min(100, (Date.now() - run.at) / 40);
      if (progress < 100) return { state: "RUNNING", progress, message: progress < 60 ? "Đang nghe lời thoại…" : "Đang dịch theo ngữ cảnh bằng Claude…" } as T;
      const zh = ["大家好，欢迎来到我的频道", "今天我们去看一座养猪的高楼", "这里一共有二十六层", "每一层都住着上千头猪"];
      const en = ["Hello everyone, welcome to my channel", "Today we visit a pig skyscraper", "It has twenty-six floors", "Each floor houses a thousand pigs"];
      const vi = ["Chào mọi người, chào mừng đến với kênh của mình", "Hôm nay chúng ta đi xem tòa nhà nuôi lợn", "Ở đây có tất cả hai mươi sáu tầng", "Mỗi tầng nuôi hàng nghìn con lợn"];
      const at = (index: number) => ({ start_ms: 1000 + index * 3000, end_ms: 3600 + index * 3000 });
      return { state: "COMPLETED", progress: 100, message: `Đã tách 4 câu ${run.language === "en" ? "tiếng Anh" : "tiếng Trung"}, 4 câu dịch bằng Claude.`, language: run.language,
        source: (run.language === "en" ? en : zh).map((text, index) => ({ ...at(index), text })), vi: vi.map((text, index) => ({ ...at(index), text })), warnings: [] } as T;
    }
    case "edit_split": previewSplits.set(String(args.outputPath), Date.now()); return undefined as T;
    case "edit_separate": previewSeparations.set(String(args.outputPath), Date.now()); return undefined as T;
    case "edit_separate_cancel": previewSeparations.delete(String(args.outputPath)); return undefined as T;
    case "edit_file_sizes": return (args.paths as string[]).map(() => 46_000_000) as T;
    case "edit_library": {
      // The other pages' finished videos, with made-up dates so the list has its groups.
      const now = Math.floor(Date.now() / 1000);
      const products = previewProductRuns().flatMap((run, runIndex) => (run.status?.videos ?? []).map((video: { index: number }) => ({
        path: `${run.dir}\\video-${video.index}.mp4`, kind: "product", title: `${run.name} · video ${video.index}`, modified: now - 3_600 * (2 + runIndex) - video.index * 60, size_bytes: 9_800_000 })));
      const compilations = previewCompilationRuns().filter((run) => run.video).map((run, index) => ({
        path: run.video!, kind: "compilation", title: run.spec.title, modified: now - 86_400 * (1 + index * 3), size_bytes: 88_000_000 }));
      const films = [...docuProjects.values()].map((project, index) => ({
        path: `${project.dir}\\documentary.mp4`, kind: "docu", title: project.spec.title, modified: now - 86_400 * (9 + index), size_bytes: 412_000_000 }));
      return [...products, ...compilations, ...films] as T;
    }
    case "edit_project_save": {
      const path = String(args.outputPath);
      if (args.keepOld === true && editProjects.has(path)) {
        editAside.set(path, [...(editAside.get(path) ?? []), editProjects.get(path)].slice(-5));
        console.info(`[preview] kept aside the draft the editor could not use: ${path}`);
      }
      editProjects.set(path, JSON.parse(JSON.stringify(args.project)));
      return null as T;
    }
    case "edit_export": {
      const request = args.request as { outputPath: string; folder: string; fileName: string; quality: string; segments: PreviewSegment[];
        media?: string[]; transitions?: Array<{ after: number; type: string; duration: number }>; overlays?: unknown[];
        audio?: unknown[]; mainVolume?: number; texts?: unknown[] };
      if (editRuns.get(request.outputPath) && previewEditStatus(request.outputPath).status?.state === "RUNNING") throw new Error("Video này đang được xuất");
      const taken = new Set((editExports.get(request.outputPath) ?? []).map((entry) => entry.path));
      const stem = request.fileName.replace(/\.mp4$/i, "").trim();
      let path = `${request.folder}/${stem}.mp4`;
      for (let number = 2; taken.has(path); number++) path = `${request.folder}/${stem} (${number}).mp4`;
      // Every transition but fade through black overlaps its neighbours.
      const duration = request.segments.reduce((total, segment) => total + (segment.end - segment.start) / segment.speed, 0)
        - (request.transitions ?? []).filter((joint) => joint.type !== "fade").reduce((total, joint) => total + joint.duration, 0);
      editRuns.set(request.outputPath, { started: Date.now(), cancelled: false, recorded: false,
        entry: { path, srt_path: path.replace(/\.mp4$/, ".srt"), created: Math.floor(Date.now() / 1000), duration, quality: request.quality,
          segments: request.segments, media: request.media ?? [], transitions: request.transitions ?? [], overlays: request.overlays ?? [],
          audio: request.audio ?? [], main_volume: request.mainVolume ?? 1, texts: request.texts ?? [] } });
      return { path } as T;
    }
    case "edit_subtitles_load": return {
      cues: reviewCues.map((cue) => {
        const text = savedOverrides[cue.cue_id] ?? cue.machine_text;
        return { ...cue, text, voice_text: savedVoice[cue.cue_id] ?? text, edited: cue.cue_id in savedOverrides };
      }),
      style: savedSubtitleStyle,
      // No asset protocol in a browser: the preview falls back to the final video with its note.
      source_path: "D:\\Videos\\Douyin\\phim-ngan-tap-1.mp4",
      mix_path: "D:\\Videos\\DubFlow Output\\preview\\editable\\final_mix.wav",
      dubbed: true,
      blur_regions: previewCaptions,
      cover: savedCover,
    } as T;
    case "edit_subtitles_apply": {
      const style = args.subtitleStyle as { font?: unknown } | null;
      if (!style || typeof style.font !== "string") throw new Error("Kiểu phụ đề không hợp lệ");
      savedOverrides = { ...(args.overrides as Record<string, string>) };
      savedVoice = { ...(args.voice as Record<string, string>) };
      savedSubtitleStyle = JSON.parse(JSON.stringify(style));
      const cover = args.cover as { style?: { mode?: unknown } } | null | undefined;
      if (cover && cover.style && typeof cover.style.mode !== "string") throw new Error("Kiểu che không hợp lệ");
      if (cover) savedCover = JSON.parse(JSON.stringify(cover));
      return "D:\\Videos\\DubFlow Output\\preview (sửa 1)" as T;
    }
    case "edit_status": return previewEditStatus(String(args.outputPath)) as T;
    case "edit_media_info": return previewMediaInfo(String(args.path)) as T;
    case "edit_audio_peaks": return previewPeaks(String(args.path)) as T;
    case "edit_cancel": {
      const run = editRuns.get(String(args.outputPath));
      if (run && Date.now() - run.started < EDIT_EXPORT_MS) run.cancelled = true;
      return null as T;
    }
    case "edit_check_cancel": {
      const run = editRuns.get(String(args.outputPath));
      if (run && run.entry.path === args.path && previewExportCheck(run).state === "RUNNING") run.checkStopped = true;
      return null as T;
    }
    case "reframe_info": return { width: 1080, height: 1920, vertical: true } as T;
    case "reframe_render": {
      const request = args.request as { outputPath: string };
      reframes.set(request.outputPath, { started: Date.now(), cancelled: false });
      return null as T;
    }
    case "reframe_status": {
      const path = String(args.outputPath), run = reframes.get(path);
      if (!run) return null as T;
      const state = run.cancelled ? "CANCELLED" : Date.now() - run.started > 6000 ? "COMPLETED" : "RUNNING";
      return { schema_version: 1, state,
        message: state === "COMPLETED" ? "Đã tạo video 16:9." : state === "CANCELLED" ? "Đã hủy đổi khung 16:9." : "Đang tạo video 16:9…",
        ...(state === "COMPLETED" ? { path: path.replace(/final_vi\.mp4$/i, "final_vi_16x9.mp4"), duration_ms: 30000 } : {}),
      } as T;
    }
    case "reframe_cancel": {
      const run = reframes.get(String(args.outputPath));
      if (run) run.cancelled = true;
      return null as T;
    }
    case "shorts_render": {
      const request = args.request as { outputPath: string; items: Array<{ title: string }> };
      shorts.set(request.outputPath, { started: Date.now(), cancelled: false, items: request.items });
      return null as T;
    }
    case "shorts_status": {
      const path = String(args.outputPath), run = shorts.get(path);
      if (!run) return null as T;
      const state = run.cancelled ? "CANCELLED" : Date.now() - run.started > 6000 ? "COMPLETED" : "RUNNING";
      const outputs = state === "COMPLETED" ? run.items.map((item, i) => ({
        path: path.replace(/final_vi\.mp4$/i, `shorts/short-${i + 1}.mp4`),
        text_path: path.replace(/final_vi\.mp4$/i, `shorts/short-${i + 1}.txt`), title: item.title,
        text: `${item.title}\nXem bản đầy đủ: Video mẫu trên kênh.\n`,
      })) : [];
      return { schema_version: 1, state, done: outputs.length, total: run.items.length, outputs,
        message: state === "COMPLETED" ? "Đã tạo Shorts." : state === "CANCELLED" ? "Đã hủy cắt Shorts." : "Đang tạo Shorts…" } as T;
    }
    case "shorts_cancel": {
      const run = shorts.get(String(args.outputPath));
      if (run) run.cancelled = true;
      return null as T;
    }
    case "compilation_render": {
      const request = args.request as { items: { lead: string }[]; intro: string; outro: string };
      const output = `D:/Videos/DubFlow Output/Tong hop - preview/run-${compilations.size.toString(16).padStart(12, "0")}`;
      const total = request.items.length + request.items.filter(item => item.lead).length + Number(Boolean(request.intro)) + Number(Boolean(request.outro));
      compilations.set(output, { started: Date.now(), cancelled: false, total });
      return output as T;
    }
    case "compilation_status": {
      const output = String(args.outputDir), run = compilations.get(output);
      if (!run) throw new Error("Không tìm thấy phiên tổng hợp");
      const done = Math.min(run.total, Math.floor((Date.now() - run.started) / 1000));
      const state = run.cancelled ? "CANCELLED" : done === run.total ? "COMPLETED" : "RUNNING";
      return { schema_version: 1, state, done, total: run.total, message: state === "COMPLETED" ? "Đã tạo video tổng hợp." : state === "CANCELLED" ? "Đã hủy tổng hợp." : "Đang tạo video tổng hợp…",
        path: state === "COMPLETED" ? `${output}/compilation.mp4` : null } as T;
    }
    case "compilation_cancel": {
      const run = compilations.get(String(args.outputDir));
      if (run) run.cancelled = true;
      return null as T;
    }
    case "compilation_runs": return previewCompilationRuns() as T;
    case "compilation_description": return "00:00 Mở đầu\n00:05 Phần 1: Video thứ nhất\n00:30 Phần 2: Video thứ hai\n\nNguồn: Tác giả (Bilibili) – https://example.org/video\n" as T;
    case "package_info": return { has_background_stem: true, voice_id: voices[0].voice_id } as T;
    case "package_video": {
      const request = args.request as { outputPath: string };
      packages.set(request.outputPath, { started: Date.now(), cancelled: false });
      return null as T;
    }
    case "package_status": {
      const path = String(args.outputPath), run = packages.get(path);
      if (!run) return null as T;
      const state = run.cancelled ? "CANCELLED" : Date.now() - run.started > 6000 ? "COMPLETED" : "RUNNING";
      return { schema_version: 1, state, message: state === "COMPLETED" ? "Đã tạo video đóng gói." : state === "CANCELLED" ? "Đã hủy đóng gói." : "Đang tạo video đóng gói…",
        ...(state === "COMPLETED" ? { path: path.replace(/final_vi\.mp4$/i, "final_vi_packaged.mp4") } : {}) } as T;
    }
    case "package_cancel": {
      const run = packages.get(String(args.outputPath));
      if (run) run.cancelled = true;
      return null as T;
    }
    case "source_credit_get": return (sourceCredits.has(String(args.outputPath)) ? { ...sourceCredits.get(String(args.outputPath))! } : null) as T;
    case "source_credit_set": {
      const credit = args.credit === null ? null : parseSourceCredit(args.credit);
      if (!credit) throw new Error("Thông tin nguồn không hợp lệ.");
      sourceCredits.set(String(args.outputPath), credit);
      return null as T;
    }
    case "ai_key_status": return Object.fromEntries([...previewKeys].map(([id, key]) => [id, `…${key.slice(-4)}`])) as T;
    case "ai_key_get": return (previewKeys.get(String(args.provider)) ?? null) as T;
    case "ai_key_set": previewKeys.set(String(args.provider), String(args.key).trim()); return `…${String(args.key).trim().slice(-4)}` as T;
    case "ai_key_delete": previewKeys.delete(String(args.provider)); return null as T;
    case "ai_key_page": return null as T;
    // Vibi.pro (#632) and ElevenLabs with its own key: a few voices per page, the models and a balance; previews play the sample tone.
    case "vibi_call": {
      const request = (args.request ?? {}) as Record<string, unknown>;
      const direct = request.service === "elevenlabs";
      if (request.action !== "presets" && !previewKeys.get(direct ? "elevenlabs" : "vibi") && !args.key) {
        throw new Error(direct ? "Chưa có khóa ElevenLabs; hãy dán khóa trong Cài đặt › Giọng đọc" : "Chưa có khóa Vibi.pro; hãy dán khóa trong Cài đặt › Giọng đọc Vibi.pro");
      }
      await new Promise((resolve) => setTimeout(resolve, 250));
      if (request.action === "me") return (direct ? { ok: true, email: "", name: "creator", credit_balance: 88000 }
        : { ok: true, email: "oscar@example.com", name: "Oscar", credit_balance: 182500 }) as T;
      if (request.action === "models") return { ok: true, models: request.provider === "minimax"
        ? [{ model_id: "speech-2.8-hd", name: "Speech 2.8 HD", description: "Chất lượng cao nhất" }, { model_id: "speech-2.8-turbo", name: "Speech 2.8 Turbo", description: "Nhanh, tiết kiệm" }]
        : [{ model_id: "eleven_multilingual_v2", name: "Eleven Multilingual v2", description: "Giọng tự nhiên nhất", can_use_style: true, can_use_speaker_boost: true },
          { model_id: "eleven_turbo_v2_5", name: "Eleven Turbo v2.5", description: "Nhanh, rẻ hơn khoảng 50 %", can_use_style: true, can_use_speaker_boost: true },
          { model_id: "eleven_flash_v2_5", name: "Eleven Flash v2.5", description: "Nhanh nhất", can_use_style: false, can_use_speaker_boost: true }] } as T;
      const filters = (request.filters ?? {}) as Record<string, string>;
      const page = Number(request.page ?? 0);
      const minimax = request.provider === "minimax";
      const names = minimax ? ["Deep Narrator", "Calm Woman", "Trusted Speaker", "Epic Trailer", "Wise Elder", "Young Explorer"]
        : ["Arnold", "Brian", "Rachel", "Adam", "Charlotte", "Daniel", "Matilda", "Josh", "Bella", "George", "Lily", "Callum"];
      const all = names.map((name, index) => ({ provider: minimax ? "minimax" : "elevenlabs", voice_id: minimax ? `English_${name.replace(/ /g, "")}` : `voice${index}${page}`,
        name: page ? `${name} ${page + 1}` : name, gender: index % 3 === 2 ? "female" : "male", age: ["middle aged", "young", "old"][index % 3],
        accent: ["american", "british", "australian"][index % 3], language: "en", languages: index % 2 ? ["en"] : ["en", "vi"],
        description: index % 2 ? "Giọng trầm, chắc, hợp thuyết minh tài liệu" : "Ấm, rõ, kể chuyện cuốn hút",
        preview_url: `https://storage.example/${index}.mp3`, image_url: "", tags: minimax ? ["Narration", "English"] : ["deep", "narrative story"], popularity: 1000 - index,
        ...(direct && request.source === "shared" ? { owner_id: `owner${index}` } : {}) }))
        .slice(0, direct && request.source === "mine" ? 3 : undefined)
        .filter((voice) => (!filters.search || voice.name.toLowerCase().includes(filters.search.toLowerCase()))
          && (!filters.gender || voice.gender === filters.gender.toLowerCase()));
      return { ok: true, voices: all, has_more: page < 2, total: minimax ? 312 : null } as T;
    }
    // Several keys per voice service (#1042): the list, and a check with made-up balances.
    case "voice_keys": return [...(previewVoiceKeys.get(String(args.provider)) ?? [])].map((key) => `…${key.slice(-4)}`) as T;
    case "voice_key_add": {
      const provider = String(args.provider), key = String(args.key).trim();
      const keys = previewVoiceKeys.get(provider) ?? [];
      if (key.length < 8) throw new Error("Khóa API không đúng dạng; hãy dán lại nguyên khóa");
      if (keys.includes(key)) throw new Error("Khóa này đã có trong danh sách");
      keys.push(key);
      previewVoiceKeys.set(provider, keys);
      previewKeys.set(provider, keys[0]);
      return keys.map((each) => `…${each.slice(-4)}`) as T;
    }
    case "voice_key_remove":
    case "voice_key_promote": {
      const provider = String(args.provider), index = Number(args.index);
      const keys = previewVoiceKeys.get(provider) ?? [];
      const [taken] = keys.splice(index, 1);
      if (command === "voice_key_promote" && taken) keys.unshift(taken);
      previewVoiceKeys.set(provider, keys);
      if (keys[0]) previewKeys.set(provider, keys[0]); else previewKeys.delete(provider);
      return keys.map((each) => `…${each.slice(-4)}`) as T;
    }
    case "voice_keys_check": {
      await new Promise((resolve) => setTimeout(resolve, 400));
      const keys = previewVoiceKeys.get(String(args.service)) ?? [];
      return keys.map((key, index) => key.includes("bad") ? { index, masked: `…${key.slice(-4)}`, ok: false, code: "KEY_INVALID", message: "Khóa sai" }
        : { index, masked: `…${key.slice(-4)}`, ok: true, credit_balance: key.includes("empty") ? 0 : 40000 - index * 12500, limit: 100000,
          resets_at: Math.floor(Date.now() / 1000) + 9 * 86400 }) as T;
    }
    case "vibi_preview":
    case "vibi_sample": await new Promise((resolve) => setTimeout(resolve, 600)); return "C:\\Users\\preview\\AppData\\Local\\DubFlow\\vibi-samples\\sample.mp3" as T;
    case "release_info": return { version: "0.1.0", channel: "preview", backend: "mock" } as T;
    // Nghe thử: a short tone stands in for the voice; the first one takes a moment, like the real model.
    case "voice_sample": await new Promise((resolve) => setTimeout(resolve, 1200)); return `C:\\Users\\preview\\AppData\\Local\\DubFlow\\voice-samples\\${String(args.voiceId)}.wav` as T;
    case "voice_catalog": return { default_voice_id: voices[0].voice_id, voices } as T;
    case "pick_files": {
      picked += 1;
      return [`D:\\Videos\\Douyin\\phim-ngan-tap-${picked}.mp4`, `D:\\Videos\\Bilibili\\review-dien-thoai-${picked}.mkv`] as T;
    }
    case "pick_edit_files": {
      picked += 1;
      return [`D:\\Videos\\Douyin\\phim-ngan-tap-${picked}.mp4`, `D:\\Logo\\logo-kenh-${picked}.png`] as T;
    }
    case "edit_save_recording": return "D:\\Videos\\DubFlow Output\\preview\\thu-am\\giong-1.m4a" as T;
    case "edit_versions": return previewVersions.filter((item) => item.id.startsWith("v-")).map(({ project: _, ...item }) => item) as T;
    case "edit_templates": return previewVersions.filter((item) => item.id.startsWith("t-")).map(({ project: _, ...item }) => item) as T;
    case "edit_version_save": case "edit_template_save": {
      const id = `${command === "edit_version_save" ? "v" : "t"}-${Date.now()}`;
      const entry = { id, name: String(args.name), saved_at: Math.floor(Date.now() / 1000), summary: typeof args.summary === "string" ? args.summary : null,
        project: command === "edit_version_save" ? args.project : args.layers };
      previewVersions.unshift(entry);
      return { id, name: entry.name, saved_at: entry.saved_at } as T;
    }
    case "edit_version_load": case "edit_template_load": return (previewVersions.find((item) => item.id === args.id)?.project ?? null) as T;
    case "edit_version_delete": case "edit_template_delete": previewVersions = previewVersions.filter((item) => item.id !== args.id); return null as T;
    case "pick_lut": return "D:\\LUT\\Teal Orange Cinematic.cube" as T;
    // Bản xem nhẹ: the browser preview plays nothing heavy.
    case "edit_proxy": return { state: "none" } as T;
    case "edit_lut_frame": return await previewFrame(Number(args.time), false) as T;
    case "expand_video_paths": return (args.paths as string[]).filter((path) => /\.(mp4|mkv|mov|avi|webm|m4v)$/i.test(path)) as T;
    case "pick_folder": return "D:/Videos/Kết quả DubFlow" as T;
    case "glossary_export": return `D:\\Tai lieu\\${String(args.fileName)}` as T;
    // The last start, for checks of the browser preview (never in the app).
    case "start_job": (globalThis as Record<string, unknown>).__previewLastStart = args; running.set(String(args.jobId), { startedAt: Date.now(), dubbing: !!args.enableDubbing, cancelled: false }); return null as T;
    case "cancel_job": { const job = running.get(String(args.jobId)); if (job) job.cancelled = true; return null as T; }
    case "job_status": return status(String(args.jobId)) as T;
    case "open_path": case "reveal_path": case "reveal_download": console.info(`[preview] ${command}`, args.path); return null as T;
    case "fetch_url": {
      const scanId = `link-${Date.now().toString(16)}${Math.random().toString(16).slice(2, 6)}`;
      const title = typeof args.title === "string" && args.title.trim() ? args.title.trim().slice(0, 200) : null;
      linkFetches.set(scanId, { url: String(args.url), title, startedAt: Date.now() });
      return { status: fetchStatus(scanId), output_dir: `D:/Videos/DubFlow Output/${title ?? scanId} - vi/${scanId}` } as T;
    }
    case "fetch_status": return fetchStatus(String(args.scanId)) as T;
    case "link_titled_output": return String(args.outputDir) as T;
    case "withdraw_fetch": case "cancel_fetch": return linkFetches.delete(String(args.scanId)) as T;
    case "default_download_dir": return "D:/Videos/DubFlow Downloads" as T;
    case "keep_download": {
      const name = String(args.title ?? "video").replace(/[<>:"/\\|?*\u0000-\u001f]/g, "").trim().slice(0, 120) || "video";
      return `${typeof args.folder === "string" && args.folder ? args.folder : "D:/Videos/DubFlow Downloads"}/${name}.mp4` as T;
    }
    // A plain check is "ready"; a forced refresh stands for a fresh session.
    case "ensure_douyin_session": if (args.force) douyinSession = true; return "ready" as T;
    case "douyin_account": return { logged_in: false } as T;
    case "douyin_logout": douyinSession = false; return null as T;
    case "douyin_view_open": case "douyin_view_bounds": case "douyin_view_close": return null as T;
    case "ensure_bilibili_session": return (bilibiliSession === "done" ? "logged_in" : "anonymous") as T;
    case "bilibili_account": return { done: { logged_in: true, state: "logged_in", vip: false },
      half: { logged_in: false, state: "not_logged_in", vip: false }, none: { logged_in: false, state: "anonymous", vip: false } }[bilibiliSession] as T;
    case "bilibili_logout": bilibiliSession = "none"; return null as T;
    case "save_bilibili_session": bilibiliSession = "done"; return 9 as T;
    // Opening the login page and closing it without "Xong" leaves a login half way (a cookie Bilibili does not accept).
    case "bilibili_view_open": if (bilibiliSession === "none") bilibiliSession = "half"; return null as T;
    case "bilibili_view_bounds": case "bilibili_view_close": return null as T;
    case "check_update": return { ok: true, available: true, version: "0.3.0", channel: "candidate", notes: "DubFlow 0.3.0", setup: { size_bytes: 325_000_000 } } as T;
    case "download_update": return { ok: true, path: "C:/Users/preview/AppData/Local/DubFlow/updates/DubFlow-0.3.0-windows-x64-setup.exe", version: "0.3.0" } as T;
    case "install_update": case "restart_app": return null as T;
    case "storage_report": await new Promise((resolve) => setTimeout(resolve, 700)); return previewStorageReport() as T;
    case "storage_clean": await new Promise((resolve) => setTimeout(resolve, 1200)); return previewStorageClean(args.categories as string[], args.olderThanDays) as T;
    case "storage_free": return Math.round(123.1 * GB) as T;
    case "list_versions": return { ok: true, current: "0.2.0-rc6", versions: [
      { version: "0.2.0-rc6", channel: "candidate", installed_at_utc: "2026-10-25T00:00:00Z" },
      { version: "0.2.0-rc5", channel: "candidate", installed_at_utc: "2026-10-24T00:00:00Z" },
    ] } as T;
    case "activate_version": return { ok: true, current_version: String(args.version) } as T;
    case "review_speakers": return [
      { id: "S1", gender: "female", voice_id: "vi-truc-ly-vieneu3-v1", cues: 9 },
      { id: "S2", gender: "male", voice_id: "vi-adam-bua-vieneu3-v1", cues: 5 },
    ] as T;
    case "post_suggestions": return { ok: true,
      titles: ["Tiên hiệp: Bí mật linh kiếm thức tỉnh (Vietsub)", "Thanh linh kiếm này đã ngủ yên suốt 300 năm!", "Linh kiếm khiến ai cũng bất ngờ"],
      description: "Thanh linh kiếm này đã ngủ yên suốt 300 năm! Vì sao một đệ tử tu tiên lại đánh thức được linh kiếm?\n#vietsub",
      hashtags: ["#linhkiem", "#tienhiep", "#phimtienhiep", "#vietsub", "#trungquoc"], keywords: [] } as T;
    case "discover": {
      // The real adapters take a second or two; sources answer one after another.
      await new Promise((resolve) => setTimeout(resolve, args.platform === "youtube" ? 900 : args.platform === "skypixel" ? 600 : 300));
      // A phrase with "chặn" shows Bilibili's risk-control refusal.
      if (args.platform === "bilibili" && args.action === "search" && /chặn|阻止/.test(String(args.query ?? ""))) {
        return { ok: false, code: "BLOCKED", message: "preview" } as T;
      }
      return previewDiscover(String(args.platform), String(args.action), Number(args.page ?? 1), args.cursor ? String(args.cursor) : null, args.id ? String(args.id) : null,
        String(args.query ?? "")) as T;
    }
    // The page itself is not shown in a browser: the panel's placeholder box stands in for it.
    case "open_discovery": previewDiscoveryUrl = previewDiscoveryPage(String(args.platform), String(args.kind), String(args.query)); return previewDiscoveryUrl as T;
    case "discovery_view_url": return previewDiscoveryUrl as T;
    case "discovery_view_close": previewDiscoveryUrl = null; console.info("[preview] discovery_view_close"); return null as T;
    case "discovery_view_show": case "discovery_view_bounds": case "discovery_view_hide": case "discovery_view_back": case "discovery_view_reload":
      if (previewDiscoveryUrl === null && command === "discovery_view_show") throw "Hãy mở trang khám phá trước";
      console.info(`[preview] ${command}`, args ?? "");
      return null as T;
    case "scroll_discovery": return null as T;
    case "translate_terms": {
      const terms = args.terms as string[];
      // Titles take a moment, like the local translator, so "Đang dịch…" shows.
      if (terms.some((term) => PREVIEW_GLOSS.has(term))) await new Promise((resolve) => setTimeout(resolve, 900));
      return { ok: true, items: terms.map((term) => PREVIEW_GLOSS.get(term) ?? `(nghĩa) ${term}`) } as T;
    }
    case "translate_query": {
      const text = String(args.text ?? "").trim();
      await new Promise((resolve) => setTimeout(resolve, 400));
      if (args.target === "en") {
        const english: Record<string, string> = { "白鹤滩水电站": "Baihetan Hydropower Station", "养猪大楼": "pig farming building" };
        return { ok: true, text: english[text] ?? `English ${text.replace(/[^\x00-\x7f]/g, "").trim() || "footage"}`, engine: "preview" } as T;
      }
      const known: Record<string, string> = { "nuôi lợn": "养猪", "tháp nuôi lợn": "养猪大楼", "ẩm thực": "美食", "tiên hiệp": "仙侠", "đập thủy điện bạch hạc than": "白鹤滩水电站" };
      return { ok: true, text: known[text.toLowerCase()] ?? `中文 ${text}`, engine: "preview" } as T;
    }
    case "collect_discovery": return previewCollected(String(args.platform)) as T;
    case "xinpianchang_media": {
      await new Promise((resolve) => setTimeout(resolve, 700));
      return { url: `https://us-xpc5.xpccdn.com/preview-${String(args.url).slice(-8)}.mp4?e=1&s=preview`, width: 1280, height: 720, hd_locked: true } as T;
    }
    case "review_clip": return previewTone(Number(args.endMs) - Number(args.startMs), Boolean(args.source)) as T;
    // No asset protocol in a browser: the player shows its placeholder.
    case "allow_media": return null as T;
    case "sfx_status": return previewSfxStatus() as T;
    case "sfx_install": if (!sfxDownloadStarted) sfxDownloadStarted = Date.now(); return previewSfxStatus() as T;
    case "sfx_path": return (previewSfxStatus().installed ? `C:\\Users\\preview\\AppData\\Local\\DubFlow\\sfx\\v1\\sounds\\${String(args.id)}.ogg` : null) as T;
    case "pick_audio_folder": return PREVIEW_AUDIO_FOLDER as T;
    case "user_audio_list": return PREVIEW_AUDIO_FILES.map((name, index) => ({
      path: `${String(args.folder)}\\${name}`, name, size_bytes: 180_000 + index * 731_000 })) as T;
    case "audio_info": {
      const path = String(args.path);
      return { path, title: (path.split(/[\\/]/).pop() ?? path).replace(/\.[^.]*$/, ""), duration: previewAudioSeconds(path), size_bytes: 900_000 } as T;
    }
    case "pick_audio_files": return [`${PREVIEW_AUDIO_FOLDER}\\tieng-vo-tay.mp3`] as T;
    case "expand_audio_paths": return (args.paths as string[]).filter((path) => /\.(mp3|wav|ogg|m4a|aac|flac)$/i.test(path)) as T;
    case "video_frame": return await previewFrame(Number(args.position), /final_vi\.mp4$/i.test(String(args.sourcePath))) as T;
    case "thumbnail_frame": return await (/\.(png|jpe?g|webp|bmp)$/i.test(String(args.path)) ? previewBackgroundImage(1080, 1920, 28) : previewFrame(Math.min(1, Number(args.time) / 60))) as T;
    case "thumbnail_save": return `${String(args.folder)}\\${String(args.name)}.${args.format === "png" ? "png" : "jpg"}` as T;
    case "thumbnail_reveal": return undefined as T;
    case "save_douyin_session": douyinSession = true; return 12 as T;
    case "review_cues": return reviewCues.map((cue) => ({ ...cue, text: savedOverrides[cue.cue_id] ?? cue.machine_text, edited: cue.cue_id in savedOverrides })) as T;
    case "save_review": savedOverrides = { ...(args.overrides as Record<string, string>) }; return "D:\Videos\DubFlow Output\preview" as T;
    case "pick_product_files": return (args.kind === "music" ? ["D:/Nhac/nen.mp3"] : args.kind === "background" ? ["D:/Anh/nen-doc-1080x1920.png"] : args.kind === "media" ? ["D:/Anh/hop.jpg", "D:/Anh/nhan.png", "D:/Clip/doi-tac.mp4"] : ["D:/Anh/hop.jpg", "D:/Anh/nhan.png"]) as T;
    case "product_image": {
      const background = previewBackgrounds.find((entry) => entry.path === String(args.path));
      return await (background ? previewBackgroundImage(background.width, background.height, background.hue) : previewFrame(String(args.path).length % 3 / 3)) as T;
    }
    case "product_backgrounds": return previewBackgrounds.map(({ hue: _hue, ...entry }) => entry) as T;
    case "product_background_add": {
      const id = "c".repeat(64);
      if (!previewBackgrounds.some((entry) => entry.id === id)) {
        previewBackgrounds.unshift({ id, extension: "png", name: "nen-doc-1080x1920.png", width: 1080, height: 1920, path: `C:\\Users\\preview\\AppData\\Local\\DubFlow\\backgrounds\\${id}.png`, hue: 330 });
      }
      const { hue: _hue, ...entry } = previewBackgrounds.find((item) => item.id === id)!;
      return entry as T;
    }
    case "product_background_delete": {
      const index = previewBackgrounds.findIndex((entry) => entry.id === String(args.id));
      if (index >= 0) previewBackgrounds.splice(index, 1);
      return null as T;
    }
    // ADR-0065: SKU projects kept in memory, saved by revision like product_project.rs.
    case "product_project_create": {
      const project = { ...(args.project as Record<string, unknown>) };
      const sku = String(project.sku_id ?? "").replace(/[^A-Za-z0-9]/g, "").slice(0, 12) || (previewProjects.size + 1).toString(16).padStart(8, "0");
      const dir = `D:\\Videos\\DubFlow Output\\Ban hang - ${String(project.name ?? "").trim() || "san pham"} [${sku}]`;
      const now = Date.now();
      const stored = { ...project, schema_version: 1, id: `sku-${sku.toLowerCase().padStart(12, "0").slice(0, 12)}`, revision: 1, created_at: now,
        updated_at: now, updated_by: "app", renders: [] };
      previewProjects.set(dir, stored);
      return { dir, project: stored } as T;
    }
    case "product_project_read": {
      const stored = previewProjects.get(String(args.dir));
      if (!stored) throw new Error("Thư mục này chưa có dự án sản phẩm (product.json)");
      return { dir: String(args.dir), project: stored } as T;
    }
    case "product_project_save": {
      const dir = String(args.dir);
      const stored = previewProjects.get(dir);
      if (!stored) throw new Error("Thư mục này chưa có dự án sản phẩm (product.json)");
      if (stored.revision !== args.baseRevision) return { saved: false, project: stored } as T;
      const revision = Number(stored.revision) + 1;
      // host fields (#1109): reference photos and each item's check stay as stored; a new photo/clip starts unchecked
      const checks = new Map((stored.footage_items as Record<string, unknown>[] | undefined ?? []).map((item) => [String(item.path).toLowerCase(), item.match]));
      const footage = ((args.project as Record<string, unknown>).footage_items as Record<string, unknown>[] | undefined ?? []).map((item) => ({
        ...item, id: typeof item.id === "string" && item.id ? item.id
          : `f-${[...String(item.path).toLowerCase()].reduce((hash, char) => Math.imul(hash ^ char.charCodeAt(0), 16777619) >>> 0, 2166136261).toString(16).padStart(8, "0")}`,
        match: checks.get(String(item.path).toLowerCase()) ?? { status: "UNCHECKED", reason_vi: "", confidence: 0, override: false, cache_key: "", checked_at: null } }));
      previewProjects.set(dir, { ...(args.project as Record<string, unknown>), id: stored.id, created_at: stored.created_at, renders: stored.renders,
        reference_images: stored.reference_images ?? [], footage_items: footage, revision, updated_at: Date.now(), updated_by: "app" });
      return { saved: true, revision } as T;
    }
    case "product_project_from_run": {
      const run = String(args.runDir);
      const dir = run.replace(/[\\/]run-[0-9a-f]+$/i, "");
      const spec = previewSpec(run).spec;
      const now = Date.now();
      const stored = { schema_version: 1, id: "sku-00000000aaaa", revision: 1, created_at: now, updated_at: now, updated_by: "app", name: spec.name,
        price: spec.price, scripts: spec.variants.map((text: string) => ({ text, use: true })), footage_items: spec.visuals.map((path: string) => ({ path, use: true, origin: "local" })),
        voice_id: spec.voice_id, speed: spec.speed, template: spec.template, renders: [{ run: run.split(/[\\/]/).pop(), state: "COMPLETED" }] };
      previewProjects.set(dir, stored);
      return { dir, project: stored } as T;
    }
    case "product_projects": return [...previewProjects.entries()].sort((a, b) => Number(b[1].updated_at) - Number(a[1].updated_at)).map(([dir, project]) => ({
      dir, id: project.id, name: project.name ?? "", sku_id: project.sku_id ?? "", source_platform: project.source_platform ?? "manual",
      updated_at: project.updated_at, footage: Array.isArray(project.footage_items) ? project.footage_items.length : 0,
      references: Array.isArray(project.reference_images) ? project.reference_images.length : 0,
      renders: Array.isArray(project.renders) ? project.renders.length : 0,
    })) as T;
    // #1109: reference photos and the match check, answered like product_match.rs (the check "runs" for 3 s).
    case "product_reference_add": {
      const dir = String(args.dir);
      const project = previewProject(dir);
      const references = Array.isArray(project.reference_images) ? project.reference_images as Record<string, unknown>[] : [];
      for (const path of args.paths as string[]) {
        const sha = [...path].reduce((hash, char) => (hash * 31 + char.charCodeAt(0)) >>> 0, 7).toString(16).padStart(16, "0").repeat(4).slice(0, 64);
        if (references.length >= 10 || references.some((item) => item.sha256 === sha)) continue;
        references.push({ file: `reference/${sha.slice(0, 16)}.${/\.png$/i.test(path) ? "png" : "jpg"}`, sha256: sha, from_url: "", w: 1080, h: 1080 });
      }
      previewMatchReset(project);
      return previewSaved(dir, { ...project, reference_images: references }) as T;
    }
    // #1111 Nguồn sản phẩm: the page is not drawn in the preview; a reading and the clipboard are answered like affiliate.rs.
    case "affiliate_view_open": {
      // #1160: a pasted link opens on its tab; the host refuses a short affiliate link or a page off the allowlists.
      const link = String(args.url ?? "");
      if (link && (!/^https:\/\/([a-z0-9-]+\.)*(shopee\.vn|tiktok\.com|1688\.com|taobao\.com|tmall\.com)\//i.test(link) || /^https:\/\/(s\.shopee\.vn|vt\.tiktok\.com|vm\.tiktok\.com)\//i.test(link))) {
        throw "Link không mở được ở đây: chỉ trang https của Shopee, Shopee Affiliate, TikTok Shop, 1688 hoặc Taobao.";
      }
      previewHubSite = String(args.site);
      console.info("[preview] affiliate_view_open", args.site, link);
      return (link || `https://${previewHubSite}.example/`) as T;
    }
    case "affiliate_view_bounds": case "affiliate_view_show": case "affiliate_view_hide": case "affiliate_view_back": case "affiliate_view_reload": return null as T;
    case "affiliate_view_close": previewHubSite = ""; console.info("[preview] affiliate_view_close"); return null as T;
    case "affiliate_read":
      if (!previewHubSite) throw "Hãy mở trang Shopee hoặc TikTok Shop trước";
      return {
        platform: previewHubSite.startsWith("tiktok") ? "tiktok_shop" : "shopee",
        productUrl: "https://shopee.vn/Binh-giu-nhiet-500ml-i.123.456", name: "Bình giữ nhiệt inox 500ml", price: "₫189.000",
        description: "Giữ nóng 12 giờ, giữ lạnh 24 giờ.\nInox 304, nắp chống tràn.", shopName: "Gia Dụng Xanh", commission: "",
        rating: "4.9", sold: "Đã bán 3,4k", estCommission: "",
        affiliateLinks: [], missing: ["Hoa hồng", "Link affiliate"],
        images: ["https://down-vn.img.susercontent.com/file/preview-a", "https://down-vn.img.susercontent.com/file/preview-b",
          "https://down-vn.img.susercontent.com/file/preview-c", "https://down-vn.img.susercontent.com/file/preview-d"],
        // #1160: the shop's video, a buyer's video, buyers' reviews and photos (a TikTok page has no Shopee videos).
        videos: previewHubSite.startsWith("tiktok") ? [] : [
          { url: "https://down-tx-vn.vod.susercontent.com/api/v4/11110105/mms/vn-preview-shop.16000081.mp4", buyer: false },
          { url: "https://cvf.shopee.vn/file/api/v4/11110105/mms/vn-preview-buyer.16000081.mp4", buyer: true }],
        reviews: [
          { stars: 5, variant: "Xanh rêu, 500ml", text: "Chất lượng sản phẩm: tốt / Giữ nóng thật, sáng pha trà tới chiều vẫn ấm. Nắp kín, bỏ balo không đổ.", media: true },
          { stars: 5, variant: "Trắng, 500ml", text: "Bình nhẹ, cầm vừa tay, rửa dễ.", media: false },
          { stars: 4, variant: "", text: "Giữ lạnh tốt nhưng nắp hơi khó vặn lúc đầu.", media: false }],
        buyerPhotos: ["https://down-vn.img.susercontent.com/file/preview-buyer-1"],
      } as T;
    case "affiliate_clipboard_link": return "https://s.shopee.vn/PreviewAb12" as T;
    // #1133 Quét danh sách trên trang and Kho ứng viên, answered like affiliate.rs / affiliate_candidates.rs.
    case "affiliate_list_scan": {
      if (!previewHubSite || previewHubSite === "1688" || previewHubSite === "taobao") throw "Hãy mở trang Shopee hoặc TikTok Shop trước";
      const before = previewCandidates.length;
      const tiktok = previewHubSite.startsWith("tiktok");
      // Three shops sell each model under one title: three products, never merged by the title.
      const badges = ["mall", "preferred_plus", "preferred", "normal"];
      for (let index = 1; index <= 24; index += 1) {
        const key = tiktok ? `tiktok_shop:17290000000${index}` : `shopee:${9000 + index}`;
        const known = previewCandidates.find((item) => item.candidate_key === key);
        const price = (89 + index * 10) * 1000, rate = (index % 9) + 3;
        const item = {
          candidate_key: key, platform: tiktok ? "tiktok_shop" : "shopee", shop_id: tiktok ? "" : String(120 + (index % 3)),
          item_id: tiktok ? `17290000000${index}` : String(9000 + index),
          title: `${tiktok ? "Quạt mini cầm tay" : "Bình giữ nhiệt inox"} mẫu ${Math.ceil(index / 3)}`,
          price_text: `₫${(89 + index * 10)}.000`, price_vnd: price,
          commission_rate_text: `${rate}%`, commission_rate_pct: rate, commission_amount_text: "", est_commission_vnd: Math.round(price * rate / 100),
          is_xtra: index % 5 === 0, shop_badge: badges[index % 4], sold_text: `Đã bán ${index * 37}`, sold_count: index * 37,
          rating_text: "4.8", shop_name: `Gia Dụng ${["Xanh", "Việt", "Nhà Bếp"][index % 3]}`,
          product_url: tiktok ? `https://shop.tiktok.com/view/product/17290000000${index}` : `https://shopee.vn/Binh-giu-nhiet-i.123.${9000 + index}`,
          image_url: "", scanned_at: Date.now(), status: known?.status ?? "new", note_vi: known?.note_vi ?? "", project_dir: known?.project_dir ?? "",
        };
        if (known) Object.assign(known, item); else previewCandidates.push(item);
      }
      const added = previewCandidates.length - before;
      const newKeys = previewCandidates.slice(before).map((item) => String(item.candidate_key));
      return { url: `https://${tiktok ? "www.tiktok.com/shop/s" : "shopee.vn/search"}?keyword=preview`, platform: tiktok ? "tiktok_shop" : "shopee",
        newKeys, pageTotal: 24, added, updated: 24 - added, total: previewCandidates.length, dropped: 0, remaining: 0 } as T;
    }
    // #1303: what the page shows, as affiliate.rs::affiliate_view_state answers.
    case "affiliate_view_state": {
      if (!previewHubSite) return { open: false, url: "", platform: "", readable: false } as T;
      const store = !["1688", "taobao"].includes(previewHubSite);
      return { open: true, url: `https://${previewHubSite}.example/`, platform: store ? (previewHubSite.startsWith("tiktok") ? "tiktok_shop" : "shopee") : previewHubSite,
        readable: store } as T;
    }
    case "affiliate_view_go": console.info("[preview] affiliate_view_go", args.url); return String(args.url) as T;
    case "affiliate_candidates_list": {
      const query = (args.query ?? {}) as Record<string, unknown>;
      const keyword = String(query.keyword ?? "").toLowerCase();
      const minRate = Number(query.min_commission_pct) || 0;
      const sort = String(query.sort_by ?? "est_commission_desc");
      const rows = previewCandidates.filter((item) => (query.platform === "all" || !query.platform || item.platform === query.platform)
        && (query.status === "all" || (query.status ?? "new") === item.status)
        && (Number(item.commission_rate_pct) || 0) >= minRate
        && (query.shop_badge === "all" || !query.shop_badge || item.shop_badge === query.shop_badge)
        && (query.is_xtra === undefined || item.is_xtra === query.is_xtra)
        && (!keyword || `${item.title} ${item.shop_name}`.toLowerCase().includes(keyword)));
      const fields: Record<string, string> = { est_commission_desc: "est_commission_vnd", commission_desc: "commission_rate_pct", sold_desc: "sold_count", price_desc: "price_vnd" };
      const value = (item: Record<string, unknown>) => Number(item[fields[sort] ?? "scanned_at"]) || 0;
      rows.sort((a, b) => value(b) - value(a));
      const offset = Number(query.offset) || 0, limit = Math.min(Number(query.limit) || 50, 200);
      return { total_count: previewCandidates.length, filtered_count: rows.length, offset, limit, has_more: offset + limit < rows.length,
        items: rows.slice(offset, offset + limit), skipped: 0 } as T;
    }
    case "affiliate_candidates_mark": {
      const keys = args.keys as string[];
      for (const item of previewCandidates) if (keys.includes(String(item.candidate_key))) item.status = String(args.status);
      return keys.length as T;
    }
    case "affiliate_candidates_clear": { const removed = previewCandidates.length; previewCandidates.length = 0; return removed as T; }
    // #1112: a 1688 / Taobao page's titles and intro videos, and footage joining the project like product_footage.rs.
    case "affiliate_source_read":
      if (previewHubSite !== "1688" && previewHubSite !== "taobao") throw "Hãy mở trang sản phẩm 1688 hoặc Taobao trước";
      return {
        platform: previewHubSite, pageUrl: previewHubSite === "1688" ? "https://detail.1688.com/offer/7001.html" : "https://item.taobao.com/item.htm?id=7001",
        keywords: ["不锈钢保温杯500ml大容量 男女便携", "保温杯 316不锈钢"],
        videos: ["https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/preview-a.mp4", "https://img.alicdn.com/imgextra/i1/preview-b.mp4"],
      } as T;
    case "product_reference_folder": console.info("[preview] product_reference_folder", args.dir); return null as T;
    case "product_project_keywords": {
      const dir = String(args.dir);
      const project = previewProject(dir);
      const known = Array.isArray(project.source_keywords_zh) ? project.source_keywords_zh as string[] : [];
      const keywords = [...new Set([...(args.keywords as string[]), ...known])].slice(0, 10);
      return previewSaved(dir, { ...project, source_keywords_zh: keywords }) as T;
    }
    case "product_footage_fetch": case "product_footage_import": {
      const dir = String(args.dir);
      const project = previewProject(dir);
      const footage = Array.isArray(project.footage_items) ? [...project.footage_items as Record<string, unknown>[]] : [];
      const failed: Array<{ url: string; error: string }> = [];
      const added: string[] = [];
      const links = command === "product_footage_fetch" ? args.urls as string[] : [String(args.path)];
      for (const link of links) {
        if (link.endsWith("-b.mp4")) {
          failed.push({ url: link, error: "Máy chủ video từ chối (HTTP 403)" });
          continue;
        }
        const sha = [...link].reduce((hash, char) => (hash * 31 + char.charCodeAt(0)) >>> 0, 7).toString(16).padStart(16, "0").slice(0, 16);
        const path = command === "product_footage_fetch" ? `${dir}\\footage\\${String(args.origin)}-${sha}.mp4` : `${dir}\\footage\\${link.split(/[\\/]/).pop()}`;
        if (!footage.some((item) => String(item.path).toLowerCase() === path.toLowerCase())) {
          footage.push({ path, origin: command === "product_footage_fetch" ? String(args.origin) : String(args.origin ?? "discover"), page_url: String(args.pageUrl ?? ""), use: true,
            match: { status: "UNCHECKED", reason_vi: "", confidence: 0, override: false, cache_key: "", checked_at: null } });
        }
        added.push(path);
      }
      const saved = previewSaved(dir, { ...project, footage_items: footage }) as Record<string, unknown>;
      return (command === "product_footage_fetch" ? { ...saved, added, failed } : { ...saved, path: added[0] ?? "" }) as T;
    }
    case "product_reference_fetch": {
      const dir = String(args.dir);
      const project = previewProject(dir);
      const references = Array.isArray(project.reference_images) ? project.reference_images as Record<string, unknown>[] : [];
      const failed: Array<{ url: string; error: string }> = [];
      let added = 0;
      for (const url of args.urls as string[]) {
        const sha = [...url].reduce((hash, char) => (hash * 31 + char.charCodeAt(0)) >>> 0, 7).toString(16).padStart(16, "0").repeat(4).slice(0, 64);
        if (url.endsWith("-d")) failed.push({ url, error: "Máy chủ ảnh từ chối (HTTP 403)" });
        else if (references.length < 10 && !references.some((item) => item.sha256 === sha)) {
          references.push({ file: `reference/${sha.slice(0, 16)}.jpg`, sha256: sha, from_url: url, w: 800, h: 800 });
          added += 1;
        }
      }
      previewMatchReset(project);
      return { ...(previewSaved(dir, { ...project, reference_images: references }) as Record<string, unknown>), added, failed } as T;
    }
    case "product_reference_remove": {
      const dir = String(args.dir);
      const project = previewProject(dir);
      const references = (project.reference_images as Record<string, unknown>[] | undefined ?? []).filter((item) => item.file !== args.file);
      previewMatchReset(project);
      return previewSaved(dir, { ...project, reference_images: references }) as T;
    }
    case "product_match_override": {
      const dir = String(args.dir);
      const project = previewProject(dir);
      const items = (project.footage_items as Record<string, unknown>[] | undefined ?? []).map((item) => item.id !== args.footageId ? item
        : { ...item, use: args.confirmed ? true : item.use, match: { ...(item.match as Record<string, unknown>), override: args.confirmed === true } });
      return previewSaved(dir, { ...project, footage_items: items }) as T;
    }
    case "product_match_check": {
      const dir = String(args.dir);
      const project = previewProject(dir);
      if (!Array.isArray(project.reference_images) || !project.reference_images.length) throw new Error("Dự án chưa có ảnh mẫu SKU: hãy bấm “Thêm ảnh mẫu…” trước khi kiểm định.");
      if (previewMatches.get(dir)?.state === "RUNNING") throw new Error("Đang kiểm định khớp mẫu; hãy chờ xong hoặc bấm Dừng.");
      const only = Array.isArray(args.only) ? args.only as string[] : null;
      const total = (project.footage_items as Record<string, unknown>[] | undefined ?? []).filter((item) => !only || only.includes(String(item.id))).length;
      previewMatches.set(dir, { state: "RUNNING", started: Date.now(), total, only, requestId: typeof args.requestId === "string" ? args.requestId : null });
      return null as T;
    }
    case "product_match_status": return previewMatchStatus(String(args.dir)) as T;
    case "product_match_cancel": {
      const run = previewMatches.get(String(args.dir));
      if (run?.state === "RUNNING") previewMatches.set(String(args.dir), { ...run, state: "CANCELLED" });
      return null as T;
    }
    case "product_render": {
      const request = args.request as { variants: string[]; reuseAudioFrom?: string; name: string; projectDir?: string };
      const run = `run-${productRuns.size.toString(16).padStart(12, "0")}`;
      const dir = request.projectDir ? `${request.projectDir}\\${run}` : `D:\\Videos\\DubFlow Output\\Ban hang - ${request.name || "san pham"}\\${run}`;
      const project = request.projectDir ? previewProjects.get(request.projectDir) : undefined;
      if (project) project.renders = [...(project.renders as unknown[]), { run, state: "RUNNING", variants: request.variants.length }];
      const before = request.reuseAudioFrom ? previewSpec(request.reuseAudioFrom) : null;
      const reused = !!before && before.spec.variants.includes(request.variants[0]);
      // the spec keys product.rs writes (#1113 options only when sent)
      const asked = args.request as Record<string, any>;
      const spec: Record<string, unknown> = { visuals: asked.visuals, music: asked.music, music_volume: asked.musicVolume, template: asked.template,
        background: asked.background, focus: asked.focus, speed: asked.speed, features: asked.features, voice_id: asked.voiceId };
      if (asked.mastering) spec.mastering = { schema_version: 1, level: asked.mastering };
      if (asked.mastering && asked.visionAi) spec.editorial = { ai: { provider: asked.visionAi.provider } };
      if (asked.audio) spec.audio = { ducking: asked.audio.ducking, clip_volumes: asked.audio.clipVolumes };
      if (asked.look) spec.look = { panel_color: asked.look.panelColor, accent_color: asked.look.accentColor };
      if (asked.cta) spec.cta = { text: asked.cta.text, position: asked.cta.position };
      if (asked.cleanFootage) spec.clean_footage = { mode: asked.cleanFootage.mode, cover_style: asked.cleanFootage.coverStyle ?? null, photos: asked.cleanFootage.photos };
      productRuns.set(dir, { started: Date.now(), cancelled: 0, count: request.variants.length, reused, name: request.name,
        durationMs: reused ? 31_400 : 31_400 + 2_600 * Math.sign(request.variants[0].length - 60), variants: request.variants, spec });
      return dir as T;
    }
    case "product_status": return previewProductStatus(String(args.outputDir)) as T;
    case "product_cancel": { const run = productRuns.get(String(args.outputDir)); if (run) run.cancelled = Date.now(); return null as T; }
    case "product_spec": {
      const path = String(args.outputPath);
      const run = path.replace(/[\\/]video-\d+\.mp4$/i, "");
      const variant = Number(/video-(\d+)\.mp4$/i.exec(path)?.[1] ?? 1);
      return { ...previewSpec(run), variant, run, duration_ms: 31_400, narration: true } as T;
    }
    case "product_runs": return previewProductRuns() as T;
    case "product_post_package": return previewPostPackage(String(args.outputDir)) as T;
    case "product_post_package_make": {
      const outputDir = String(args.outputDir);
      const view = previewPostPackage(outputDir);
      if (!view.inProject) throw new Error("Video này không thuộc dự án sản phẩm nào; hãy bấm “Tạo dự án từ lần tạo này” trước");
      const draft = args.draft as Record<string, { titles: string[]; description: string; hashtags: string[] }> | null;
      if (draft && /link xanh|bình luận ghim/i.test(draft.youtube?.description ?? "")) {
        throw new Error("YouTube Shorts không dùng lời kêu gọi kiểu “bấm link xanh dưới bình luận”: “bình luận ghim”");
      }
      previewPackages.set(outputDir, previewPackageFrom(outputDir, draft));
      return previewPostPackage(outputDir) as T;
    }
    case "product_rerender": { const run = productRuns.get(String(args.outputDir)); if (run) { run.started = Date.now(); run.cancelled = 0; } return null as T; }
    case "mastering_keyframe": throw new Error("preview has no keyframes");
    case "dubbing_qc":
    case "dubbing_qc_climax": {
      if (args?.keep !== undefined) previewClimax = args.keep ? "keep" : "drop";
      return {
        level: "dynamic", loudness: true, fallback: false, video_filters: ["crop=…", "colorlevels=…"],
        notes: ["Âm lượng: tuyến tính tới −16 LUFS, chừa chỗ cho AAC.", "Màu: kéo giãn mức đen/trắng 0.031–0.962 (giới hạn 0.06 mỗi đầu), không đổi độ bão hòa.",
          "Khung hình: bỏ viền đen bốn phía, phóng 1.042× đều hai chiều (giới hạn 1.06×).",
          "Phụ đề: canh theo lúc giọng Việt thật (TTS) được nghe, tối đa 2 dòng × 42 ký tự, tối thiểu 1 giây, không chồng nhau."],
        measured: { mix: { integrated: -12.4, true_peak: 0.3, lra: 7.6 } },
        output_loudness: { integrated: -16.1, true_peak: -2.6, lra: 7.1 },
        climax: { start_ms: 63500, end_ms: 68500 }, climax_decision: previewClimax,
      } as T;
    }
    case "mastering_review": {
      const view = previewReview(String(args.outputDir), Number(args.video));
      const unit = view.units.find((item) => item.unit_id === args.unit);
      if (args.action === "decide" && unit) {
        const ids = (args.ids as string[] | undefined) ?? [];
        const decision = unit.decision ?? { pin: [], exclude: [] };
        if (args.what === "approve") { unit.decision = { ...decision, approved: unit.chosen.map((shot) => shot.id) }; unit.user_state = "USER_APPROVED"; }
        if (args.what === "unapprove" || args.what === "reset") { unit.decision = args.what === "reset" ? null : { pin: decision.pin, exclude: decision.exclude }; unit.user_state = null; }
        if (args.what === "pin") { unit.decision = { pin: ids, exclude: decision.exclude.filter((id) => !ids.includes(id)) }; unit.user_state = null; }
        if (args.what === "exclude") { unit.decision = { pin: decision.pin, exclude: [...decision.exclude, ...ids] }; unit.user_state = null; }
        if (args.what === "include") for (const other of view.units) if (other.decision) other.decision = { ...other.decision, exclude: other.decision.exclude.filter((id) => !ids.includes(id)) };
        unit.unreviewed = unit.state !== "READY" && !(unit.decision && (unit.decision.approved || unit.decision.pin.length));
        view.revision += 1; view.can_undo = true;
      }
      if (args.action === "ack") for (const warning of view.warnings) if (warning.id === args.warning) warning.acknowledged = true;
      if (args.action === "accept") view.accept_unreviewed = args.value === true;
      view.unreviewed = view.units.filter((item) => item.unreviewed).map((item) => item.unit_id);
      // what the exclusions leave out now (#805): a whole shot covers its pieces
      const exclusions = view.units.flatMap((item) => (item.decision?.exclude ?? []).map((id) => ({
        id, by: item.unit_id, whole: id in view.families, covers: id in view.families ? view.families[id].pieces.map((p) => p.id) : [id], reused: [] as string[] })));
      for (const item of view.units) for (const shot of [...item.chosen, ...item.alternatives]) {
        const by = exclusions.find((e) => e.covers.includes(shot.id));
        shot.excluded = Boolean(by); shot.excluded_by = by?.by ?? null;
      }
      return JSON.parse(JSON.stringify({ ...view, exclusions })) as T;
    }
    default: throw new Error(`preview host does not implement ${command}`);
  }
}

/** A short sine tone WAV so the review "listen" buttons work in the browser preview. */
const PREVIEW_WORDS = ["仙侠剧名场面", "美食探店", "国漫新番", "古装剧高能", "萌宠日常", "搞笑配音", "旅行vlog", "手工制作", "健身打卡", "动画短片"];

const PREVIEW_FOOTAGE = ["Baihetan Dam 4K Drone Footage", "China Megaproject B-roll | No Commentary", "Hydropower station aerial timelapse 4K",
  "Inside a Chinese mega factory (4K)", "Automated port cinematic drone", "Bridge construction stock footage 2160p"];

function previewDiscover(platform: string, action: string, page: number, cursor: string | null = null, id: string | null = null, query = ""): unknown {
  if (action === "trends" || action === "suggest") {
    return { ok: true, next_page: null, items: PREVIEW_WORDS.map((keyword, index) => ({ platform, keyword, rank: index + 1, heat: index < 6 ? 9_800_000 - index * 1_250_000 : null, url: "" })) };
  }
  if (platform === "skypixel" && action === "media") {
    return { ok: true, url: `https://cn-videos.dji.net/video_trans/preview${(id ?? "").slice(0, 6)}/1080.mp4`, quality: "1080p", license: "SkyPixel Use", width: 3840, height: 2160 };
  }
  if (platform === "youtube") {
    // A phrase loaded with suffixes finds nothing, as on the real site (#990).
    if (!cursor && query.split(/\s+/).length > 5) return { ok: true, next_page: null, items: [] };
    const round = cursor ? 2 : 1;
    return { ok: true, next_page: null, next_cursor: round < 3 ? `PreviewToken${round}` : undefined,
      items: Array.from({ length: 6 }, (_, index) => {
        const videoId = `prevYT${round}${index}abcd`.slice(0, 11);
        return { platform, video_id: videoId, title: PREVIEW_FOOTAGE[index], author: ["CGTN", "New China TV", "SANY Group", "DJI Enterprise"][index % 4],
          author_id: "UCpreview", duration_s: 60 + index * 45, plays: 25_000 * (index + 1), likes: null,
          cover_url: `https://picsum.photos/seed/${videoId}/480/270`, page_url: `https://www.youtube.com/watch?v=${videoId}`, badges: index % 3 === 2 ? ["4K", "CC"] : ["4K"] };
      }) };
  }
  if (platform === "skypixel") {
    return { ok: true, next_page: page < 2 ? page + 1 : null,
      items: Array.from({ length: 5 }, (_, index) => {
        const slug = `preview-${page}${index}-4k-dji-air-3`;
        return { platform, video_id: slug, title: `【4K | DJI Air 3】大国重器 航拍 ${page}-${index + 1}`, author: "如澄RuCheng", author_id: "af3efce",
          duration_s: 23 + index * 30, plays: null, likes: 88 - index, cover_url: `https://picsum.photos/seed/${slug}/480/270`,
          page_url: `https://www.skypixel.com/videos/${slug}`, width: index % 2 ? 1920 : 3840, height: index % 2 ? 1080 : 2160 };
      }) };
  }
  if (platform !== "bilibili") return { ok: false, code: "UNSUPPORTED", message: "preview" };
  return {
    ok: true, next_page: page < 3 ? page + 1 : null,
    items: Array.from({ length: 8 }, (_, index) => {
      // BV + 10 characters, like real Bilibili ids.
      const bvid = `BV1Xe4y1${page}${index}7Q`;
      return {
        platform, video_id: bvid, title: PREVIEW_TITLES[(index + page - 1) % PREVIEW_TITLES.length][0], author: PREVIEW_AUTHORS[index % PREVIEW_AUTHORS.length],
        author_id: String(546195 + index), duration_s: 95 + index * 37, plays: 12_000 * (index + 1) * page, likes: null,
        cover_url: `https://picsum.photos/seed/${bvid}/480/300`, page_url: `https://www.bilibili.com/video/${bvid}`,
      };
    }),
  };
}

/** Result titles as the platforms write them, with what the local translator would give for the cleaned text. */
const PREVIEW_TITLES: ReadonlyArray<[string, string, string]> = [
  ["中国少有的R级犯罪片《猎虎贰》 #电影解说 #犯罪", "中国少有的R级犯罪片《猎虎贰》", "Phim tội phạm hiếm có của Trung Quốc: Săn hổ 2"],
  ["1939年，穷女孩混进上流舞会🔥🔥 @电影小助手", "1939年，穷女孩混进上流舞会", "Năm 1939, cô gái nghèo lẻn vào dạ tiệc thượng lưu"],
  ["男人抠出一块骨头，鼻子里竟藏着活物😱 #悬疑", "男人抠出一块骨头，鼻子里竟藏着活物", "Người đàn ông rút ra mẩu xương, trong mũi còn có vật sống"],
  ["难道这就是传说中的完美犯罪吗？", "难道这就是传说中的完美犯罪吗？", "Đây có phải là tội ác hoàn hảo trong truyền thuyết?"],
  ["仙侠剧名场面合集 太燃了 #仙侠 #古装", "仙侠剧名场面合集 太燃了", "Tổng hợp cảnh kinh điển phim tiên hiệp, quá cháy"],
  ["农村生活vlog｜奶奶做的手工面条", "农村生活vlog｜奶奶做的手工面条", "Vlog đời sống nông thôn | Mì tự làm của bà"],
  ["Vlog du lịch Trùng Khánh 4K", "Vlog du lịch Trùng Khánh 4K", "Vlog du lịch Trùng Khánh 4K"],
  ["萌宠日常：猫咪第一次见到雪❄️ #萌宠", "萌宠日常：猫咪第一次见到雪", "Thú cưng mỗi ngày: mèo lần đầu thấy tuyết"],
  ["国漫新番 第3集 高能片段", "国漫新番 第3集 高能片段", "Hoạt hình Trung Quốc mới tập 3, đoạn gay cấn"],
];
const PREVIEW_GLOSS = new Map(PREVIEW_TITLES.map(([, cleaned, vi]) => [cleaned, vi]));
const PREVIEW_AUTHORS = ["影视飓风", "小片片说大片", "李子柒", "萌宠研究所"];

/** Roughly the address the real host would open (see discovery.rs `page_url`). */
function previewDiscoveryPage(platform: string, kind: string, query: string): string {
  const text = query.trim();
  if (!text) throw "Hãy nhập từ khóa hoặc link kênh hợp lệ";
  if (kind === "creator") return text;
  const keyword = encodeURIComponent(text);
  if (platform === "bilibili") return `https://search.bilibili.com/video?keyword=${keyword}`;
  if (platform === "kuaishou") return `https://www.kuaishou.com/search/video?searchKey=${keyword}`;
  if (platform === "xinpianchang") return `https://www.xinpianchang.com/search?kw=${keyword}`;
  return `https://www.douyin.com/search/${keyword}?type=video`;
}

function previewCollected(platform: string): unknown {
  return Array.from({ length: 6 }, (_, index) => {
    const [title] = PREVIEW_TITLES[(index + 3) % PREVIEW_TITLES.length];
    if (platform === "kuaishou") {
      const id = `3x${["k8f2", "9qzm", "tw4e", "c7ua", "h2pn", "r5vd"][index]}${"abcdefghjk".slice(index, index + 4)}`;
      // Kuaishou pages carry a direct media link on its CDN.
      return { page_url: `https://www.kuaishou.com/short-video/${id}`, title, author: PREVIEW_AUTHORS[index % PREVIEW_AUTHORS.length],
        cover_url: `https://picsum.photos/seed/${id}/300/480`, fetch_url: `https://v2.kwaicdn.com/ksc2/preview-${id}.mp4?pkey=preview` };
    }
    if (platform === "xinpianchang") {
      const id = `a1388${String(5930 + index * 37).padStart(4, "0")}`;
      return { page_url: `https://www.xinpianchang.com/${id}`, title: `工业宣传片 · 智能工厂 4K ${index + 1}`, author: "新片场创作人",
        cover_url: `https://picsum.photos/seed/${id}/480/270`, fetch_url: `https://www.xinpianchang.com/${id}` };
    }
    const host = platform === "douyin" ? "www.douyin.com/video" : "www.bilibili.com/video";
    const id = platform === "douyin" ? `7431852694117${String(28_610 + index * 7_919).padStart(6, "0")}` : `BV1Kq4y1${index}m7Z`;
    return { page_url: `https://${host}/${id}`, title, author: PREVIEW_AUTHORS[index % PREVIEW_AUTHORS.length],
      cover_url: `https://picsum.photos/seed/${id}/${platform === "douyin" ? "300/480" : "480/300"}`, fetch_url: `https://${host}/${id}` };
  });
}

/** Stand-in for Windows Credential Manager. */
const previewKeys = new Map<string, string>();
/** Several voice keys per service in the preview (#1042); the first is also the service's key above. */
const previewVoiceKeys = new Map<string, string[]>();
/** Product runs: one video every 3 s (1.5 s when the narration is reused), cancellable. */
/** ADR-0065 SKU projects in the browser preview, by folder. */
const previewProjects = new Map<string, Record<string, unknown>>();
/** The tab the Nguồn sản phẩm page shows in the preview ("" when closed). */
/** #1133: Kho ứng viên in the preview (rows as affiliate_candidates.rs stores them). */
const previewCandidates: Record<string, unknown>[] = [];
let previewHubSite = "";
/** #1109 match checks in the preview, by project folder: each item is "checked" in turn, one per second. */
type PreviewMatch = { state: "RUNNING" | "COMPLETED" | "CANCELLED"; started: number; total: number; only: string[] | null; requestId: string | null };
const previewMatches = new Map<string, PreviewMatch>();
const PREVIEW_VERDICTS = [
  { status: "MATCH", reason_vi: "Đúng kiểu dáng, màu đen và nắp kính như ảnh mẫu.", confidence: 920 },
  { status: "WARNING", reason_vi: "AI chưa chắc chắn (450/1000): góc quay khuất logo.", confidence: 450 },
  { status: "MISMATCH", reason_vi: "Khác màu nắp (đỏ thay vì đen) và nút xoay ở mặt trước.", confidence: 880 },
];

function previewProject(dir: string): Record<string, unknown> {
  const stored = previewProjects.get(dir);
  if (!stored) throw new Error("Thư mục này chưa có dự án sản phẩm (product.json)");
  return structuredClone(stored);
}

/** A host change to a project: a new revision by the app, answered `{dir, project}` like product_match.rs. */
function previewSaved(dir: string, project: Record<string, unknown>): { dir: string; project: Record<string, unknown> } {
  const stored = { ...project, revision: Number(project.revision) + 1, updated_at: Date.now(), updated_by: "app" };
  previewProjects.set(dir, stored);
  return { dir, project: structuredClone(stored) };
}

function previewMatchReset(project: Record<string, unknown>): void {
  for (const item of project.footage_items as Record<string, unknown>[] | undefined ?? []) {
    const before = (item.match ?? {}) as Record<string, unknown>;
    item.match = { status: "UNCHECKED", reason_vi: "Ảnh mẫu SKU đã đổi; hãy kiểm định lại.", confidence: 0, override: before.override === true, cache_key: "", checked_at: null };
  }
}

function previewMatchStatus(dir: string): Record<string, unknown> {
  const run = previewMatches.get(dir);
  if (!run) return { state: "NONE" };
  const done = Math.min(run.total, Math.floor((Date.now() - run.started) / 1000));
  if (run.state === "RUNNING" && done >= run.total) {
    const project = previewProject(dir);
    let index = 0;
    for (const item of project.footage_items as Record<string, unknown>[] | undefined ?? []) {
      if (run.only && !run.only.includes(String(item.id))) continue;
      const verdict = PREVIEW_VERDICTS[index++ % PREVIEW_VERDICTS.length];
      const override = (item.match as Record<string, unknown> | undefined)?.override === true;
      item.match = { ...verdict, override, cache_key: "0".repeat(64), checked_at: Date.now() };
      if (verdict.status === "MISMATCH" && !override) item.use = false;
    }
    previewSaved(dir, project);
    previewMatches.set(dir, { ...run, state: "COMPLETED" });
    return { state: "COMPLETED", done: run.total, total: run.total, message: `Đã kiểm định ${run.total} mục.`, request_id: run.requestId };
  }
  if (run.state === "CANCELLED") return { state: "CANCELLED", done, total: run.total, message: "Đã dừng kiểm định khớp mẫu.", request_id: run.requestId };
  if (run.state === "COMPLETED") return { state: "COMPLETED", done: run.total, total: run.total, message: `Đã kiểm định ${run.total} mục.`, request_id: run.requestId };
  return { state: "RUNNING", done, total: run.total, message: "Đang kiểm định khớp mẫu", request_id: run.requestId };
}
/** Gói đăng bài (#1114): the packages "written" for preview runs, by run folder. */
const previewPackages = new Map<string, Record<string, unknown>>();

function previewPostPackage(outputDir: string): Record<string, unknown> {
  const projectDir = outputDir.replace(/[\\/]run-[0-9a-f]+$/i, "");
  const project = previewProjects.get(projectDir);
  if (!project) return { inProject: false, package: null, folder: "", product: null };
  const run = /run-[0-9a-f]+$/i.exec(outputDir)?.[0] ?? "";
  // a run made in this preview gets its package as the engine's last step; seeded (older) runs have none
  if (!previewPackages.has(outputDir) && productRuns.has(outputDir)) previewPackages.set(outputDir, previewPackageFrom(outputDir, null));
  return {
    inProject: true, package: previewPackages.get(outputDir) ?? null, folder: `${projectDir}\\post_package\\${run}`,
    product: { name: project.name, price: project.price, features: project.features, audience: project.target_audience },
  };
}

/** A rough stand-in for `post.py`: the real rules are the engine's. */
function previewPackageFrom(outputDir: string, draft: Record<string, { titles: string[]; description: string; hashtags: string[] }> | null): Record<string, unknown> {
  const project = previewProjects.get(outputDir.replace(/[\\/]run-[0-9a-f]+$/i, "")) ?? {};
  const name = String(project.name ?? ""), price = String(project.price ?? ""), link = String(project.affiliate_link ?? "");
  const features = (project.features as string[] | undefined) ?? [];
  const priced = price ? `${name} – giá ${price}` : name;
  const bullets = features.slice(0, 5).map((feature) => `✔ ${feature}`);
  const offline = (cta: string, tags: string[], extra: string[] = []) => ({
    titles: [features[0] ? `${name}: ${features[0]}` : name, `${name}${price ? ` giá ${price}` : ""} có đáng mua không?`],
    description: [priced, ...bullets, cta, ...extra].join("\n"), hashtags: ["#noichienkhongdau", "#noichien", ...tags],
  });
  const platforms = draft ?? {
    tiktok: offline("Link mua ở bình luận ghim.", ["#review", "#reviewsanpham", "#muasamonline", "#xuhuong"]),
    facebook: offline("Link mua ở bình luận ghim.", ["#review", "#reviewsanpham"], ["Bạn thấy sản phẩm này thế nào? Bình luận cho mình biết nhé."]),
    youtube: offline("Theo dõi kênh để xem thêm sản phẩm hay mỗi ngày.", ["#shorts", "#review"]),
  };
  const labels = { tiktok: ["TikTok", "tiktok.txt"], facebook: ["Facebook Reels", "facebook_reels.txt"], youtube: ["YouTube Shorts", "youtube_shorts.txt"] } as const;
  return {
    schema_version: 1, run: /run-[0-9a-f]+$/i.exec(outputDir)?.[0] ?? "", created_at: Date.now(), source: draft ? "ai" : "offline",
    name, price, affiliate_link: link,
    platforms: Object.fromEntries(Object.entries(labels).map(([key, [label, file]]) => [key, { label, file, ...platforms[key as keyof typeof labels] }])),
    pinned_comment: [name, price ? `Giá: ${price}` : "", link ? `Link mua: ${link}` : ""].filter(Boolean).join("\n"),
    warnings: link ? [] : ["Dự án chưa có link affiliate: bình luận ghim chưa có link mua. Hãy dán link rồi tạo lại gói."],
  };
}

type PreviewProductRun = {
  started: number; cancelled: number; count: number; reused: boolean; name: string; durationMs: number; variants: string[];
  /** What the request asked for, as the host writes it in spec.json (Mẫu reads it back). */
  spec?: Record<string, unknown>;
};
const PREVIEW_PRODUCT_RUN = "D:\\Videos\\DubFlow Output\\Ban hang - Nồi chiên không dầu 5L\\run-0a1b2c3d4e5f";
const productRuns = new Map<string, PreviewProductRun>([[PREVIEW_PRODUCT_RUN, {
  started: 0, cancelled: 0, count: 2, reused: false, name: "Nồi chiên không dầu 5L", durationMs: 31_400,
  variants: ["Nồi chiên không dầu 5 lít, chiên giòn mà không cần dầu. Hẹn giờ tới 60 phút, dễ rửa. Giá chỉ 299 nghìn, đặt ngay hôm nay!",
    "Bạn muốn món chiên giòn mà ít dầu mỡ? Nồi chiên 5 lít này là lựa chọn cho cả nhà."],
}]]);
type PreviewShot = { id: string; source_id: string; start_ms: number; end_ms: number; keyframe: string | null; summary: string; usable: boolean; problems: string[]; score?: number; reasons?: string[]; parent?: string; excluded?: boolean; excluded_by?: string | null };
type PreviewUnit = { unit_id: string; text: string; function: string; start_ms: number; end_ms: number; coverage: Record<string, unknown>; notes: string[];
  evidence: string; state: string; user_state: string | null; decision: { pin: string[]; exclude: string[]; approved?: string[] } | null;
  chosen: PreviewShot[]; pieces: unknown[]; alternatives: PreviewShot[]; unreviewed: boolean };
const reviews = new Map<string, { kind: string; plan_id: string; mode: string; revision: number; can_undo: boolean; units: PreviewUnit[];
  warnings: { id: string; text: string; acknowledged: boolean }[]; unreviewed: string[]; accept_unreviewed: boolean; summary: Record<string, number>;
  families: Record<string, { id: string; source_id: string; start_ms: number; end_ms: number; pieces: { id: string; start_ms: number; end_ms: number; used_by: string[] }[] }> }>();
/** A mastered product video's review in the browser preview: one sentence of each verdict. */
function previewReview(dir: string, video: number) {
  const key = `${dir}#${video}`;
  if (!reviews.has(key)) {
    const shot = (id: string, start: number, summary: string, score?: number): PreviewShot => ({ id, source_id: id.split("c")[0], start_ms: start, end_ms: start + 2400,
      keyframe: null, summary, usable: true, problems: [], ...(score ? { score, reasons: ["khớp: nồi chiên, lòng nồi"] } : {}) });
    const unit = (n: number, text: string, state: string, evidence: string, milli: number, chosen: PreviewShot[], alternatives: PreviewShot[], fn = "feature"): PreviewUnit => ({
      unit_id: `s${n}`, text, function: fn, start_ms: (n - 1) * 5200, end_ms: n * 5200, coverage: { milli, status: milli >= 900 ? "full" : milli ? "partial" : "none" },
      notes: [], evidence, state, user_state: null, decision: null, chosen,
      pieces: [{ segment_id: `p${n}`, source_id: chosen[0]?.source_id ?? "v1", role: n === 1 ? "hook" : "primary", source_start: chosen[0]?.start_ms ?? 0,
        source_end: (chosen[0]?.start_ms ?? 0) + 2400, timeline_start: (n - 1) * 5200, timeline_end: n * 5200, confidence: 700, needs_review: state !== "READY", reasons: [] }],
      alternatives, unreviewed: state !== "READY" });
    const units = [
      unit(1, "Nồi chiên không dầu 5 lít, nấu cho cả nhà chỉ trong vài phút.", "READY", "NOT_NEEDED", 0, [shot("v2c1", 0, "Toàn cảnh nồi chiên trên bàn bếp")], [shot("v2c3", 6000, "Mở nắp nồi chiên", 410)], "hook"),
      unit(2, "Lòng nồi chống dính, rửa nhanh dưới vòi nước.", "NEEDS_REVIEW", "MATCH_AVAILABLE", 560, [{ ...shot("v2c4f1", 9100, "Rửa lòng nồi dưới vòi nước"), parent: "v2c4" }], [shot("v1c2", 2400, "Cận lòng nồi chống dính", 520), { ...shot("v2c4f2", 11500, "Lòng nồi sạch bóng", 330), parent: "v2c4" }]),
      unit(3, "Hẹn giờ đến 60 phút, tự ngắt khi xong.", "MATCH_NOT_FOUND", "MATCH_NOT_FOUND", 0, [shot("v2c2", 3000, "Bàn tay vặn núm nồi chiên")], [shot("v2c5", 12000, "Màn hình hiển thị số phút", 280)]),
      unit(4, "Mua ngay hôm nay để nhận quà tặng.", "READY", "NOT_NEEDED", 0, [shot("v2c7", 18000, "Món gà chiên vàng trên đĩa")], [], "cta"),
    ];
    reviews.set(key, { kind: "editorial_review_view", plan_id: `product-${video}`, mode: "content", revision: 0, can_undo: false, units,
      families: { v2c4: { id: "v2c4", source_id: "v2", start_ms: 9100, end_ms: 13900, pieces: [
        { id: "v2c4f1", start_ms: 9100, end_ms: 11500, used_by: ["s2"] }, { id: "v2c4f2", start_ms: 11500, end_ms: 13900, used_by: [] }] } },
      warnings: [{ id: "0123456789abcdef", text: "Câu 3 nêu 60 phút nhưng thông tin sản phẩm không có: hãy kiểm tra trước khi đăng.", acknowledged: false }],
      unreviewed: units.filter((item) => item.unreviewed).map((item) => item.unit_id), accept_unreviewed: false, summary: { READY: 2, NEEDS_REVIEW: 1, MATCH_NOT_FOUND: 1 } });
  }
  return reviews.get(key)!;
}

function previewProductStatus(dir: string) {
  const run = productRuns.get(dir);
  if (!run) return null;
  const step = run.reused ? 1500 : 3000;
  const now = run.cancelled || Date.now();
  const done = Math.min(run.count, Math.floor((now - run.started) / step));
  const videos = Array.from({ length: done }, (_, index) => ({ index: index + 1, ok: true, path: `${dir}\\video-${index + 1}.mp4`, duration_ms: run.durationMs, reused_voice: run.reused,
    mastering: { level: "balanced", unreviewed: previewReview(dir, index + 1).unreviewed.length, warnings: [] } }));
  if (run.cancelled && done < run.count) return { schema_version: 1, state: "CANCELLED", done, total: run.count, message: done ? `Đã hủy. Giữ lại ${done} video đã xong.` : "Đã hủy.", videos };
  return done < run.count
    ? { schema_version: 1, state: "RUNNING", done, total: run.count, message: run.reused ? `Dùng lại giọng đọc cũ, đang render video ${done + 1}/${run.count}…` : `Đang render video ${done + 1}/${run.count}…`, videos }
    : { schema_version: 1, state: "COMPLETED", done, total: run.count, message: `Đã tạo ${done}/${run.count} video`, videos };
}
function previewSpec(dir: string) {
  const run = productRuns.get(dir) ?? productRuns.get(PREVIEW_PRODUCT_RUN)!;
  return { spec: { schema_version: 1, name: run.name, price: "299.000đ", voice_id: voices[0].voice_id, variants: run.variants,
    visuals: ["D:\\Anh\\noi-chien.jpg", "D:\\Clip\\noi-chien-demo.mp4"], music: null, music_volume: 0.15,
    background: `C:\\Users\\preview\\AppData\\Local\\DubFlow\\backgrounds\\${"b".repeat(64)}.png`, template: "ban-tin", speed: 1,
    features: ["Dung tích 5 lít", "Hẹn giờ 60 phút", "Lòng nồi chống dính"], focus: { x: 0.3, y: 0.5 }, ...(run.spec ?? {}) } };
}
function previewProductRuns() {
  return [...productRuns.entries()].reverse().map(([dir, run]) => ({
    dir, name: run.name, template: "ban-tin", created: Math.floor((run.started || Date.now() - 86_400_000) / 1000), status: previewProductStatus(dir),
    project: [...previewProjects.keys()].find((folder) => dir.startsWith(`${folder}\\`)) ?? null,
  }));
}
/** Earlier compilations in the output folders, and the ones started in the preview. */
function previewCompilationRuns() {
  const spec = (title: string) => ({ schema_version: 1, title, layout: "bang-thong-tin", voice_id: voices[0].voice_id, speed: 1.1, music: null, music_volume: 0.15,
    intro: "Chào mừng các bạn quay lại kênh.", outro: "Cảm ơn đã xem, hẹn gặp lại.",
    items: PREVIEW_EDIT_LIBRARY.map((item, index) => ({ video: item.outputPath, title: item.title, lead: index ? "" : "Mở màn bằng một đoạn rất cuốn.", score: 8 - index,
      pros: ["Hình đẹp"], cons: [], start_ms: null, end_ms: null })) });
  const started = [...compilations.entries()].reverse().map(([dir, run]) => {
    const done = Math.min(run.total, Math.floor((Date.now() - run.started) / 1000));
    const state = run.cancelled ? "CANCELLED" : done === run.total ? "COMPLETED" : "RUNNING";
    return { dir, created: Math.floor(run.started / 1000), spec: spec("Tổng hợp mới"),
      status: { schema_version: 1, state, done, total: run.total, message: state === "RUNNING" ? "Đang tạo video tổng hợp…" : state === "CANCELLED" ? "Đã hủy tổng hợp." : "Đã tạo video tổng hợp.",
        path: state === "COMPLETED" ? `${dir}/compilation.mp4` : null },
      video: state === "COMPLETED" ? `${dir}/compilation.mp4` : null };
  });
  const old = "D:\\Videos\\DubFlow Output\\Tong hop - Top 3 phim ngan\\run-00000000a1b2";
  const failed = "D:\\Videos\\DubFlow Output\\Tong hop - Phim co trang\\run-00000000c3d4";
  return [...started.filter(run => !deletedRuns.has(run.dir)), ...[
    { dir: old, created: 1_793_500_000, spec: spec("Top 3 phim ngắn đáng xem tuần này"), video: `${old}\\compilation.mp4`,
      status: { schema_version: 1, state: "COMPLETED", done: 7, total: 7, message: "Đã tạo video tổng hợp.", path: `${old}\\compilation.mp4`, duration_ms: 202_500 } },
    { dir: failed, created: 1_793_400_000, spec: spec("Phim cổ trang hay nhất"), video: null,
      status: { schema_version: 1, state: "FAILED", done: 2, total: 6, message: "Phần 2: Trailer phim cổ trang tập 2: Mốc cắt nằm ngoài thời lượng video", path: null } },
  ].filter(run => !deletedRuns.has(run.dir))];
}

/** The preview's background library: one panel-sized image and one that needs cropping. */
const previewBackgrounds = [
  { id: "a".repeat(64), extension: "jpg", name: "nen-go.jpg", width: 1080, height: 720, path: `C:\\Users\\preview\\AppData\\Local\\DubFlow\\backgrounds\\${"a".repeat(64)}.jpg`, hue: 30 },
  { id: "b".repeat(64), extension: "png", name: "hoa-van-rong.png", width: 1600, height: 900, path: `C:\\Users\\preview\\AppData\\Local\\DubFlow\\backgrounds\\${"b".repeat(64)}.png`, hue: 200 },
];

/** A stand-in background: a gradient with a grid, so dragging the focus shows. */
async function previewBackgroundImage(width: number, height: number, hue: number): Promise<ArrayBuffer> {
  const scale = Math.min(1, 720 / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext("2d")!;
  const fill = context.createLinearGradient(0, 0, canvas.width, canvas.height);
  fill.addColorStop(0, `hsl(${hue} 55% 38%)`);
  fill.addColorStop(1, `hsl(${hue + 60} 45% 18%)`);
  context.fillStyle = fill;
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.strokeStyle = "rgba(255,255,255,.18)";
  context.lineWidth = 2;
  for (let x = 0; x < canvas.width; x += 60) { context.beginPath(); context.moveTo(x, 0); context.lineTo(x, canvas.height); context.stroke(); }
  for (let y = 0; y < canvas.height; y += 60) { context.beginPath(); context.moveTo(0, y); context.lineTo(canvas.width, y); context.stroke(); }
  context.fillStyle = "rgba(255,255,255,.5)";
  context.font = "bold 28px sans-serif";
  context.fillText(`${width}×${height}`, 16, 40);
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  return blob!.arrayBuffer();
}

/** A 16:9 stand-in frame with a burned-in Chinese caption near the bottom. */
async function previewFrame(position: number, vertical = false): Promise<ArrayBuffer> {
  const canvas = document.createElement("canvas");
  canvas.width = 960;
  canvas.height = 540;
  const context = canvas.getContext("2d")!;
  const sky = context.createLinearGradient(0, 0, 0, 540);
  sky.addColorStop(0, `hsl(${210 + position * 90} 35% 30%)`);
  sky.addColorStop(1, "hsl(220 30% 10%)");
  context.fillStyle = sky;
  context.fillRect(0, 0, 960, 540);
  context.fillStyle = "rgba(0,0,0,.55)";
  context.beginPath();
  context.ellipse(300 + position * 300, 330, 160, 190, 0, 0, Math.PI * 2);
  context.fill();
  context.font = "bold 40px 'Microsoft YaHei', sans-serif";
  context.textAlign = "center";
  context.lineWidth = 6;
  context.strokeStyle = "#000";
  context.fillStyle = "#fff";
  const caption = position < 0.5 ? "今天我教大家做一道简单的面条" : "我们明天再来吧";
  context.strokeText(caption, 480, 470);
  context.fillText(caption, 480, 470);
  if (vertical) {
    const portrait = document.createElement("canvas");
    portrait.width = 360; portrait.height = 640;
    portrait.getContext("2d")!.drawImage(canvas, 328, 0, 304, 540, 0, 0, 360, 640);
    const blob = await new Promise<Blob | null>(resolve => portrait.toBlob(resolve, "image/jpeg", 0.85));
    return blob!.arrayBuffer();
  }
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  return blob!.arrayBuffer();
}

function previewTone(durationMs: number, source: boolean): ArrayBuffer {
  const rate = 24000, samples = Math.min(rate * 2, Math.max(1, Math.round(rate * durationMs / 1000)));
  const buffer = new ArrayBuffer(44 + samples * 2), view = new DataView(buffer);
  const text = (offset: number, value: string) => [...value].forEach((char, index) => view.setUint8(offset + index, char.charCodeAt(0)));
  text(0, "RIFF"); view.setUint32(4, 36 + samples * 2, true); text(8, "WAVEfmt "); view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, samples * 2, true);
  for (let i = 0; i < samples; i++) view.setInt16(44 + i * 2, Math.sin(i * 2 * Math.PI * (source ? 330 : 440) / rate) * 8000, true);
  return buffer;
}
