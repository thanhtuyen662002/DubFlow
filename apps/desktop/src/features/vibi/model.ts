/**
 * Vibi.pro voices (ElevenLabs, MiniMax) with the user's own key (#632), and
 * ElevenLabs voices straight from ElevenLabs with the user's own ElevenLabs
 * key: the chosen voice and every parameter, kept in WebView storage (not a
 * secret; the keys live in Windows Credential Manager on the host).
 */
import { latinLanguage } from "../docu/language.ts";

export type VibiProvider = "elevenlabs" | "minimax";
/** Where the speech comes from: Vibi.pro, or ElevenLabs itself (its own key, "khóa riêng"). */
export type VibiService = "vibi" | "elevenlabs";
export type VibiSource = "shared" | "default" | "system" | "cloned" | "mine";

/** One voice and all of its parameters, as the engine's VoiceSettings reads them. */
export type VibiSettings = {
  /** Absent means Vibi.pro (every choice saved before ElevenLabs could be used directly). */
  service?: VibiService;
  provider: VibiProvider;
  voice_id: string;
  /** A shared-library voice's owner: ElevenLabs itself adds the voice to the account when asked, also for a voice chosen
   * through Vibi.pro that a job reads with an ElevenLabs key (Issue #1146). */
  owner_id?: string;
  voice_name: string;
  model_id: string;
  language_code?: string;
  stability: number;
  similarity_boost: number;
  style: number;
  use_speaker_boost: boolean;
  speed: number;
  pitch: number;
  vol: number;
  preview_url?: string;
};

export type VibiVoice = {
  provider: VibiProvider;
  voice_id: string;
  name: string;
  gender: string;
  age: string;
  accent: string;
  language: string;
  languages: string[];
  description: string;
  preview_url: string;
  image_url: string;
  tags: string[];
  popularity: number | null;
  owner_id?: string;
};

export type VibiModel = { model_id: string; name: string; description: string; can_use_style?: boolean; can_use_speaker_boost?: boolean };

/** Where DubFlow uses the chosen voice: dubbing, documentary narration, and (Issue #1147) Bán hàng, Tổng hợp and Gói
 * đăng bài, which read with VieNeu when theirs is off. */
export type VibiUse = { dubbing: boolean; documentary: boolean; product: boolean; compilation: boolean; package: boolean };
export type VibiUseName = keyof VibiUse;
export const VIBI_USES: readonly VibiUseName[] = ["dubbing", "documentary", "product", "compilation", "package"];
/** The tools that read Vietnamese with VieNeu on this computer unless their cloud voice switch is on (Issue #1147). */
export type ToolUse = "product" | "compilation" | "package";
const NO_USE: VibiUse = { dubbing: false, documentary: false, product: false, compilation: false, package: false };
/**
 * How a job picks among the saved keys (Issue #1146, ADR-0066): "auto" reads with the first key whose credits cover the
 * whole job, the same ElevenLabs voice through the other service when its own keys are short; "same_service" never
 * changes service; "in_order" uses the saved order as before (the next key only when one runs dry).
 */
export type KeyChoice = "auto" | "same_service" | "in_order";
export const KEY_CHOICES: readonly { value: KeyChoice; label: string; hint: string }[] = [
  { value: "auto", label: "Tự chọn khóa đủ credit cho cả video",
    hint: "Trước khi đọc, DubFlow đếm số ký tự cần đọc và hỏi số credit còn lại của từng khóa, rồi dùng khóa đầu tiên đủ cho cả video. Giọng ElevenLabs được đọc qua dịch vụ kia (Vibi.pro hoặc ElevenLabs) khi khóa của dịch vụ mình không đủ." },
  { value: "same_service", label: "Tự chọn khóa đủ credit, không đổi dịch vụ",
    hint: "Như trên nhưng chỉ dùng khóa của dịch vụ đã chọn cho giọng." },
  { value: "in_order", label: "Dùng khóa theo thứ tự đã lưu",
    hint: "Như trước: bắt đầu với khóa đầu tiên, khóa hết credit thì chuyển sang khóa sau, không hỏi số credit trước." },
];
export type VibiChoice = { settings: VibiSettings | null; use: VibiUse; key_choice: KeyChoice };

export function isKeyChoice(value: unknown): value is KeyChoice {
  return KEY_CHOICES.some((choice) => choice.value === value);
}

export type SourceInfo = { provider: VibiProvider; label: string; hint: string };

export const SOURCES: Partial<Record<VibiSource, SourceInfo>> = {
  shared: { provider: "elevenlabs", label: "ElevenLabs · Thư viện", hint: "Hàng nghìn giọng cộng đồng, lọc theo giới tính, tuổi, giọng vùng, mục đích" },
  default: { provider: "elevenlabs", label: "ElevenLabs · Mặc định", hint: "Các giọng gốc của ElevenLabs" },
  system: { provider: "minimax", label: "MiniMax · Hệ thống", hint: "Giọng MiniMax theo ngôn ngữ, giới tính, mục đích" },
  cloned: { provider: "minimax", label: "MiniMax · Nhân bản", hint: "Giọng bạn đã nhân bản trên Vibi.pro" },
};

export const SERVICES: Record<VibiService, { label: string; hint: string }> = {
  vibi: { label: "Vibi.pro", hint: "ElevenLabs và MiniMax qua tài khoản Vibi.pro" },
  elevenlabs: { label: "ElevenLabs (khóa riêng)", hint: "Thẳng từ ElevenLabs bằng khóa API ElevenLabs của bạn" },
};

/** Each service's voice sources, in tab order. */
export const SERVICE_SOURCES: Record<VibiService, Partial<Record<VibiSource, SourceInfo>>> = {
  vibi: SOURCES,
  elevenlabs: {
    shared: { provider: "elevenlabs", label: "Thư viện", hint: "Hàng nghìn giọng cộng đồng; dùng qua API cần gói ElevenLabs trả phí" },
    default: { provider: "elevenlabs", label: "Mặc định", hint: "Các giọng gốc của ElevenLabs, gói nào cũng dùng được" },
    mine: { provider: "elevenlabs", label: "Giọng của tôi", hint: "Giọng bạn đã nhân bản hoặc đã thêm từ Thư viện trên ElevenLabs" },
  },
};

export function sourceInfo(service: VibiService, source: VibiSource): SourceInfo {
  return SERVICE_SOURCES[service][source] ?? Object.values(SERVICE_SOURCES[service])[0]!;
}

export const serviceOf = (settings: Pick<VibiSettings, "service"> | null | undefined): VibiService =>
  settings?.service === "elevenlabs" ? "elevenlabs" : "vibi";

/** Shown before the key lists the account's own models (and if listing fails). */
export const FALLBACK_MODELS: Record<VibiProvider, VibiModel[]> = {
  elevenlabs: [
    { model_id: "eleven_multilingual_v2", name: "Eleven Multilingual v2", description: "Giọng tự nhiên nhất, nhiều ngôn ngữ", can_use_style: true, can_use_speaker_boost: true },
    { model_id: "eleven_turbo_v2_5", name: "Eleven Turbo v2.5", description: "Nhanh, rẻ hơn khoảng 50 % credit", can_use_style: true, can_use_speaker_boost: true },
    { model_id: "eleven_flash_v2_5", name: "Eleven Flash v2.5", description: "Nhanh nhất, rẻ nhất", can_use_style: false, can_use_speaker_boost: true },
    { model_id: "eleven_v3", name: "Eleven v3", description: "Biểu cảm mạnh nhất", can_use_style: false, can_use_speaker_boost: false },
  ],
  minimax: [
    { model_id: "speech-2.8-hd", name: "Speech 2.8 HD", description: "Chất lượng cao nhất" },
    { model_id: "speech-2.8-turbo", name: "Speech 2.8 Turbo", description: "Nhanh, tiết kiệm" },
  ],
};

/** Oscar's settings for English Mega Projects documentaries. */
export const MEGA_PROJECTS = { model_id: "eleven_turbo_v2_5", stability: 0.45, similarity_boost: 0.78, style: 0.15, use_speaker_boost: true, speed: 1 } as const;

/** The Mega Projects ranges, shown beside each slider. */
export const MEGA_RANGES = { stability: [0.4, 0.5], similarity_boost: [0.75, 0.8], style: [0.1, 0.2] } as const;

export const LIMITS = {
  elevenlabs: { speed: [0.7, 1.2] },
  minimax: { speed: [0.5, 2], pitch: [-12, 12], vol: [0.01, 10] },
} as const;

/** The line read by "Nghe thử với cài đặt này": punctuation that ElevenLabs pauses on before a big number. */
export const SAMPLE_LINE = "This bridge didn't just cost millions... it swallowed a staggering — twenty billion dollars.";
export const SAMPLE_LINE_VI = "Cây cầu này không chỉ tốn hàng triệu đô... nó nuốt trọn một con số khủng khiếp — hai mươi tỷ đô la.";

const STORAGE = "dubflow.vibiVoice.v1";

const clamp = (value: unknown, low: number, high: number, fallback: number): number => {
  const number = typeof value === "number" && Number.isFinite(value) ? value : fallback;
  return Math.round(Math.min(high, Math.max(low, number)) * 1000) / 1000;
};

export function defaultSettings(provider: VibiProvider, voice?: Pick<VibiVoice, "voice_id" | "name" | "preview_url"> & { owner_id?: string },
                                service: VibiService = "vibi"): VibiSettings {
  const direct = service === "elevenlabs" && provider === "elevenlabs";
  return {
    ...(direct ? { service: "elevenlabs" as const } : {}), ...(provider === "elevenlabs" && voice?.owner_id ? { owner_id: voice.owner_id } : {}),
    provider, voice_id: voice?.voice_id ?? "", voice_name: voice?.name ?? "", preview_url: voice?.preview_url || undefined,
    model_id: provider === "elevenlabs" ? MEGA_PROJECTS.model_id : FALLBACK_MODELS.minimax[0].model_id,
    ...(provider === "elevenlabs" ? { stability: MEGA_PROJECTS.stability, similarity_boost: MEGA_PROJECTS.similarity_boost, style: MEGA_PROJECTS.style }
      : { stability: 0.5, similarity_boost: 0.75, style: 0 }),
    use_speaker_boost: true, speed: 1, pitch: 0, vol: 1,
  };
}

/** Any stored or typed value as valid settings, every number inside its provider's range; null when unusable. */
export function normalizeSettings(value: unknown): VibiSettings | null {
  if (!value || typeof value !== "object") return null;
  const item = value as Record<string, unknown>;
  const provider = item.provider === "minimax" ? "minimax" : item.provider === "elevenlabs" ? "elevenlabs" : null;
  if (!provider || typeof item.voice_id !== "string" || !/^[A-Za-z0-9_.:()\- ]{1,128}$/.test(item.voice_id.trim())) return null;
  const model = typeof item.model_id === "string" && /^[A-Za-z0-9_.:()\- ]{1,80}$/.test(item.model_id) ? item.model_id : defaultSettings(provider).model_id;
  const speed = provider === "elevenlabs" ? LIMITS.elevenlabs.speed : LIMITS.minimax.speed;
  const direct = item.service === "elevenlabs" && provider === "elevenlabs";
  if (item.service !== undefined && item.service !== null && item.service !== "vibi" && !direct) return null;
  const owner = provider === "elevenlabs" && typeof item.owner_id === "string" && /^[A-Za-z0-9]{1,128}$/.test(item.owner_id) ? item.owner_id : null;
  return {
    ...(direct ? { service: "elevenlabs" as const } : {}), ...(owner ? { owner_id: owner } : {}),
    provider, voice_id: item.voice_id.trim(), model_id: model,
    voice_name: typeof item.voice_name === "string" ? item.voice_name.replace(/\s+/g, " ").trim().slice(0, 120) : "",
    ...(typeof item.language_code === "string" && /^[A-Za-z ()-]{2,40}$/.test(item.language_code) ? { language_code: item.language_code } : {}),
    stability: clamp(item.stability, 0, 1, 0.5),
    similarity_boost: clamp(item.similarity_boost, 0, 1, 0.75),
    style: clamp(item.style, 0, 1, 0),
    use_speaker_boost: item.use_speaker_boost !== false,
    speed: clamp(item.speed, speed[0], speed[1], 1),
    pitch: Math.round(clamp(item.pitch, -12, 12, 0)),
    vol: clamp(item.vol, 0.01, 10, 1),
    ...(typeof item.preview_url === "string" && item.preview_url.startsWith("https://") ? { preview_url: item.preview_url.slice(0, 2000) } : {}),
  };
}

/** The Mega Projects preset on top of the current voice (ElevenLabs only). */
export function withMegaProjects(settings: VibiSettings): VibiSettings {
  return settings.provider === "elevenlabs" ? { ...settings, ...MEGA_PROJECTS } : settings;
}

/** What the engine receives for one use: the language set by where the voice speaks. A Vibi voice is sent as it always was,
 * with its ElevenLabs owner when known (a job may read it with an ElevenLabs key, Issue #1146). */
export function settingsFor(settings: VibiSettings, use: VibiUseName): Record<string, unknown> {
  const elevenlabs = settings.provider === "elevenlabs";
  // Every use but documentary narration reads Vietnamese. Narration reads the voice's own language_code when it names a
  // Latin-script language (de, German…, #1175), else English, as before.
  const own = use === "documentary" ? latinLanguage(settings.language_code) : null;
  const language = use !== "documentary" ? (elevenlabs ? "vi" : "Vietnamese") : own ? (elevenlabs ? own.code : own.english) : (elevenlabs ? "en" : "English");
  const { preview_url: _preview, service, owner_id: owner, ...rest } = settings;
  return { ...rest, ...(service === "elevenlabs" ? { service } : {}), ...(owner && settings.provider === "elevenlabs" ? { owner_id: owner } : {}),
    language_code: language };
}

/** Multilingual v2 has no Vietnamese (https://elevenlabs.io/docs/overview/models): a Vietnamese dub needs another model. */
export function vietnameseAdvice(settings: VibiSettings, use: VibiUseName): string | null {
  return use !== "documentary" && settings.provider === "elevenlabs" && settings.model_id === "eleven_multilingual_v2"
    ? "Multilingual v2 không có tiếng Việt; lồng tiếng Việt nên chọn Turbo v2.5, Flash v2.5 hoặc v3." : null;
}

const percent = (value: number) => `${Math.round(value * 100)} %`;

export function modelName(provider: VibiProvider, modelId: string): string {
  return FALLBACK_MODELS[provider].find((model) => model.model_id === modelId)?.name.replace(/^Eleven /, "") ?? modelId;
}

/** One line describing the choice: "Arnold · ElevenLabs Turbo v2.5 · ổn định 45 % · rõ 78 % · kịch tính 15 %". */
export function settingsSummary(settings: VibiSettings): string {
  const name = settings.voice_name || settings.voice_id;
  if (settings.provider === "minimax") {
    return `${name} · MiniMax ${modelName("minimax", settings.model_id)} · tốc độ ${settings.speed}× · cao độ ${settings.pitch > 0 ? "+" : ""}${settings.pitch} · âm lượng ${settings.vol}`;
  }
  const source = serviceOf(settings) === "elevenlabs" ? "ElevenLabs (khóa riêng)" : "ElevenLabs";
  return `${name} · ${source} ${modelName("elevenlabs", settings.model_id)} · ổn định ${percent(settings.stability)} · rõ ${percent(settings.similarity_boost)} · kịch tính ${percent(settings.style)}` +
    (settings.speed !== 1 ? ` · tốc độ ${settings.speed}×` : "");
}

/** Advice beside the sliders, from Oscar's Mega Projects notes. */
export function settingsAdvice(settings: VibiSettings): string[] {
  if (settings.provider !== "elevenlabs") return [];
  const advice: string[] = [];
  if (settings.stability > 0.7) advice.push("Ổn định trên 70 % làm giọng đều đều như đọc báo, dễ gây buồn ngủ; 40–50 % có nhấn nhá tự nhiên hơn.");
  if (settings.similarity_boost < 0.6) advice.push("Rõ nét dưới 60 % dễ bị rè khi đè lên nhạc nền Cinematic; nên để 75–80 %.");
  if (settings.style > 0.35) advice.push("Kịch tính cao dễ làm giọng bị “kịch”, mất tự nhiên; 10–20 % là đủ.");
  return advice;
}

export function loadChoice(storage: Pick<Storage, "getItem"> | null = safeStorage()): VibiChoice {
  try {
    const value = JSON.parse(storage?.getItem(STORAGE) ?? "{}") as Record<string, unknown>;
    const use = (value.use ?? {}) as Record<string, unknown>;
    const settings = normalizeSettings(value.settings);
    const on = Object.fromEntries(VIBI_USES.map((name) => [name, Boolean(settings) && use[name] === true])) as VibiUse;
    return { settings, use: on, key_choice: isKeyChoice(value.key_choice) ? value.key_choice : "auto" };
  } catch {
    return { settings: null, use: { ...NO_USE }, key_choice: "auto" };
  }
}

export function saveChoice(choice: VibiChoice, storage: Pick<Storage, "setItem"> | null = safeStorage()): void {
  try { storage?.setItem(STORAGE, JSON.stringify(choice)); } catch { /* the choice resets next start */ }
}

function safeStorage(): Storage | null {
  try { return typeof window === "undefined" ? null : window.localStorage; } catch { return null; }
}

/** One job's own voice choice (an agent's `voice_service` / `voice_key`, Issue #1146): the profile's cloud voice read
 * through that service, or the built-in voices; `key` is the saved key (1-based) that starts it. */
export type JobVoice = { service?: VibiService | "built_in"; key?: number };

/** The `cloudVoice` argument of `start_job`: the voice when "Lồng tiếng" should use it, else null. A job that names a
 * service uses the profile's cloud voice even when the dubbing switch is off; "built_in" never does. */
export function dubbingVoice(choice: VibiChoice, dubbing: boolean, job: JobVoice = {}): Record<string, unknown> | null {
  return dubbing ? useVoice(choice, "dubbing", job) : null;
}

/** The cloud voice one use reads with (`vibi` of the tool's command), else null: the use's switch is on, or the job
 * names a service ("profile" follows the switch); "built_in" never; MiniMax never through ElevenLabs. */
export function useVoice(choice: VibiChoice, use: VibiUseName, job: { service?: VibiService | "built_in" | "profile" } = {}): Record<string, unknown> | null {
  if (!choice.settings || job.service === "built_in") return null;
  const named = job.service === "vibi" || job.service === "elevenlabs";
  if (!choice.use[use] && !named) return null;
  if (job.service === "elevenlabs" && choice.settings.provider !== "elevenlabs") return null;
  return settingsFor(choice.settings, use);
}

/** What a tool's command gets for its narration (Issue #1147): the cloud voice and key plan, or nothing (VieNeu). */
export function toolVoice(choice: VibiChoice, use: ToolUse, job: { service?: VibiService | "built_in" | "profile"; key?: number } = {}):
  { vibi: Record<string, unknown>; vibiPlan: Record<string, unknown> | null } | Record<string, never> {
  const vibi = useVoice(choice, use, job);
  if (!vibi) return {};
  const service = job.service === "vibi" || job.service === "elevenlabs" ? job.service : undefined;
  return { vibi, vibiPlan: keyPlan(choice, { ...(service ? { service } : {}), ...(job.key ? { key: job.key } : {}) }) };
}

/** The key plan sent with a cloud voice job (`cloudVoicePlan`, `vibiPlan`): the profile's key choice and the job's own
 * service and key; null when everything is the default. */
export function keyPlan(choice: VibiChoice, job: JobVoice = {}): Record<string, unknown> | null {
  const plan: Record<string, unknown> = {
    ...(choice.key_choice !== "auto" ? { choice: choice.key_choice } : {}),
    ...(job.service && job.service !== "built_in" ? { service: job.service } : {}),
    ...(job.key ? { key: job.key } : {}),
  };
  return Object.keys(plan).length ? plan : null;
}

/** Parse one page of voices from the host. */
export function parseVoicePage(value: unknown): { voices: VibiVoice[]; hasMore: boolean; total: number | null } {
  const page = (value ?? {}) as Record<string, unknown>;
  const text = (item: unknown, limit = 200) => (typeof item === "string" ? item.slice(0, limit) : "");
  const voices = (Array.isArray(page.voices) ? page.voices : []).filter((item): item is Record<string, unknown> =>
    Boolean(item) && typeof item === "object" && typeof (item as Record<string, unknown>).voice_id === "string" && Boolean((item as Record<string, unknown>).voice_id))
    .map((item) => ({
      provider: item.provider === "minimax" ? "minimax" as const : "elevenlabs" as const,
      voice_id: text(item.voice_id, 128), name: text(item.name, 120) || text(item.voice_id, 128), gender: text(item.gender, 20),
      age: text(item.age, 20), accent: text(item.accent, 40), language: text(item.language, 20),
      languages: Array.isArray(item.languages) ? item.languages.filter((lang): lang is string => typeof lang === "string").slice(0, 12) : [],
      description: text(item.description, 300), preview_url: text(item.preview_url, 2000).startsWith("https://") ? text(item.preview_url, 2000) : "",
      image_url: text(item.image_url, 2000).startsWith("https://") ? text(item.image_url, 2000) : "",
      tags: Array.isArray(item.tags) ? item.tags.filter((tag): tag is string => typeof tag === "string").slice(0, 8) : [],
      popularity: typeof item.popularity === "number" ? item.popularity : null,
      ...(typeof item.owner_id === "string" && /^[A-Za-z0-9]{1,128}$/.test(item.owner_id) ? { owner_id: item.owner_id } : {}),
    }));
  return { voices, hasMore: page.has_more === true, total: typeof page.total === "number" ? page.total : null };
}

const GENDERS: Record<string, string> = { male: "Nam", female: "Nữ", neutral: "Trung tính" };

/** "Nam · trung niên · american · tiếng en, vi" */
export function voiceTraits(voice: VibiVoice): string {
  const parts = [GENDERS[voice.gender.toLowerCase()] ?? voice.gender, voice.age.replace("middle aged", "trung niên").replace("young", "trẻ").replace("old", "lớn tuổi"),
    voice.accent, voice.languages.length ? `tiếng ${voice.languages.join(", ")}` : voice.language ? `tiếng ${voice.language}` : ""];
  return parts.filter(Boolean).join(" · ");
}

// ---------- Several keys per service (Issue #1042) ----------

/** One saved key as Cài đặt › Giọng đọc checks it: never the key, only its last four characters. */
export type KeyCheck = {
  index: number; masked?: string; ok: boolean; credit_balance?: number | null; email?: string; name?: string;
  limit?: number | null; resets_at?: number | null; code?: string; message?: string;
};
export type KeyTone = "ok" | "low" | "bad" | "wait";

export function parseKeyChecks(value: unknown): KeyCheck[] {
  const number = (item: unknown) => (typeof item === "number" && Number.isFinite(item) ? item : null);
  const text = (item: unknown, limit = 200) => (typeof item === "string" ? item.slice(0, limit) : undefined);
  return (Array.isArray(value) ? value : []).flatMap((raw): KeyCheck[] => {
    const item = raw && typeof raw === "object" ? raw as Record<string, unknown> : null;
    if (!item || typeof item.index !== "number" || !Number.isInteger(item.index) || item.index < 0) return [];
    return [{ index: item.index, masked: text(item.masked, 8), ok: item.ok === true, credit_balance: number(item.credit_balance),
      email: text(item.email), name: text(item.name, 60), limit: number(item.limit), resets_at: number(item.resets_at),
      code: text(item.code, 40), message: text(item.message, 300) }];
  });
}

const REFUSALS: Record<string, string> = {
  NO_CREDITS: "Hết credit", KEY_INVALID: "Khóa sai hoặc đã bị thu hồi", RATE_LIMITED: "Đang bị giới hạn số yêu cầu, thử lại sau",
  NETWORK: "Không kết nối được", KEY_MISSING: "Khóa trống",
};

/** What a key's row says: its credits left (and when they renew), or why it cannot be used now. */
export function keyState(check: KeyCheck | undefined): { text: string; tone: KeyTone } {
  if (!check) return { text: "Đang kiểm tra…", tone: "wait" };
  if (!check.ok) return { text: REFUSALS[check.code ?? ""] ?? (check.message || "Không kiểm tra được"), tone: "bad" };
  const credits = check.credit_balance;
  const renew = check.resets_at ? new Date(check.resets_at * 1000) : null;
  const when = renew && Number.isFinite(renew.getTime())
    ? ` · làm mới ${String(renew.getDate()).padStart(2, "0")}/${String(renew.getMonth() + 1).padStart(2, "0")}` : "";
  const who = check.email ? ` · ${check.email}` : "";
  if (typeof credits !== "number") return { text: `Dùng được (không đọc được số dư)${when}${who}`, tone: "ok" };
  if (credits <= 0) return { text: `Hết credit${when}${who}`, tone: "bad" };
  const of = typeof check.limit === "number" && check.limit > 0 ? ` / ${check.limit.toLocaleString("vi-VN")}` : "";
  const low = typeof check.limit === "number" && check.limit > 0 && credits < check.limit * 0.1;
  return { text: `Còn ${credits.toLocaleString("vi-VN")}${of} credit${when}${who}`, tone: low ? "low" : "ok" };
}

/** The credits left on every key that answered, or null when none told its balance. */
export function keysTotal(checks: readonly KeyCheck[]): number | null {
  const known = checks.filter((check) => check.ok && typeof check.credit_balance === "number").map((check) => check.credit_balance as number);
  return known.length ? known.reduce((sum, value) => sum + value, 0) : null;
}

/** The checks after the key at `index` moved to the front, renumbered (no new check is needed for a reorder). */
export function promoteCheck(checks: readonly KeyCheck[], index: number): KeyCheck[] {
  const moved = checks.find((check) => check.index === index);
  const rest = checks.filter((check) => check.index !== index);
  return [...(moved ? [moved] : []), ...rest].map((check, position) => ({ ...check, index: position }));
}
