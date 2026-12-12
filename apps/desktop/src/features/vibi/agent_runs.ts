/**
 * An agent's Tổng hợp, Gói đăng bài or documentary narration read with the profile's cloud voice (Issue #1147,
 * ADR-0066): the MCP server cannot hold the voice keys, so it leaves an inbox request (inbox.rs::parse_tool) and the
 * open app starts the run with its own command, adding the voice, the key plan and its own choices. The keys stay in
 * the host. Without a cloud voice the MCP server runs these tools itself, as before. A documentary's CTA lines
 * (Issue #1223, ADR-0073) are read the same way, always in the voice and settings that read its narration.
 */
import { keyPlan, toolVoice, useVoice, type VibiChoice } from "./model.ts";

export type RunKind = "compilation" | "package" | "docu_narrate" | "docu_cta";
export type AgentRun = {
  id: string; kind: RunKind; request: Record<string, unknown>;
  voiceService: "profile" | "vibi" | "elevenlabs"; voiceKey: number | null;
  /** The settings profile whose cloud voice reads it (#1281: a documentary narration names its project's own profile);
   * null is the active one. */
  profile: string | null;
};

/** The request keys an agent may send per kind (inbox.rs COMPILATION_KEYS, PACKAGE_KEYS, NARRATE_KEYS, CTA_KEYS). */
export const RUN_KEYS: Readonly<Record<RunKind, readonly string[]>> = {
  compilation: ["title", "layout", "voiceId", "speed", "music", "musicVolume", "intro", "outro", "items", "outputRoot"],
  package: ["outputPath", "intro", "outro", "voiceId", "speed", "music", "musicVolume", "background"],
  docu_narrate: ["dir", "voice", "speed"],
  docu_cta: ["dir"],
};

const NAMES: Record<RunKind, string> = { compilation: "Tổng hợp", package: "Gói đăng bài", docu_narrate: "lời đọc phim tài liệu",
  docu_cta: "câu kêu gọi (CTA) của phim tài liệu" };

function isKind(value: unknown): value is RunKind {
  return value === "compilation" || value === "package" || value === "docu_narrate" || value === "docu_cta";
}

/** take_inbox's runs (inbox.rs already checked them), checked again. */
export function parseAgentRuns(value: unknown): AgentRun[] {
  if (!Array.isArray(value)) return [];
  const runs: AgentRun[] = [];
  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const raw = item as Record<string, unknown>;
    if (!isKind(raw.kind) || typeof raw.id !== "string" || !/^mcp-[0-9a-z-]{8,64}$/.test(raw.id)) continue;
    const request = raw.request;
    if (!request || typeof request !== "object" || Array.isArray(request)) continue;
    if (!Object.keys(request).every((key) => RUN_KEYS[raw.kind as RunKind].includes(key))) continue;
    const service = raw.voice_service;
    if (service !== "profile" && service !== "vibi" && service !== "elevenlabs") continue;
    const key = typeof raw.voice_key === "number" && Number.isInteger(raw.voice_key) && raw.voice_key >= 1 && raw.voice_key <= 10 ? raw.voice_key : null;
    const profile = raw.kind === "docu_narrate" && typeof raw.profile === "string" && /^p-[0-9a-f]{8}$/.test(raw.profile) ? raw.profile : null;
    runs.push({ id: raw.id, kind: raw.kind, request: request as Record<string, unknown>, voiceService: service, voiceKey: key, profile });
  }
  return runs;
}

/** A cloud voice's own speed range (ElevenLabs voice_settings, Vibi.pro). */
const CLOUD_SPEEDS: Record<string, [number, number]> = { elevenlabs: [0.7, 1.2], vibi: [0.5, 2.0] };

/** The cloud voice read at an agent's narrate speed instead of the profile's, inside its service's range; 1 or none
 * keeps the profile's (the Fehmarnbelt film, 2026-12-12: the speed was not passed on, and Warren read 184 wpm). */
export function withSpeed(settings: Record<string, unknown>, speed: unknown): Record<string, unknown> {
  if (typeof speed !== "number" || !Number.isFinite(speed) || speed === 1) return settings;
  const [low, high] = CLOUD_SPEEDS[settings.provider === "elevenlabs" ? "elevenlabs" : "vibi"];
  return { ...settings, speed: Math.round(Math.min(high, Math.max(low, speed)) * 100) / 100 };
}

/** The command that starts a run and its arguments, or why the profile's voice cannot read it now. */
export function runCommand(run: AgentRun, choice: VibiChoice, cpuOnly: boolean):
  { command: string; args: Record<string, unknown> } | { refused: string } {
  // The CTA lines are read in the narration's own voice and key plan (saved with the project), never the profile's.
  if (run.kind === "docu_cta") return { command: "docu_cta_voice", args: { dir: run.request.dir } };
  const job = { service: run.voiceService, ...(run.voiceKey ? { key: run.voiceKey } : {}) };
  const name = NAMES[run.kind];
  const refused = { refused: !choice.settings
    ? `Hồ sơ chưa chọn giọng đám mây; chọn giọng trong Cài đặt › Giọng đọc rồi gửi lại ${name}.`
    : run.voiceService === "elevenlabs" && choice.settings.provider !== "elevenlabs"
      ? "Giọng MiniMax của hồ sơ chỉ đọc được qua Vibi.pro."
      : `Hồ sơ đang tắt giọng đám mây cho ${name}; bật trong Cài đặt › Giọng đọc hoặc gửi lại với voice_service vibi hay elevenlabs.` };
  if (run.kind === "docu_narrate") {
    const vibi = useVoice(choice, "documentary", job);
    if (!vibi) return refused;
    const plan = keyPlan(choice, { ...(run.voiceService !== "profile" ? { service: run.voiceService } : {}), ...(run.voiceKey ? { key: run.voiceKey } : {}) });
    return { command: "docu_narrate", args: { dir: run.request.dir, voice: run.request.voice, speed: run.request.speed ?? 1,
      vibi: withSpeed(vibi, run.request.speed), vibiPlan: plan } };
  }
  const voice = toolVoice(choice, run.kind, job);
  if (!("vibi" in voice)) return refused;
  return { command: run.kind === "compilation" ? "compilation_render" : "package_video", args: { request: { ...run.request, cpuOnly, ...voice } } };
}

/** The answer for `inbox_report` once the command returned: where the run is, for the agent to follow. */
export function startedReport(run: AgentRun, result: unknown): Record<string, unknown> {
  const name = NAMES[run.kind];
  const where = run.kind === "compilation" ? { run: typeof result === "string" ? result : null }
    : run.kind === "package" ? { video: run.request.outputPath } : { project: run.request.dir };
  if (run.kind === "docu_cta") return { state: "STARTED", message: `DubFlow đang đọc ${name} bằng giọng đã đọc lời dẫn.`, ...where };
  return { state: "STARTED", message: `DubFlow đang làm ${name} bằng giọng đám mây (khóa có đủ credit được chọn trước khi đọc).`, ...where };
}
