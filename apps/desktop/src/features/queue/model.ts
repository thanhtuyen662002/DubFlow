import { isBlurRegionList, type BlurRegion } from "../blur/region.ts";
import { isCancelled, type JobStatus, type JobStatusState } from "../job_status/status.ts";
import { isDubbingOptions, type DubbingOptions } from "../voices/model.ts";
import { isJobGlossary, type JobGlossary } from "../ai/glossary.ts";

export const QUEUE_SCHEMA_VERSION = 1 as const;
export const DEFAULT_QUEUE_LIMIT = 10_000;

/** The levels of Tối ưu hậu kỳ tự động a job can keep (Tắt is no value). */
export type MasteringLevel = "light" | "balanced" | "dynamic";
export function isMasteringLevel(value: unknown): value is MasteringLevel {
  return value === "light" || value === "balanced" || value === "dynamic";
}

export type QueueJob = {
  id: string;
  sourcePath: string;
  displayName: string;
  createdAt: string;
  status: JobStatus;
  outputPath: string | null;
  dubbing: DubbingOptions;
  /** Explicit output directory: a reviewed re-run, or a downloaded link. */
  outputDir?: string;
  /** The video link this local file was downloaded from. */
  originUrl?: string;
  /** The completed job this one revises with reviewed translations. */
  revisionOf?: string;
  /** Burn subtitles into the video (default true); false keeps them as files only. */
  burnIn?: boolean;
  /** Dark box behind burned subtitles to cover source hard-subs (default false). */
  subtitleBox?: boolean;
  /** Spoken language of the source; undefined lets ASR detect it. */
  sourceLanguage?: "zh" | "en";
  /** Opt-in Chinese translator; undefined means the default Argos route. */
  translationEngine?: "hachimi";
  /** Source-caption rectangles to blur (fractions of the frame); undefined = no blur. */
  blurRegions?: BlurRegion[];
  /** Detect and blur burned-in captions automatically (instead of manual regions). */
  blurAuto?: true;
  /** Experimental: a different Vietnamese voice per detected source speaker. */
  multiVoice?: true;
  /** Experimental: dub over the separated music/effects instead of the ducked original audio. */
  separateBackground?: true;
  /** Tối ưu hậu kỳ tự động (ADR-0055); undefined is Tắt: rendered exactly as before. */
  mastering?: MasteringLevel;
  /** An agent's voice choice for this video (Issue #1146): the profile's cloud voice read through this service, or the
   * built-in voices; undefined follows the profile. */
  voiceService?: "vibi" | "elevenlabs" | "built_in";
  /** The saved key (1-based) of that service that starts the dubbing; undefined lets DubFlow pick by credits. */
  voiceKey?: number;
  /** Speaker id ("S1"…) -> voice id, chosen in review after a multi-voice run. */
  speakerVoices?: Record<string, string>;
  /** Thuật ngữ & ngữ cảnh of this video (Issue #903); undefined: only the shared glossaries marked for every video. */
  glossary?: JobGlossary;
  /** The settings profile this video runs with (ADR-0061); undefined: the active one (a job from before profiles). */
  profileId?: string;
  /** When processing first ran and when it reached a terminal state (ISO). */
  startedAt?: string;
  finishedAt?: string;
};

export type QueueSnapshot = {
  schema_version: typeof QUEUE_SCHEMA_VERSION;
  selected_job_id: string | null;
  jobs: QueueJob[];
};

export type QueueSummary = {
  total: number;
  queued: number;
  active: number;
  waiting: number;
  completed: number;
  /** FAILED jobs that the user did not cancel. */
  failed: number;
  /** FAILED/cancelled jobs: job_status v1 has no CANCELLED state, so a user cancel persists as FAILED with reason "cancelled". */
  cancelled: number;
};

export type SnapshotStorage = {
  read(): string | null;
  write(serialized: string): void;
};

export type QueueClock = () => string;
export type QueueIdFactory = () => string;

function newQueueJobId(): string {
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  return `job-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

export type QueueListener = (snapshot: QueueSnapshot) => void;

const ACTIVE_STATES = new Set<JobStatusState>([
  "RUNNING",
  "RETRYING",
  "RECOVERED",
  "WORKER_LOST",
]);

const WAITING_STATES = new Set<JobStatusState>([
  "WAITING_RESOURCE",
  "WAITING_EXTERNAL",
  "BLOCKED_NEEDS_ACTION",
]);

const TERMINAL_STATES = new Set<JobStatusState>(["COMPLETED", "FAILED"]);

function emptyStatus(): JobStatus {
  return {
    schema_version: 1,
    state: "QUEUED",
    reason: "queued",
    message: "Chờ xử lý",
    checkpoint_id: null,
    progress: {
      completed_units: "0",
      total_units: null,
      heartbeat_sequence: "0",
    },
    retry: {
      attempt: "0",
      max_attempts: "3",
      condition_fingerprint: null,
    },
    resource: {
      kind: null,
      held: false,
      release_requested: false,
    },
  };
}

function cloneSnapshot(snapshot: QueueSnapshot): QueueSnapshot {
  return JSON.parse(JSON.stringify(snapshot)) as QueueSnapshot;
}

function isDecimalString(value: unknown, maxLength: number): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value.length <= maxLength &&
    /^(0|[1-9][0-9]*)$/.test(value)
  );
}

function isJobStatus(value: unknown): value is JobStatus {
  if (!value || typeof value !== "object") return false;
  const status = value as Partial<JobStatus>;
  if (status.schema_version !== 1 || typeof status.reason !== "string" || !status.reason) {
    return false;
  }
  if (typeof status.message !== "string" || !status.message) return false;
  if (
    ![
      "QUEUED",
      "RUNNING",
      "WAITING_RESOURCE",
      "WAITING_EXTERNAL",
      "RETRYING",
      "WORKER_LOST",
      "RECOVERED",
      "BLOCKED_NEEDS_ACTION",
      "COMPLETED",
      "FAILED",
    ].includes(status.state as string)
  ) {
    return false;
  }
  if (status.checkpoint_id !== null && typeof status.checkpoint_id !== "string") return false;
  const progress = status.progress;
  const retry = status.retry;
  const resource = status.resource;
  if (!progress || !retry || !resource) return false;
  if (
    !isDecimalString(progress.completed_units, 20) ||
    (progress.total_units !== null && !isDecimalString(progress.total_units, 20)) ||
    !isDecimalString(progress.heartbeat_sequence, 20)
  ) {
    return false;
  }
  if (!isDecimalString(retry.attempt, 10) || !isDecimalString(retry.max_attempts, 10)) {
    return false;
  }
  if (retry.condition_fingerprint !== null && typeof retry.condition_fingerprint !== "string") {
    return false;
  }
  if (
    resource.kind !== null &&
    !["GPU", "CPU", "DISK", "NETWORK", "WORKER_SLOT"].includes(resource.kind)
  ) {
    return false;
  }
  return typeof resource.held === "boolean" && typeof resource.release_requested === "boolean";
}

function isQueueJob(value: unknown): value is QueueJob {
  if (!value || typeof value !== "object") return false;
  const job = value as Partial<QueueJob>;
  return (
    typeof job.id === "string" && job.id.length > 0 &&
    typeof job.sourcePath === "string" && job.sourcePath.length > 0 &&
    typeof job.displayName === "string" && job.displayName.length > 0 &&
    typeof job.createdAt === "string" && !Number.isNaN(Date.parse(job.createdAt)) &&
    isJobStatus(job.status) &&
    (job.outputPath === null || typeof job.outputPath === "string") &&
    (job.dubbing === undefined || isDubbingOptions(job.dubbing)) &&
    (job.outputDir === undefined || (typeof job.outputDir === "string" && job.outputDir.length > 0)) &&
    (job.originUrl === undefined || (typeof job.originUrl === "string" && /^https?:\/\//.test(job.originUrl))) &&
    (job.revisionOf === undefined || (typeof job.revisionOf === "string" && job.revisionOf.length > 0)) &&
    (job.burnIn === undefined || typeof job.burnIn === "boolean") &&
    (job.sourceLanguage === undefined || job.sourceLanguage === "zh" || job.sourceLanguage === "en") &&
    (job.subtitleBox === undefined || typeof job.subtitleBox === "boolean") &&
    (job.translationEngine === undefined || job.translationEngine === "hachimi") &&
    (job.blurRegions === undefined || isBlurRegionList(job.blurRegions)) &&
    (job.blurAuto === undefined || job.blurAuto === true) &&
    (job.multiVoice === undefined || job.multiVoice === true) &&
    (job.separateBackground === undefined || job.separateBackground === true) &&
    (job.mastering === undefined || isMasteringLevel(job.mastering)) &&
    (job.voiceService === undefined || job.voiceService === "vibi" || job.voiceService === "elevenlabs" || job.voiceService === "built_in") &&
    (job.voiceKey === undefined || isVoiceKey(job.voiceKey)) &&
    (job.speakerVoices === undefined || isSpeakerVoices(job.speakerVoices)) &&
    (job.glossary === undefined || isJobGlossary(job.glossary)) &&
    (job.profileId === undefined || isProfileId(job.profileId)) &&
    (job.startedAt === undefined || !Number.isNaN(Date.parse(job.startedAt))) &&
    (job.finishedAt === undefined || !Number.isNaN(Date.parse(job.finishedAt)))
  );
}

/** Up to eight "S1".."S8" -> voice id entries. */
export function isSpeakerVoices(value: unknown): value is Record<string, string> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const entries = Object.entries(value as Record<string, unknown>);
  return entries.length > 0 && entries.length <= 8
    && entries.every(([speaker, voice]) => /^S[1-8]$/.test(speaker) && typeof voice === "string" && /^[a-z0-9-]{1,96}$/.test(voice));
}

export function parseQueueSnapshot(serialized: string | null): QueueSnapshot | null {
  if (!serialized) return null;
  try {
    const parsed: unknown = JSON.parse(serialized);
    if (!parsed || typeof parsed !== "object") return null;
    const snapshot = parsed as Partial<QueueSnapshot>;
    if (
      snapshot.schema_version !== QUEUE_SCHEMA_VERSION ||
      (snapshot.selected_job_id !== null && typeof snapshot.selected_job_id !== "string") ||
      !Array.isArray(snapshot.jobs) ||
      snapshot.jobs.length > DEFAULT_QUEUE_LIMIT ||
      !snapshot.jobs.every(isQueueJob)
    ) {
      return null;
    }
    const ids = new Set(snapshot.jobs.map((job) => job.id));
    if (snapshot.selected_job_id !== null && !ids.has(snapshot.selected_job_id)) return null;
    if (ids.size !== snapshot.jobs.length) return null;
    const restored = cloneSnapshot(snapshot as QueueSnapshot);
    for (const job of restored.jobs) job.dubbing ??= { enabled: false, voiceId: null };
    return restored;
  } catch {
    return null;
  }
}

export function serializeQueueSnapshot(snapshot: QueueSnapshot): string {
  const parsed = parseQueueSnapshot(JSON.stringify(snapshot));
  if (!parsed) throw new Error("Cannot serialize an invalid queue snapshot");
  return JSON.stringify(parsed);
}

export function summarizeQueue(snapshot: QueueSnapshot): QueueSummary {
  const summary: QueueSummary = {
    total: snapshot.jobs.length,
    queued: 0,
    active: 0,
    waiting: 0,
    completed: 0,
    failed: 0,
    cancelled: 0,
  };
  for (const job of snapshot.jobs) {
    if (job.status.state === "QUEUED") summary.queued += 1;
    else if (ACTIVE_STATES.has(job.status.state)) summary.active += 1;
    else if (WAITING_STATES.has(job.status.state)) summary.waiting += 1;
    else if (job.status.state === "COMPLETED") summary.completed += 1;
    else if (isCancelled(job.status)) summary.cancelled += 1;
    else if (job.status.state === "FAILED") summary.failed += 1;
  }
  return summary;
}

/** A new run folder next to `outputDir`, named from the new job's id. */
export function siblingRunDir(outputDir: string, jobId: string): string {
  const separator = outputDir.includes("\\") ? "\\" : "/";
  const trimmed = outputDir.replace(/[\\/]+$/, "");
  const cut = Math.max(trimmed.lastIndexOf("\\"), trimmed.lastIndexOf("/"));
  const parent = cut > 0 ? trimmed.slice(0, cut) : trimmed;
  const tag = jobId.replace(/[^a-zA-Z0-9]/g, "").slice(-12).toLowerCase() || "retry";
  return `${parent}${separator}run-${tag}`;
}

/** A saved cloud voice key's number (ai_keys.rs keeps at most 10 per service). */
export function isVoiceKey(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 10;
}

/** A settings profile's id (profiles.rs): p- and 8 hex digits. */
export function isProfileId(value: unknown): value is string {
  return typeof value === "string" && /^p-[0-9a-f]{8}$/.test(value);
}

/** Processing options a rerun keeps from the job it repeats. */
function copyOptions(from: QueueJob, to: QueueJob): void {
  if (from.profileId !== undefined) to.profileId = from.profileId;
  if (from.burnIn !== undefined) to.burnIn = from.burnIn;
  if (from.subtitleBox !== undefined) to.subtitleBox = from.subtitleBox;
  if (from.sourceLanguage !== undefined) to.sourceLanguage = from.sourceLanguage;
  if (from.translationEngine !== undefined) to.translationEngine = from.translationEngine;
  if (from.blurRegions !== undefined) to.blurRegions = from.blurRegions.map((region) => ({ ...region }));
  if (from.blurAuto) to.blurAuto = true;
  if (from.multiVoice) to.multiVoice = true;
  if (from.separateBackground) to.separateBackground = true;
  if (from.mastering) to.mastering = from.mastering;
  if (from.voiceService) to.voiceService = from.voiceService;
  if (from.voiceKey) to.voiceKey = from.voiceKey;
  if (from.speakerVoices) to.speakerVoices = { ...from.speakerVoices };
  if (from.glossary) to.glossary = JSON.parse(JSON.stringify(from.glossary)) as JobGlossary;
}

export function createQueueJob(
  id: string,
  sourcePath: string,
  createdAt: string,
): QueueJob {
  const trimmedPath = sourcePath.trim();
  if (!trimmedPath) throw new Error("A local source path is required");
  if (!id.trim()) throw new Error("A stable job id is required");
  if (Number.isNaN(Date.parse(createdAt))) throw new Error("createdAt must be an ISO timestamp");
  const normalizedPath = trimmedPath.replaceAll("\\", "/");
  const name = normalizedPath.split("/").filter(Boolean).at(-1) ?? normalizedPath;
  return {
    id,
    sourcePath: trimmedPath,
    displayName: name,
    createdAt,
    status: emptyStatus(),
    outputPath: null,
    dubbing: { enabled: false, voiceId: null },
  };
}

export class QueueController {
  private snapshot: QueueSnapshot;
  private readonly listeners = new Set<QueueListener>();
  private readonly storage: SnapshotStorage;
  private readonly clock: QueueClock;
  private readonly queueLimit: number;
  private readonly idFactory: QueueIdFactory;
  /** The profile a new video gets (ADR-0061): the active one. */
  private profileSource: () => string | null = () => null;

  constructor(
    storage: SnapshotStorage,
    clock: QueueClock = () => new Date().toISOString(),
    queueLimit = DEFAULT_QUEUE_LIMIT,
    idFactory: QueueIdFactory = newQueueJobId,
  ) {
    this.storage = storage;
    this.clock = clock;
    this.queueLimit = queueLimit;
    this.idFactory = idFactory;
    const restored = parseQueueSnapshot(storage.read());
    this.snapshot = restored ?? {
      schema_version: QUEUE_SCHEMA_VERSION,
      selected_job_id: null,
      jobs: [],
    };
  }

  /** Where new videos take their settings profile from (the app's active profile). */
  setProfileSource(source: () => string | null): void {
    this.profileSource = source;
  }

  private stampProfile(job: QueueJob, profileId?: string | null): void {
    const id = profileId ?? this.profileSource();
    if (isProfileId(id)) job.profileId = id;
  }

  /** The settings profile of a video not started yet; null: the active one when it starts. */
  setProfile(jobId: string, profileId: string | null): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (profileId === null) delete job.profileId;
    else if (isProfileId(profileId)) job.profileId = profileId;
    else throw new Error("Invalid profile id");
    this.commit();
  }

  subscribe(listener: QueueListener): () => void {
    this.listeners.add(listener);
    listener(cloneSnapshot(this.snapshot));
    return () => this.listeners.delete(listener);
  }

  getSnapshot(): QueueSnapshot {
    return cloneSnapshot(this.snapshot);
  }

  getSummary(): QueueSummary {
    return summarizeQueue(this.snapshot);
  }

  addPaths(paths: readonly string[]): string[] {
    const existing = new Set(this.snapshot.jobs.map((job) => job.sourcePath));
    const added: string[] = [];
    for (const path of paths) {
      const trimmed = path.trim();
      if (!trimmed || existing.has(trimmed)) continue;
      if (this.snapshot.jobs.length >= this.queueLimit) {
        throw new Error(`Queue limit of ${this.queueLimit} jobs reached`);
      }
      const job = createQueueJob(this.allocateId(), trimmed, this.clock());
      this.stampProfile(job);
      this.snapshot.jobs.push(job);
      existing.add(trimmed);
      added.push(job.id);
    }
    if (added.length > 0) {
      this.snapshot.selected_job_id ??= added[0];
      this.commit();
    }
    return added;
  }

  /** Queue a file downloaded from a link, named after the link, output in outputDir. */
  addLinkJob(path: string, url: string, displayName: string, outputDir: string): string | null {
    if (this.snapshot.jobs.some((job) => job.sourcePath === path.trim())) return null;
    if (this.snapshot.jobs.length >= this.queueLimit) throw new Error(`Queue limit of ${this.queueLimit} jobs reached`);
    if (!/^https?:\/\//.test(url) || !outputDir.trim()) throw new Error("A link and an output directory are required");
    const job = createQueueJob(this.allocateId(), path, this.clock());
    job.displayName = displayName.trim() || job.displayName;
    job.originUrl = url;
    job.outputDir = outputDir;
    this.stampProfile(job);
    this.snapshot.jobs.push(job);
    this.snapshot.selected_job_id = job.id;
    this.commit();
    return job.id;
  }

  /** Queue an agent's request (ADR-0058) under its own id; null when that id is already in the list. */
  addAgentJob(id: string, path: string, title: string, profileId: string | null = null): string | null {
    if (!/^mcp-[0-9a-z-]{8,64}$/.test(id)) throw new Error("An agent job id is mcp-…");
    if (this.snapshot.jobs.some((job) => job.id === id)) return null;
    if (this.snapshot.jobs.length >= this.queueLimit) throw new Error(`Queue limit of ${this.queueLimit} jobs reached`);
    const job = createQueueJob(id, path, this.clock());
    job.displayName = title.trim() || job.displayName;
    this.stampProfile(job, profileId);
    this.snapshot.jobs.push(job);
    this.snapshot.selected_job_id ??= job.id;
    this.commit();
    return job.id;
  }

  selectJob(jobId: string | null): void {
    if (jobId !== null && !this.snapshot.jobs.some((job) => job.id === jobId)) {
      throw new Error(`Unknown job: ${jobId}`);
    }
    this.snapshot.selected_job_id = jobId;
    this.commit();
  }

  updateStatus(jobId: string, status: JobStatus, outputPath?: string | null): void {
    const job = this.requireJob(jobId);
    if (!isJobStatus(status)) throw new Error("Invalid job status");
    job.status = cloneSnapshot({
      schema_version: QUEUE_SCHEMA_VERSION,
      selected_job_id: null,
      jobs: [{ ...job, status }],
    }).jobs[0].status;
    if (outputPath !== undefined) job.outputPath = outputPath;
    if (ACTIVE_STATES.has(status.state) && job.startedAt === undefined) job.startedAt = this.clock();
    if (TERMINAL_STATES.has(status.state) && job.startedAt !== undefined && job.finishedAt === undefined) {
      job.finishedAt = this.clock();
    }
    this.commit();
  }

  retryJob(jobId: string): string {
    const job = this.requireJob(jobId);
    if (!TERMINAL_STATES.has(job.status.state) && job.status.state !== "BLOCKED_NEEDS_ACTION") {
      throw new Error("Only terminal or blocked jobs can be retried");
    }
    if (this.snapshot.jobs.length >= this.queueLimit) throw new Error(`Queue limit of ${this.queueLimit} jobs reached`);
    // The durable original remains terminal with its original options/artifacts.
    // An explicit rerun is a distinct executable job, including its voice.
    const retry = createQueueJob(this.allocateId(), job.sourcePath, this.clock());
    retry.dubbing = { ...job.dubbing };
    if (job.originUrl) retry.originUrl = job.originUrl;
    // Same name and options; a pinned output folder gets a fresh sibling run,
    // so a downloaded video keeps its results under "DubFlow Output" instead
    // of falling back to the folder of its cached source file.
    retry.displayName = job.displayName;
    if (job.outputDir) retry.outputDir = siblingRunDir(job.outputDir, retry.id);
    copyOptions(job, retry);
    retry.status = {
      ...emptyStatus(),
      reason: "manual_retry",
      message: "Đang chờ xử lý bản mới",
    };
    this.snapshot.jobs.push(retry);
    this.snapshot.selected_job_id = retry.id;
    this.commit();
    return retry.id;
  }

  /**
   * Queue a re-run of a finished job in its own output directory, so the
   * worker reuses transcription/translation and applies reviewed text.
   */
  reviseJob(jobId: string, outputDir: string): string {
    const job = this.requireJob(jobId);
    if (job.status.state !== "COMPLETED") throw new Error("Only completed jobs can be revised");
    if (!outputDir.trim()) throw new Error("An output directory is required");
    if (this.snapshot.jobs.length >= this.queueLimit) throw new Error(`Queue limit of ${this.queueLimit} jobs reached`);
    const revision = createQueueJob(this.allocateId(), job.sourcePath, this.clock());
    revision.dubbing = { ...job.dubbing };
    revision.outputDir = outputDir;
    revision.revisionOf = job.id;
    copyOptions(job, revision);
    if (job.originUrl) revision.originUrl = job.originUrl;
    revision.displayName = job.displayName;
    revision.status = { ...emptyStatus(), reason: "review_revision", message: "Chờ xử lý lại với bản dịch đã sửa" };
    this.snapshot.jobs.push(revision);
    this.snapshot.selected_job_id = revision.id;
    this.commit();
    return revision.id;
  }

  setSourceLanguage(jobId: string, language: "zh" | "en" | null): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (language === null) delete job.sourceLanguage;
    else job.sourceLanguage = language;
    this.commit();
  }

  /** Pin the output directory the host chose at first start, so resumes reuse it. */
  pinOutputDir(jobId: string, outputDir: string): void {
    const job = this.requireJob(jobId);
    if (job.outputDir !== undefined || !outputDir.trim()) return;
    job.outputDir = outputDir;
    this.commit();
  }

  setTranslationEngine(jobId: string, engine: "argos" | "hachimi"): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (engine === "hachimi") job.translationEngine = engine;
    else delete job.translationEngine;
    this.commit();
  }

  setBlurRegions(jobId: string, regions: readonly BlurRegion[] | null): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (regions === null || regions.length === 0) delete job.blurRegions;
    else if (isBlurRegionList(regions)) {
      job.blurRegions = regions.map((region) => ({ ...region }));
      delete job.blurAuto;
    } else throw new Error("Invalid blur regions");
    this.commit();
  }

  setSeparateBackground(jobId: string, separate: boolean): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (separate) job.separateBackground = true;
    else delete job.separateBackground;
    this.commit();
  }

  /** Thuật ngữ & ngữ cảnh of one video (Issue #903); null removes it. */
  setGlossary(jobId: string, glossary: JobGlossary | null): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (glossary === null) delete job.glossary;
    else if (isJobGlossary(glossary)) job.glossary = glossary;
    else throw new Error("Invalid glossary");
    this.commit();
  }

  /** Tối ưu hậu kỳ tự động for one video; "off" removes it. */
  /** An agent's voice choice for one video (Issue #1146); nulls follow the profile. */
  setJobVoice(jobId: string, service: "vibi" | "elevenlabs" | "built_in" | null, key: number | null): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (key !== null && !isVoiceKey(key)) throw new Error("Invalid voice key");
    if (service) job.voiceService = service;
    else delete job.voiceService;
    if (key !== null) job.voiceKey = key;
    else delete job.voiceKey;
    this.commit();
  }

  setMastering(jobId: string, level: string): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (level === "off") delete job.mastering;
    else if (isMasteringLevel(level)) job.mastering = level;
    else throw new Error("Invalid mastering level");
    this.commit();
  }

  setMultiVoice(jobId: string, multiVoice: boolean): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (multiVoice) job.multiVoice = true;
    else {
      delete job.multiVoice;
      delete job.speakerVoices;
    }
    this.commit();
  }

  /** Voices per detected speaker for a queued revision; turns multi-voice on. */
  setSpeakerVoices(jobId: string, voices: Record<string, string>): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (!isSpeakerVoices(voices)) throw new Error("Invalid speaker voices");
    job.multiVoice = true;
    job.speakerVoices = { ...voices };
    this.commit();
  }

  /** Automatic caption blur replaces any manual regions, and vice versa. */
  setBlurAuto(jobId: string, auto: boolean): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    if (auto) {
      job.blurAuto = true;
      delete job.blurRegions;
    } else delete job.blurAuto;
    this.commit();
  }

  /** Use the same blur regions for every job still waiting; returns how many changed. */
  setBlurRegionsForQueued(regions: readonly BlurRegion[] | null): number {
    if (regions !== null && regions.length > 0 && !isBlurRegionList(regions)) throw new Error("Invalid blur regions");
    let changed = 0;
    for (const job of this.snapshot.jobs) {
      if (job.status.state !== "QUEUED") continue;
      if (regions === null || regions.length === 0) delete job.blurRegions;
      else {
        job.blurRegions = regions.map((region) => ({ ...region }));
        delete job.blurAuto;
      }
      changed += 1;
    }
    if (changed) this.commit();
    return changed;
  }

  setSubtitleBox(jobId: string, subtitleBox: boolean): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    job.subtitleBox = subtitleBox;
    this.commit();
  }

  setBurnIn(jobId: string, burnIn: boolean): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Options can only change before processing");
    job.burnIn = burnIn;
    this.commit();
  }

  setDubbing(jobId: string, options: DubbingOptions): void {
    const job = this.requireJob(jobId);
    if (job.status.state !== "QUEUED") throw new Error("Requeue the job before changing its voice");
    if (!isDubbingOptions(options)) throw new Error("Invalid dubbing options");
    job.dubbing = { ...options };
    this.commit();
  }

  removeJob(jobId: string): void {
    this.requireJob(jobId);
    this.snapshot.jobs = this.snapshot.jobs.filter((job) => job.id !== jobId);
    if (this.snapshot.selected_job_id === jobId) {
      this.snapshot.selected_job_id = this.snapshot.jobs[0]?.id ?? null;
    }
    this.commit();
  }

  private requireJob(jobId: string): QueueJob {
    const job = this.snapshot.jobs.find((candidate) => candidate.id === jobId);
    if (!job) throw new Error(`Unknown job: ${jobId}`);
    return job;
  }

  private allocateId(): string {
    for (let attempt = 0; attempt < 5; attempt += 1) {
      const id = this.idFactory();
      if (typeof id !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$/.test(id)) throw new Error("Invalid generated job ID");
      if (!this.snapshot.jobs.some((job) => job.id === id)) return id;
    }
    throw new Error("Could not allocate an independent job ID");
  }

  private commit(): void {
    const serialized = serializeQueueSnapshot(this.snapshot);
    this.storage.write(serialized);
    const published = cloneSnapshot(this.snapshot);
    for (const listener of this.listeners) listener(published);
  }
}

export class MemorySnapshotStorage implements SnapshotStorage {
  private value: string | null;

  constructor(value: string | null = null) {
    this.value = value;
  }

  read(): string | null {
    return this.value;
  }

  write(serialized: string): void {
    this.value = serialized;
  }
}
