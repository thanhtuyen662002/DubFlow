import { isVoiceId } from "../voices/model.ts";
import type { JobDefaults } from "./defaults.ts";

/**
 * Dubbing requests an agent leaves for the queue through DubFlow's MCP server (ADR-0058, Issue #998).
 * The host's `take_inbox` (inbox.rs) already checked each one; this is the frontend's own check of what came back.
 */
export type InboxOptions = {
  dub: boolean | null;
  voice_id: string | null;
  source_language: "auto" | "zh" | "en" | null;
  burn_in: boolean | null;
  blur_auto: boolean | null;
  separate_background: boolean | null;
  multi_voice: boolean | null;
  translation_engine: "argos" | "hachimi" | null;
  /** Where the job's voice comes from (Issue #1146): "profile" or null follows the profile. */
  voice_service: "profile" | "vibi" | "elevenlabs" | "built_in" | null;
  /** The saved key (1-based) that starts the job. */
  voice_key: number | null;
};

/** `profile`: the settings profile the agent chose for the video (ADR-0061); null runs it with the active one. */
export type InboxRequest = { id: string; source_path: string; title: string; options: InboxOptions; profile: string | null };

/** The ids the MCP server gives (dubbing.py ID): an agent's video in Hàng đợi. */
export const AGENT_JOB_ID = /^mcp-[0-9a-z-]{8,64}$/;

export function isAgentJob(job: { id: string } | undefined): boolean {
  return !!job && AGENT_JOB_ID.test(job.id);
}

function flag(value: unknown): boolean | null | undefined {
  return value === null || value === undefined ? null : typeof value === "boolean" ? value : undefined;
}

function choice<T extends string>(value: unknown, allowed: readonly T[]): T | null | undefined {
  if (value === null || value === undefined) return null;
  return allowed.includes(value as T) ? value as T : undefined;
}

/** A saved key's number (1-10); undefined when it is something else. */
function voiceKey(value: unknown): number | null | undefined {
  if (value === null || value === undefined) return null;
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 10 ? value : undefined;
}

function parseRequest(value: unknown): InboxRequest | null {
  if (!value || typeof value !== "object") return null;
  const item = value as Record<string, unknown>;
  // An edit request (ADR-0059) is Chỉnh sửa's, not the queue's.
  if (item.kind !== undefined && item.kind !== "dubbing") return null;
  const raw = (item.options && typeof item.options === "object" ? item.options : {}) as Record<string, unknown>;
  if (typeof item.id !== "string" || !AGENT_JOB_ID.test(item.id) || typeof item.source_path !== "string" || !item.source_path.trim()) return null;
  const options: InboxOptions = {
    dub: flag(raw.dub) as boolean | null,
    voice_id: raw.voice_id === null || raw.voice_id === undefined ? null : isVoiceId(raw.voice_id) ? raw.voice_id : null,
    source_language: choice(raw.source_language, ["auto", "zh", "en"] as const) as InboxOptions["source_language"],
    burn_in: flag(raw.burn_in) as boolean | null,
    blur_auto: flag(raw.blur_auto) as boolean | null,
    separate_background: flag(raw.separate_background) as boolean | null,
    multi_voice: flag(raw.multi_voice) as boolean | null,
    translation_engine: choice(raw.translation_engine, ["argos", "hachimi"] as const) as InboxOptions["translation_engine"],
    voice_service: choice(raw.voice_service, ["profile", "vibi", "elevenlabs", "built_in"] as const) as InboxOptions["voice_service"],
    voice_key: voiceKey(raw.voice_key) as number | null,
  };
  if (Object.values(options).some((option) => option === undefined)) return null;
  const title = typeof item.title === "string" ? item.title.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, 200) : "";
  const profile = item.profile === undefined || item.profile === null ? null : item.profile;
  if (profile !== null && !(typeof profile === "string" && /^p-[0-9a-f]{8}$/.test(profile))) return null;
  return { id: item.id, source_path: item.source_path, title, options, profile };
}

export function parseInboxRequests(value: unknown): InboxRequest[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 20).map(parseRequest).filter((request): request is InboxRequest => request !== null);
}

/** What a request's job gets: each option the agent left out is the user's own default. */
export type AgentJobPlan = {
  dubbing: boolean;
  voiceId: string | null;
  sourceLanguage: "zh" | "en" | null;
  burnIn: boolean;
  blurAuto: boolean;
  separateBackground: boolean;
  multiVoice: boolean;
  translationEngine: "argos" | "hachimi";
  mastering: JobDefaults["mastering"] | null;
  /** The agent's voice service for this job; null follows the profile. */
  voiceService: "vibi" | "elevenlabs" | "built_in" | null;
  voiceKey: number | null;
};

export function agentJobPlan(options: InboxOptions, defaults: JobDefaults): AgentJobPlan {
  const language = options.source_language === null ? defaults.sourceLanguage ?? null
    : options.source_language === "auto" ? null : options.source_language;
  return {
    dubbing: options.dub ?? defaults.dubbing,
    voiceId: options.voice_id ?? defaults.voiceId,
    sourceLanguage: language,
    burnIn: options.burn_in ?? defaults.burnIn,
    // Manual blur rectangles belong to one layout of the frame: an agent's video gets automatic blur or none.
    blurAuto: options.blur_auto ?? (defaults.blurAuto || !!defaults.blurRegions?.length),
    separateBackground: options.separate_background ?? defaults.separateBackground,
    multiVoice: options.multi_voice ?? defaults.multiVoice,
    translationEngine: options.translation_engine ?? defaults.translationEngine ?? "argos",
    mastering: defaults.mastering ?? null,
    voiceService: options.voice_service === "profile" ? null : options.voice_service,
    voiceKey: options.voice_key,
  };
}

/** How long one look at the inbox may take before the next goes ahead anyway (Issue #1273). */
export const INBOX_STUCK_MS = 120_000;

/**
 * One look at the inbox at a time, but never one that never ends (Issue #1273): on 2026-12-12 the 1.2.32 app took no
 * request for three hours while it stayed open, its look apparently waiting on a call that never settled. A look that
 * has run INBOX_STUCK_MS lets the next one start (the host moves each request aside as it hands it over, so two looks
 * never take the same one) and is counted as a stall.
 */
export class InboxGate {
  private since = 0;
  private turn = 0;
  stalls = 0;
  lastStallMs = 0;

  /** A look may start now: its turn (pass it to `finish`), or null while the one before is still within its time. */
  start(now: number): number | null {
    if (this.since && now - this.since < INBOX_STUCK_MS) return null;
    if (this.since) {
      this.stalls += 1;
      this.lastStallMs = now - this.since;
    }
    this.since = now;
    this.turn += 1;
    return this.turn;
  }

  /** The look of this turn ended; a stalled look that ends after a newer one started changes nothing. */
  finish(turn: number): void {
    if (turn === this.turn) this.since = 0;
  }
}
