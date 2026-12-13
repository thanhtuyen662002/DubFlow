import { readProduct, WORDS_PER_SECOND, writeScripts, type Photo } from "./ai.ts";
import { LAYOUT, type PriceDisplay } from "./layout.ts";
import {
  addMedia, buildRequest, CENTER, fileName, focusKey, formatFeatures, isImage, isTemplate, MAX_VARIANTS, MAX_VISUALS, moveItem,
  parseBackgroundMemory, parseBackgrounds, parseFeatures, parseRecentRuns, parseRuns, parseStatus, photosToRead, readForm, RECENT_RUNS_KEY,
  rememberRun, runRow, TEMPLATES, toBase64,
  videoMedia, type BackgroundMemory, type Focus, type LibraryBackground, type MediaItem, type ProductStatus, type Template,
} from "./model.ts";
import {
  AFFILIATE_LINK_HOSTS, allowedUrl, createProjectSync, parseProject, parseProjectList, pathKey, PLATFORMS, PRODUCT_LINK_HOSTS, projectLabel,
  sameDir, stableJson, type PageState, type ProjectSummary, type SyncState,
} from "./project.ts";
import {
  badge, badgeTitle, blockedBy, CONFIRM_RENDER, CONFIRM_USE, matchesOf, parseMatchStatus, progressText, referencePath, referencesOf,
  type FootageMatch, type MatchRequest, type RenderRequest,
} from "./match.ts";
import type { PreviewState } from "./preview.ts";
import {
  backgroundFit, backgroundHint, backgroundItems, captionAt, createImages, mountPreviewCard, PREVIEW_SIDE, templateNote, THUMB_SIDE, wireTemplates,
} from "./look.ts";
import { KEY_CLEARED, type SessionKey } from "../seo/view.ts";
import { isKeyError, isProvider, keyHint, PROVIDER_IDS, PROVIDERS } from "../ai/provider.ts";
import { parseVoiceCatalog, voiceOptionGroups } from "../voices/model.ts";
import { loadChoice as loadVibiChoice, toolVoice } from "../vibi/model.ts";
import { confirmDialog } from "../../shell/confirm.ts";
import { confirmDeleteProject, deleteProjectButton } from "../../shell/project_delete.ts";
import { closeDrawerOutside } from "../../shell/drawer.ts";
import { mountPlayerBar } from "../media/player_bar.ts";
import { exportGate, isLevel, levelText, masteringNote, masteringOf } from "../mastering/model.ts";
import { openReviewPanel } from "../mastering/review_panel.ts";
import { COVER_STORAGE_KEY, storedCoverStyle, type CoverStyle } from "../edit/cover.ts";
import { cleanHint, cleanRequest, isCleanMode, type CleanMode } from "./clean.ts";
import {
  audioRequest, clipSoundOptions, ctaRequest, ctaText, DEFAULT_ACCENT, DEFAULT_PANEL, isCtaPosition, lookNotes, lookOf, lookRequest,
  soundHint, type CtaChoice, type Look,
} from "./sound_look.ts";
import { hubValues, mergeReviews, mergeSource, otherShopeePage, savedReviews, type HubFields, type PageFields, type PageKey } from "../affiliate/model.ts";
import { mountAffiliateHub } from "../affiliate/view.ts";
import { mountPostPackage } from "./post_view.ts";
import {
  DEFAULT_SUBTITLES, showSubtitleControls, spokenScript, subtitleControlsHtml, subtitleRequest, wireSubtitleControls, type SubtitleOptions,
} from "./subtitles.ts";

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;
type Script = { text: string; use: boolean };
/** A finished product video the editor can open. */
export type ProductVideo = { outputPath: string; displayName: string; review?: { outputDir: string; video: number } };

const $ = <T extends HTMLElement>(selector: string): T => {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`Missing ${selector}`);
  return node;
};

function apiError(error: unknown, name: string): string {
  const message = String(error);
  return isKeyError(message) ? `Khóa API không hợp lệ. Nhập lại khóa ${name}.` : `${name} chưa làm được: ${message.slice(0, 200)}`;
}

const SENT = "văn bản và ảnh sản phẩm bạn đưa vào";
export const MEMORY_KEY = "dubflow.product.backgrounds.v1";
const TICK_MS = 200;

export function readMemory(): BackgroundMemory {
  try {
    return parseBackgroundMemory(window.localStorage.getItem(MEMORY_KEY));
  } catch {
    return parseBackgroundMemory(null);
  }
}

export function saveMemory(memory: BackgroundMemory): void {
  try {
    window.localStorage.setItem(MEMORY_KEY, JSON.stringify(memory));
  } catch {
    // Remembering the choice is a convenience only.
  }
}

/**
 * The "Video bán hàng" page: pasted text and/or photos → product facts →
 * scripts → videos (ADR-0041). Finished videos play in the page and open in
 * the editor (Issue #426), including those of earlier runs.
 */
export function mountProductStudio(invoke: Invoke, apiKey: SessionKey, settings: {
  outputRoot(): string | null; cpuOnly(): boolean;
  /** Folders whose "DubFlow Output" may hold earlier runs. */
  roots(): string[];
  /** A URL the in-page player can stream a local video from, or null. */
  mediaUrl(path: string): Promise<string | null>;
  /** Open a finished product video in the editor. */
  edit(video: ProductVideo): void;
  /** "Chọn từ Hàng đợi": the page asks the app to open the picker. */
  fromQueue?(): void;
  /** Moves of the app window (Nguồn sản phẩm keeps its page over its box). */
  onWindowMoved?(listener: () => void): void;
  /** "Tìm trên Khám phá" (Nguồn sản phẩm, 1688 / Taobao): go to Khám phá and search this text. */
  search?(text: string): void;
}): {
  show(): void; addClips(paths: readonly string[]): number;
  /** The project open now ("Gắn vào SKU đang mở" in Khám phá), or null. */
  projectTarget(): { dir: string; label: string } | null;
  /** A finished Khám phá download joins `dir`'s `footage\` (#1112); resolves to its path there. */
  importFootage(dir: string, path: string, pageUrl: string): Promise<string>;
  /** An agent's match check request (MCP verify_product_match, through the inbox): started with this page's AI. */
  agentMatch(request: MatchRequest): Promise<{ state: "STARTED" | "REJECTED" | "FAILED"; message: string }>;
  /** An agent's render with Tối ưu hậu kỳ (MCP create_product_video, through the inbox): run with this page's vision AI. */
  agentRender(request: RenderRequest): Promise<{ state: "STARTED" | "REJECTED" | "FAILED"; message: string; run?: string }>;
  /** #1303: an agent's Nguồn sản phẩm requests (open a page, scan the page shown, what is shown); answers for inbox_report. */
  agentHubOpen(url: string): Promise<Record<string, unknown>>;
  agentHubScan(): Promise<Record<string, unknown>>;
  agentHubState(): Promise<Record<string, unknown>>;
} {
  let media: MediaItem[] = [];
  let scripts: Script[] = [];
  let music: string | null = null;
  let template: Template = "ban-tin";
  let library: LibraryBackground[] = [];
  let libraryLoaded = false;
  const memory = readMemory();
  let polling = 0;
  let running = "";
  let pendingKeyAction: (() => void) | null = null;
  const images = createImages(invoke);
  let runs: ReturnType<typeof parseRuns> = [];
  let runsToken = 0;
  /** The list's open row: "" for "Tạo video mới", else a run's folder; `playing` is the video shown. */
  let current = "";
  let playing = "";
  const posters = new Map<string, string | null>();
  const keyRow = $("#product-key-row");
  const keyInput = $<HTMLInputElement>("#product-key");
  const providerSelect = $<HTMLSelectElement>("#product-provider");
  const source = $<HTMLTextAreaElement>("#product-source");
  const field = (id: string) => $<HTMLInputElement | HTMLTextAreaElement>(id);
  const voiceSelect = $<HTMLSelectElement>("#product-voice");
  const masteringSelect = $<HTMLSelectElement>("#product-mastering");
  const showMastering = () => {
    const level = isLevel(masteringSelect.value) ? masteringSelect.value : "off";
    $("#product-mastering-hint").textContent = levelText("product", level)
      + (level !== "off" ? " Sau khi tạo, bấm “Duyệt cảnh” để xem và sửa cảnh từng câu." : "");
  };
  masteringSelect.addEventListener("change", showMastering);
  showMastering();
  // "Làm sạch hình" (#1110): the mode, and a "Che chữ" toggle on each photo while it is on
  const cleanSelect = $<HTMLSelectElement>("#product-clean");
  const cleanMode = (): CleanMode => (isCleanMode(cleanSelect.value) ? cleanSelect.value : "off");
  /** The profile's cover style (Che in Chỉnh sửa), edge stretch unless changed. */
  const coverStyle = (): CoverStyle => {
    try {
      return storedCoverStyle(window.localStorage.getItem(COVER_STORAGE_KEY));
    } catch {
      return storedCoverStyle(null);
    }
  };
  const showClean = () => {
    $("#product-clean-hint").textContent = cleanHint(cleanMode(), template, coverStyle());
  };
  // Âm thanh, màu Bản tin, nhãn CTA (#1113): each off by default, which renders exactly as before
  const duckingBox = $<HTMLInputElement>("#product-ducking");
  const clipSound = $<HTMLInputElement>("#product-clip-sound");
  const panelInput = $<HTMLInputElement>("#product-panel-color");
  const accentInput = $<HTMLInputElement>("#product-accent-color");
  const ctaBox = $<HTMLInputElement>("#product-cta");
  const ctaInput = $<HTMLInputElement>("#product-cta-text");
  const ctaSelect = $<HTMLSelectElement>("#product-cta-position");
  /** Bản tin's colours as the render uses them (null: its own). */
  const look = (): Look | null => lookOf(panelInput.value, accentInput.value);
  const ctaChoice = (): CtaChoice => ({ enabled: ctaBox.checked, text: ctaInput.value, position: isCtaPosition(ctaSelect.value) ? ctaSelect.value : "bottom" });
  // #1168: "Hiển thị giá", Toàn màn hình's "Vùng an toàn 9:16" (on for a new page) and the preview's covered-area guide
  const priceSelect = $<HTMLSelectElement>("#product-price-display");
  const safeBox = $<HTMLInputElement>("#product-safe-area");
  const guideBox = $<HTMLInputElement>("#product-preview-guide");
  const priceDisplay = (): PriceDisplay => (priceSelect.value === "ending" || priceSelect.value === "hidden" ? priceSelect.value : "always");
  function showSafe(): void {
    $("#product-safe-block").hidden = template !== "toan-man-hinh";
  }
  // Hiệu ứng phụ đề (#1141): the classic captions by default, which render exactly as before
  $("#product-subtitles").innerHTML = subtitleControlsHtml("product-subtitle");
  // a new page's animated captions get "Nền tối mờ sau chữ" (#1168); the classic ones ignore it
  let subtitles: SubtitleOptions = { ...DEFAULT_SUBTITLES, backdrop: true };
  function showSubtitles(): void {
    showSubtitleControls("product-subtitle", subtitles, template, look()?.panel ?? DEFAULT_PANEL);
  }
  function showSound(): void {
    $("#product-clip-sound-value").textContent = `${clipSound.value}%`;
    $("#product-ducking-row").hidden = !music;
    $("#product-sound-hint").textContent = soundHint(Boolean(music), duckingBox.checked, Number(clipSound.value), media, template);
  }
  function showLook(): void {
    $("#product-colors-block").hidden = template !== "ban-tin";
    const chosen = look();
    $("#product-colors-hint").textContent = lookNotes(chosen).join(" ")
      || (chosen ? "Chữ đọc rõ trên màu nền đã chọn." : "Màu mặc định của mẫu Bản tin.");
    $("#product-colors-reset").hidden = !chosen;
    showSubtitles();
  }
  function showCta(): void {
    const choice = ctaChoice();
    ctaInput.hidden = ctaSelect.hidden = !choice.enabled;
    $("#product-cta-hint").textContent = !choice.enabled ? ""
      : !ctaText(choice.text) ? "Nhập chữ cho nhãn (tối đa 80 ký tự); để trống thì video không có nhãn."
        : choice.position === "end" ? "Nhãn hiện giữa khung hình trong 3 giây cuối video." : "Nhãn hiện ở góc dưới khung hình suốt video.";
  }
  const player = $<HTMLVideoElement>("#product-player");
  mountPlayerBar(player, player.parentElement as HTMLElement);
  let playStarted = performance.now();

  // ---- SKU project (ADR-0065): the page kept in product.json --------------

  const platformSelect = $<HTMLSelectElement>("#product-platform");
  const projectSelect = $<HTMLSelectElement>("#product-project-select");
  /** Where photos and clips added since the last save came from ("queue" from Hàng đợi), by lower-case path. */
  const origins = new Map<string, string>();
  let projects: ProjectSummary[] = [];
  /** True while a project's fields are put on the page, so that is not saved back as an edit. */
  let applying = false;
  /** A project's voice, until the voice list has loaded. */
  let pendingVoice = "";
  let restored = false;
  /** The open project's match checks by lower-case path, from the project the host last wrote (#1109). */
  let checks = new Map<string, FootageMatch>();
  let checked: unknown = null;
  /** The check being followed (its status is polled), and whether one was started or seen running. */
  let matchTimer = 0;
  let watching = false;
  const sync = createProjectSync({
    invoke, read: readPage, apply: applyPage, root: () => settings.outputRoot(), origins,
    state: showSync,
    opened: (dir) => {
      renderProjectBar();
      void loadProjects();
      showChecks(dir ? sync.project() : null);
      if (dir) void followMatch(dir);
    },
  });

  /** The page changed: the open project (or a new one, once there is something to keep) is saved shortly. */
  function touched(): void {
    if (!applying) sync.changed();
  }

  function showSync(state: SyncState): void {
    const node = $("#product-project-state");
    node.textContent = state.text;
    node.dataset.kind = state.kind;
  }

  // Product photos need a provider that reads images.
  providerSelect.replaceChildren(...PROVIDER_IDS.filter((id) => PROVIDERS[id].vision).map((id) => {
    const option = document.createElement("option");
    option.value = id;
    option.textContent = PROVIDERS[id].label;
    return option;
  }));
  function showProvider(): void {
    const { name, placeholder } = PROVIDERS[apiKey.provider()];
    providerSelect.value = apiKey.provider();
    keyRow.querySelector(".hint")!.textContent = keyHint(apiKey.provider(), SENT);
    keyInput.placeholder = placeholder;
    keyInput.setAttribute("aria-label", `Khóa API ${name}`);
  }
  showProvider();
  providerSelect.addEventListener("change", () => {
    if (isProvider(providerSelect.value)) apiKey.setProvider(providerSelect.value);
    showProvider();
    if (apiKey.read()) keyRow.hidden = true;
  });

  /** The image now if it is loaded, else null and a preview refresh once it is. */
  function previewImage(path: string): string | null {
    return images.now(path, PREVIEW_SIDE, () => updatePreview());
  }

  // ---- Photos and clips --------------------------------------------------

  let dragged = -1;

  function renderPhotos(): void {
    const list = $("#product-photos");
    list.replaceChildren(...media.map((item, index) => {
      const row = document.createElement("li");
      row.className = "product-thumb";
      row.classList.toggle("off", !item.video);
      row.title = item.path;
      row.draggable = true;
      row.addEventListener("dragstart", (event) => {
        dragged = index;
        event.dataTransfer?.setData("text/plain", String(index));
        row.classList.add("dragging");
      });
      row.addEventListener("dragend", () => row.classList.remove("dragging"));
      row.addEventListener("dragover", (event) => event.preventDefault());
      row.addEventListener("drop", (event) => {
        event.preventDefault();
        if (dragged >= 0 && dragged !== index) move(dragged, index);
        dragged = -1;
      });
      const image = document.createElement("img");
      image.alt = "";
      image.draggable = false;
      void images.url(item.path, THUMB_SIDE).then((url) => {
        if (url) image.src = url;
      });
      row.append(image);
      if (!isImage(item.path)) {
        const clip = document.createElement("span");
        clip.className = "product-clip";
        clip.textContent = "Clip";
        row.append(clip);
      }
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "product-remove";
      remove.setAttribute("aria-label", `Bỏ ${fileName(item.path)}`);
      remove.textContent = "×";
      remove.addEventListener("click", () => {
        media = media.filter((other) => other !== item);
        renderPhotos();
      });
      const check = checks.get(pathKey(item.path));
      const label = badge(check, references().length > 0);
      if (label && check) {
        const tag = document.createElement("span");
        tag.className = "product-match";
        tag.dataset.kind = label.kind;
        tag.textContent = label.text;
        tag.title = badgeTitle(check);
        row.append(tag);
      }
      if (!isImage(item.path) && template !== "chi-chu") {
        // "Tiếng gốc của clip" for this clip only (#1113)
        const sound = document.createElement("select");
        sound.className = "product-clip-sfx";
        sound.title = "Tiếng gốc của clip này trong video (tối đa 30%)";
        sound.setAttribute("aria-label", `Tiếng gốc của ${fileName(item.path)}`);
        for (const option of clipSoundOptions(item.sfx)) sound.append(new Option(option.label, option.value));
        sound.value = typeof item.sfx === "number" ? String(Math.round(item.sfx * 100)) : "";
        sound.addEventListener("change", () => {
          item.sfx = sound.value === "" ? null : Number(sound.value) / 100;
          showSound();
          touched();
        });
        row.append(sound);
      }
      if (isImage(item.path) && cleanMode() !== "off") {
        const toggle = document.createElement("label");
        toggle.className = "product-clean-photo";
        toggle.title = "Che chữ và logo trên ảnh này khi dựng video (Làm sạch hình)";
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = item.clean === true;
        box.addEventListener("change", () => {
          item.clean = box.checked;
          touched();
        });
        toggle.append(box, "Che chữ");
        row.append(toggle);
      }
      const use = document.createElement("label");
      use.className = "product-use";
      use.title = "Bỏ chọn để ảnh chỉ dùng cho AI đọc, không đưa vào video";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = item.video;
      box.addEventListener("change", () => {
        // A clip the AI found to be another product goes back into the video only with the user's explicit confirmation.
        if (box.checked && check && check.status === "MISMATCH" && !check.override) {
          box.checked = false;
          void confirmUse(item, check);
          return;
        }
        item.video = box.checked;
        renderPhotos();
      });
      use.append(box, "Video");
      const order = document.createElement("span");
      order.className = "product-order";
      for (const [label, step, text] of [["Lên trước", -1, "‹"], ["Ra sau", 1, "›"]] as const) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = text;
        button.setAttribute("aria-label", `${label}: ${fileName(item.path)}`);
        button.disabled = index + step < 0 || index + step >= media.length;
        button.addEventListener("click", () => move(index, index + step));
        order.append(button);
      }
      row.append(remove, use, order);
      return row;
    }));
    updateReadButton();
    updateMatchButton();
    showSound();
    updatePreview();
    touched();
  }

  function move(from: number, to: number): void {
    media = moveItem(media, from, to);
    renderPhotos();
  }

  function updateReadButton(): void {
    const text = source.value.trim();
    const photos = photosToRead(media).length;
    $<HTMLButtonElement>("#product-read").disabled = !text && !photos;
    const words = text ? text.split(/\s+/).length : 0;
    $("#product-source-count").textContent = [
      words ? `${words} chữ` : "Chưa có văn bản",
      photos ? `${photos} ảnh cho AI đọc` : "",
    ].filter(Boolean).join(" · ");
  }

  // ---- SKU match gate (#1109): reference photos and the AI's check ---------

  function references() {
    return referencesOf(checked);
  }

  /** The reference photos and checks as the host last wrote them; the photo labels follow. */
  function showChecks(project: unknown): void {
    checked = project;
    checks = matchesOf(project);
    renderReferences();
    const was = applying;
    applying = true;
    try {
      renderPhotos();
    } finally {
      applying = was;
    }
  }

  async function readProject(dir: string): Promise<Record<string, unknown> | null> {
    try {
      return parseProject(await invoke<unknown>("product_project_read", { dir }))?.project ?? null;
    } catch {
      return null;
    }
  }

  /** A project the host just wrote (reference photos, a confirmation): the page's base and its labels. */
  function took(value: unknown): void {
    const found = parseProject(value);
    if (!found || !sameDir(found.dir, sync.dir())) return;
    sync.took(found.project);
    showChecks(found.project);
  }

  function matchState(text: string): void {
    $("#product-match-state").textContent = text;
  }

  /**
   * Footage the host just put in the open project (`footage\`, #1112): the page shows it. It is already saved, so this
   * is not an edit; the item keeps the origin and page the host recorded.
   */
  function tookFootage(reply: unknown, paths: readonly string[]): number {
    const found = parseProject(reply);
    if (!found || !sameDir(found.dir, sync.dir())) return 0;
    took(reply);
    const before = media.length;
    const was = applying;
    applying = true;
    try {
      media = addMedia(media, [...paths], MAX_VISUALS);
      renderPhotos();
    } finally {
      applying = was;
    }
    return media.length - before;
  }

  function updateMatchButton(): void {
    $<HTMLButtonElement>("#product-match-check").disabled = !sync.dir() || !references().length || !media.length || watching;
  }

  function renderReferences(): void {
    const dir = sync.dir();
    const found = references();
    $("#product-references").replaceChildren(...found.map((reference, index) => {
      const row = document.createElement("li");
      row.className = "product-thumb product-reference";
      const path = referencePath(dir, reference.file);
      row.title = path;
      const image = document.createElement("img");
      image.alt = `Ảnh mẫu ${index + 1}`;
      image.draggable = false;
      void images.url(path, THUMB_SIDE).then((url) => {
        if (url) image.src = url;
      });
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "product-remove";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Bỏ ảnh mẫu ${index + 1}`);
      remove.addEventListener("click", () => void removeReference(reference.file));
      row.append(image, remove);
      return row;
    }));
    $("#product-references-empty").hidden = found.length > 0;
    updateMatchButton();
  }

  async function addReferences(): Promise<void> {
    await sync.flush();
    const dir = sync.dir();
    if (!dir) {
      matchState("Hãy nhập tên sản phẩm hoặc mã SKU trước để tạo dự án, rồi thêm ảnh mẫu.");
      return;
    }
    try {
      const paths = await invoke<string[]>("pick_product_files", { kind: "images" });
      if (!paths.length) return;
      took(await invoke<unknown>("product_reference_add", { dir, paths: paths.slice(0, 10) }));
      matchState("Đã thêm ảnh mẫu. Bấm “Kiểm định khớp mẫu” để AI so từng ảnh/clip với ảnh mẫu.");
    } catch (error) {
      matchState(String(error).slice(0, 300));
    }
  }

  async function removeReference(file: string): Promise<void> {
    const dir = sync.dir();
    if (!dir) return;
    try {
      await sync.flush();
      took(await invoke<unknown>("product_reference_remove", { dir, file }));
      matchState("Đã bỏ ảnh mẫu. Ảnh mẫu đã đổi nên các ảnh/clip cần kiểm định lại.");
    } catch (error) {
      matchState(String(error).slice(0, 300));
    }
  }

  /** A clip the AI found to be another product, ticked again: only with the user's explicit confirmation. */
  async function confirmUse(item: MediaItem, check: FootageMatch): Promise<void> {
    const yes = await confirmDialog({
      title: "Clip này không khớp mẫu SKU",
      message: `${check.reason || "AI thấy đây không phải đúng sản phẩm."} Chỉ dùng lại khi bạn đã tự xem kỹ clip là đúng sản phẩm, đúng màu và phiên bản.`,
      confirmLabel: CONFIRM_USE, cancelLabel: "Không dùng", initialFocus: "cancel",
    });
    const dir = sync.dir();
    if (!yes || !dir) return;
    try {
      await sync.flush();
      took(await invoke<unknown>("product_match_override", { dir, footageId: check.id, confirmed: true }));
      const kept = media.find((other) => pathKey(other.path) === pathKey(item.path));
      if (kept) kept.video = true;
      renderPhotos();
    } catch (error) {
      matchState(String(error).slice(0, 300));
    }
  }

  /** Starts the check of `dir` with this page's AI (its saved key goes to the check, never through the page). */
  async function startCheck(dir: string, only: string[] | null, requestId: string | null): Promise<void> {
    const provider = apiKey.provider();
    const options = apiKey.options(provider);
    await invoke("product_match_check", { dir, ai: { provider, model: options.model ?? null, baseUrl: options.baseUrl ?? null }, only, requestId });
    if (sameDir(dir, sync.dir())) {
      watching = true;
      void followMatch(dir);
    }
  }

  async function checkNow(): Promise<void> {
    await sync.flush();
    const dir = sync.dir();
    if (!dir) return;
    matchState(`${PROVIDERS[apiKey.provider()].name} đang kiểm định khớp mẫu…`);
    try {
      await startCheck(dir, null, null);
    } catch (error) {
      matchState(String(error).slice(0, 300));
    }
  }

  /** The open project's check (running, or the last one) until it ends; then its results show on the page. */
  async function followMatch(dir: string): Promise<void> {
    window.clearInterval(matchTimer);
    matchTimer = 0;
    const tick = async (): Promise<void> => {
      if (!sameDir(dir, sync.dir())) {
        window.clearInterval(matchTimer);
        matchTimer = 0;
        watching = false;
        $("#product-match-cancel").hidden = true;
        return;
      }
      let progress;
      try {
        progress = parseMatchStatus(await invoke<unknown>("product_match_status", { dir }));
      } catch {
        return;
      }
      $("#product-match-cancel").hidden = progress.state !== "RUNNING";
      if (progress.state === "RUNNING") {
        watching = true;
        matchState(progressText(progress));
        if (!matchTimer) matchTimer = window.setInterval(() => void tick(), 1500);
        updateMatchButton();
        return;
      }
      const ended = watching;
      window.clearInterval(matchTimer);
      matchTimer = 0;
      watching = false;
      updateMatchButton();
      if (progress.state !== "NONE") matchState(progress.message);
      if (progress.errorCode === "KEY") keyRow.hidden = false;
      if (ended) {
        // a MISMATCH was unticked by the check: the page takes the project's new state
        const fresh = await readProject(dir);
        if (fresh && sameDir(dir, sync.dir())) {
          showChecks(fresh);
          await sync.refresh("Đã cập nhật kết quả kiểm định khớp mẫu.");
        }
      }
    };
    await tick();
  }

  // ---- Scripts ----------------------------------------------------------

  function renderScripts(): void {
    const list = $("#product-scripts");
    list.replaceChildren(...scripts.map((script, index) => {
      const item = document.createElement("li");
      item.className = "product-script";
      const head = document.createElement("div");
      head.className = "product-script-head";
      const use = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = script.use;
      box.addEventListener("change", () => {
        script.use = box.checked;
        updateRenderButton();
        updatePreview();
        touched();
      });
      use.append(box, ` Kịch bản ${index + 1}`);
      const count = document.createElement("span");
      count.className = "hint";
      const words = () => { count.textContent = `${script.text.split(/\s+/).filter(Boolean).length} chữ`; };
      words();
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "link";
      remove.textContent = "Xóa";
      remove.addEventListener("click", () => {
        scripts.splice(index, 1);
        renderScripts();
      });
      head.append(use, count, remove);
      const text = document.createElement("textarea");
      text.rows = 5;
      text.value = script.text;
      text.setAttribute("aria-label", `Kịch bản ${index + 1}`);
      text.addEventListener("input", () => {
        script.text = text.value;
        words();
        updatePreview();
        touched();
      });
      item.append(head, text);
      return item;
    }));
    $("#product-scripts-empty").hidden = scripts.length > 0;
    updateRenderButton();
    updatePreview();
    touched();
  }

  function updateRenderButton(): void {
    const chosen = scripts.filter((script) => script.use && script.text.trim()).length;
    $("#product-render").textContent = chosen > 1 ? `Tạo ${chosen} video` : "Tạo video";
  }

  function info() {
    return readForm({
      name: field("#product-name").value, price: field("#product-price").value, features: field("#product-features").value,
      audience: field("#product-audience").value, notes: field("#product-notes").value,
    });
  }

  /** Run `action` now if the session has a key, else after the user enters one. */
  function withKey(action: (key: string) => Promise<void>): void {
    const key = apiKey.read();
    if (key) {
      void action(key);
      return;
    }
    pendingKeyAction = () => void action(apiKey.read());
    keyRow.hidden = false;
    keyInput.focus();
  }

  async function readSource(key: string): Promise<void> {
    const state = $("#product-read-state");
    const button = $<HTMLButtonElement>("#product-read");
    button.disabled = true;
    const provider = apiKey.provider();
    const { name, company } = PROVIDERS[provider];
    const text = source.value;
    const paths = photosToRead(media);
    const what = text.trim() && paths.length ? "văn bản và ảnh" : text.trim() ? "văn bản" : "ảnh";
    state.textContent = `${name} đang đọc ${what}…`;
    try {
      const photos: Photo[] = [];
      for (const path of paths) {
        const bytes = await invoke<ArrayBuffer>("product_image", { path });
        photos.push({ mediaType: "image/jpeg", data: toBase64(new Uint8Array(bytes)) });
      }
      const product = await readProduct(provider, key, { text, photos });
      field("#product-name").value = product.name;
      field("#product-price").value = product.price;
      field("#product-features").value = formatFeatures(product.features);
      field("#product-audience").value = product.audience;
      field("#product-notes").value = product.notes;
      state.textContent = `Đã điền thông tin (${what} đã gửi tới ${company}). Hãy kiểm tra và sửa lại cho đúng.`;
      updatePreview();
      touched();
    } catch (error) {
      state.textContent = apiError(error, name);
      if (isKeyError(error)) keyRow.hidden = false;
    } finally {
      updateReadButton();
    }
  }

  async function write(key: string): Promise<void> {
    const state = $("#product-write-state");
    const product = info();
    if (!product.name && !product.features.length) {
      state.textContent = "Hãy nhập tên sản phẩm hoặc vài điểm nổi bật trước.";
      return;
    }
    const button = $<HTMLButtonElement>("#product-write");
    button.disabled = true;
    const provider = apiKey.provider();
    const { name } = PROVIDERS[provider];
    state.textContent = `${name} đang viết kịch bản…`;
    try {
      const written = await writeScripts(provider, key, product, {
        // #1160: buyers' reviews saved from a Shopee page ("Mô tả sản phẩm"), as material for the scripts.
        reviews: savedReviews(source.value),
        count: Number($<HTMLSelectElement>("#product-count").value),
        seconds: Number($<HTMLSelectElement>("#product-seconds").value),
        speed: Number($<HTMLSelectElement>("#product-speed").value),
        tone: $<HTMLSelectElement>("#product-tone").value,
      });
      scripts = [...scripts.filter((script) => script.text.trim()), ...written.map((text) => ({ text, use: true }))].slice(-MAX_VARIANTS * 2);
      renderScripts();
      state.textContent = `Đã viết ${written.length} kịch bản. Hãy đọc lại và sửa trước khi tạo video.`;
    } catch (error) {
      state.textContent = apiError(error, name);
      if (isKeyError(error)) keyRow.hidden = false;
    } finally {
      button.disabled = false;
    }
  }

  // ---- Template and background library ----------------------------------

  function selectedBackground(): LibraryBackground | null {
    if (template === "toan-man-hinh") return null;
    const id = memory.choice[template];
    return library.find((entry) => entry.id === id) ?? null;
  }

  function focusOf(entry: LibraryBackground): Focus {
    return memory.focus[focusKey(template, entry.id)] ?? CENTER;
  }

  const templatePicker = wireTemplates($("#product-templates"), (next) => setTemplate(next));

  function renderTemplates(): void {
    templatePicker.render(template);
    const meta = TEMPLATES.find((item) => item.id === template)!;
    $("#product-background-block").hidden = !meta.size;
    $("#product-background-size").textContent = meta.size ? `Cỡ đẹp nhất ${meta.size}` : "";
    $("#product-template-note").textContent = templateNote(template);
    $("#product-photos-hint").textContent = template === "chi-chu"
      ? "Mẫu “Chỉ chữ” không đưa ảnh hay clip vào video; ảnh vẫn giúp AI đọc thông tin."
      : "Lấy clip từ nút “Chọn từ Hàng đợi” dưới danh sách bên trái, hoặc thêm ảnh/clip từ máy. Không bắt buộc. AI đọc tối đa 8 ảnh đầu. Kéo (hoặc bấm ‹ ›) để đổi thứ tự trong video; bỏ chọn “Video” để ảnh chỉ dùng cho AI đọc.";
    renderBackgrounds();
    showLook();
    showSafe();
  }

  function setTemplate(next: Template): void {
    template = next;
    playStarted = performance.now();
    renderTemplates();
    showClean();
    // the clip sound choices show on clips only when the template shows them
    renderPhotos();
  }

  function renderBackgrounds(): void {
    const chosen = selectedBackground();
    $("#product-backgrounds").replaceChildren(...backgroundItems({
      template, library, chosen, images, addId: "product-background",
      choose, remove: (entry) => void removeBackground(entry), add: () => void addBackground(),
    }));
    $("#product-background-hint").textContent = backgroundHint(template, chosen);
    updatePreview();
  }

  function choose(id: string | null): void {
    if (template === "toan-man-hinh") return;
    if (id) memory.choice[template] = id;
    else delete memory.choice[template];
    saveMemory(memory);
    renderBackgrounds();
    touched();
  }

  async function loadLibrary(): Promise<void> {
    try {
      library = parseBackgrounds(await invoke<unknown>("product_backgrounds"));
      libraryLoaded = true;
    } catch (error) {
      $("#product-background-hint").textContent = `Không mở được kho ảnh nền: ${String(error).slice(0, 160)}`;
    }
    renderBackgrounds();
  }

  async function addBackground(): Promise<void> {
    const [picked] = await invoke<string[]>("pick_product_files", { kind: "background" });
    if (!picked) return;
    $("#product-background-hint").textContent = "Đang lưu ảnh nền vào kho…";
    try {
      const added = parseBackgrounds([await invoke<unknown>("product_background_add", { path: picked })])[0];
      await loadLibrary();
      if (added) choose(added.id);
    } catch (error) {
      $("#product-background-hint").textContent = String(error).slice(0, 200);
    }
  }

  async function removeBackground(entry: LibraryBackground): Promise<void> {
    const confirmed = await confirmDialog({
      title: "Xóa ảnh nền?",
      message: `“${entry.name || "Ảnh nền"}” sẽ bị xóa khỏi kho ảnh nền của DubFlow. Ảnh gốc trên máy bạn vẫn còn.`,
      confirmLabel: "Xóa ảnh nền", danger: true,
    });
    if (!confirmed) return;
    try {
      await invoke("product_background_delete", { id: entry.id });
      for (const item of TEMPLATES) {
        if (memory.choice[item.id] === entry.id) delete memory.choice[item.id];
        delete memory.focus[focusKey(item.id, entry.id)];
      }
      saveMemory(memory);
      await loadLibrary();
    } catch (error) {
      $("#product-background-hint").textContent = String(error).slice(0, 200);
    }
  }

  // ---- Live preview -----------------------------------------------------

  function selectedScript(): string {
    return scripts.find((script) => script.use && script.text.trim())?.text ?? "";
  }

  /** About how long the first chosen script reads, else the chosen length. */
  function totalMs(): number {
    const words = spokenScript(selectedScript()).split(/\s+/).filter(Boolean).length;
    const speed = Number($<HTMLSelectElement>("#product-speed").value) || 1;
    return words ? Math.round((words / (WORDS_PER_SECOND * speed)) * 1000) + 1000 : Number($<HTMLSelectElement>("#product-seconds").value) * 1000;
  }

  function playTime(total: number): number {
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    return still ? 0 : (performance.now() - playStarted) % total;
  }

  function previewState(): PreviewState {
    const product = info();
    const total = totalMs();
    const time = playTime(total);
    const first = template === "chi-chu" ? undefined : videoMedia(media)[0];
    const chosen = selectedBackground();
    const fit = backgroundFit(template, chosen);
    return {
      template, name: product.name, price: product.price, features: product.features, caption: captionAt(selectedScript(), time, total),
      media: first ? { url: previewImage(first), label: fileName(first) } : null,
      background: chosen && fit ? { url: previewImage(chosen.path), width: chosen.width, height: chosen.height, focus: focusOf(chosen), box: fit.box } : null,
      timeMs: time, totalMs: total,
      look: template === "ban-tin" ? look() : null,
      cta: ctaRequest(ctaChoice()) ?? null,
      subtitles, script: selectedScript(),
      priceDisplay: priceDisplay(), safeArea: safeBox.checked, guide: guideBox.checked,
    };
  }

  const card = mountPreviewCard({
    preview: $("#product-preview"), stage: $("#product-stage"), base: $("#product-stage-base"), card: $("#product-stage-card"),
    caption: $("#product-stage-caption"), fill: $("#product-progress-fill"), time: $("#product-progress-time"),
  }, {
    visible: () => !$("#product-view").hidden && $("#product-player-wrap").hidden,
    state: previewState,
    background: () => {
      const chosen = selectedBackground();
      const fit = backgroundFit(template, chosen);
      return chosen && fit ? { entry: chosen, box: fit.box, focus: focusOf(chosen) } : null;
    },
    focus: (focus, save) => {
      const chosen = selectedBackground();
      if (!chosen) return;
      memory.focus[focusKey(template, chosen.id)] = focus;
      if (save) {
        saveMemory(memory);
        touched();
      }
    },
  });

  function updatePreview(): void {
    card.update();
  }

  // ---- Finished videos: the in-page player and the editor ---------------

  /** Play a finished video where the preview is; "Xem trước mẫu" goes back. */
  async function play(video: ProductVideo): Promise<void> {
    playing = video.outputPath;
    $("#product-player-wrap").hidden = false;
    $("#product-preview-wrap").hidden = true;
    $("#product-player-title").textContent = video.displayName;
    $("#product-player-title").title = video.outputPath;
    $("#product-player-edit").dataset.path = video.outputPath;
    $("#product-player-edit").dataset.name = video.displayName;
    $("#product-player-note").hidden = true;
    player.removeAttribute("src");
    try {
      const url = await settings.mediaUrl(video.outputPath);
      if (url) {
        player.src = url;
        void player.play().catch(() => undefined);
      } else {
        $("#product-player-note").hidden = false;
      }
    } catch {
      $("#product-player-note").hidden = false;
    }
  }

  function closePlayer(): void {
    playing = "";
    player.pause();
    player.removeAttribute("src");
    player.load();
    $("#product-player-wrap").hidden = true;
    $("#product-preview-wrap").hidden = false;
    card.reset();
    card.scale();
    updatePreview();
  }

  function videoActions(video: ProductVideo): HTMLElement[] {
    const watch = document.createElement("button");
    watch.type = "button";
    watch.className = "btn";
    watch.textContent = "Xem";
    watch.addEventListener("click", () => void play(video));
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "btn";
    edit.textContent = "Chỉnh sửa";
    edit.title = "Mở trong trình chỉnh sửa: cắt ghép, chèn, âm thanh, chữ và đổi mẫu";
    edit.addEventListener("click", () => void openEditor(video));
    return [watch, edit];
  }

  /** The editor is where a video is exported for real: a mastered video with unreviewed sentences asks first, and
   * opens only once its review was read and the acceptance saved (fails closed). */
  async function openEditor(video: ProductVideo): Promise<void> {
    const found = video.review;
    if (found) {
      const gate = await exportGate(invoke, found, (count) => confirmDialog({
        title: "Còn câu chưa duyệt cảnh",
        message: `${count} câu có cảnh AI chưa chắc chắn và bạn chưa duyệt. Bạn có thể bấm “Duyệt cảnh” để xem trước. `
          + "Vẫn mở để chỉnh sửa và xuất video với các điểm chưa kiểm chứng?",
        confirmLabel: "Vẫn mở", cancelLabel: "Để tôi duyệt trước",
      }));
      if (!gate.open) {
        if (gate.error) $("#product-render-state").textContent = gate.error;
        return;
      }
    }
    settings.edit(video);
  }

  /** Earlier runs found below the output folders, newest first. */
  async function loadRuns(): Promise<void> {
    const token = ++runsToken;
    try {
      const roots = [...settings.roots(), ...recentRuns()].slice(0, 64);
      const found = parseRuns(await invoke<unknown>("product_runs", { roots }));
      if (token !== runsToken) return;
      runs = found;
    } catch {
      // The list is a convenience; the page works without it.
    }
    if (current && !runs.some((run) => run.dir === current) && current !== running) current = "";
    renderRuns();
  }

  function requestPoster(path: string): void {
    if (posters.has(path)) return;
    posters.set(path, null);
    void invoke<ArrayBuffer>("video_frame", { sourcePath: path, position: 0.15, maxWidth: 320 })
      .then((bytes) => {
        posters.set(path, URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" })));
        renderRuns();
      })
      .catch(() => undefined);
  }

  /** The list on the left, laid out like the queue: one row per run, its videos under the open one. */
  function renderRuns(): void {
    $("#product-runs-empty").hidden = runs.length > 0;
    const fresh = $("#product-new");
    fresh.classList.toggle("selected", !current);
    fresh.setAttribute("aria-pressed", String(!current));
    $("#product-runs").replaceChildren(...runs.map((run) => {
      const row = runRow(run);
      const open = row.dir === current;
      const item = document.createElement("li");
      item.className = `job project-row product-run${open ? " selected" : ""}`;
      item.tabIndex = 0;
      item.setAttribute("role", "button");
      item.setAttribute("aria-current", String(open));
      item.title = row.dir;
      const thumb = document.createElement("span");
      thumb.className = "job-thumb product-run-thumb";
      thumb.style.background = "oklch(0.30 0.03 250)";
      const first = row.videos[0];
      if (first) {
        const poster = posters.get(first.outputPath);
        if (poster) thumb.style.background = `center / cover no-repeat url("${poster}")`;
        else if (poster === undefined) requestPoster(first.outputPath);
        if (first.seconds) {
          const duration = document.createElement("span");
          duration.className = "job-dur";
          duration.textContent = `0:${String(first.seconds).padStart(2, "0")}`;
          if (first.seconds >= 60) duration.textContent = `${Math.floor(first.seconds / 60)}:${String(first.seconds % 60).padStart(2, "0")}`;
          thumb.append(duration);
        }
      }
      const main = document.createElement("span");
      main.className = "job-main";
      const title = document.createElement("span");
      title.className = "job-title";
      title.textContent = row.title;
      const meta = document.createElement("span");
      meta.className = "job-meta";
      const dot = document.createElement("span");
      dot.className = `dot ${row.state === "COMPLETED" ? "ok" : row.state === "RUNNING" ? "run" : row.state === "FAILED" ? "err" : "warn"}`;
      const text = document.createElement("span");
      text.className = `msg${row.state === "FAILED" ? " err" : ""}`;
      text.textContent = row.text;
      meta.append(dot, text);
      if (row.fraction !== null) {
        const pct = document.createElement("span");
        pct.className = "pct";
        pct.textContent = `${Math.floor(row.fraction * 100)}%`;
        meta.append(pct);
      }
      main.append(title, meta);
      if (row.state === "RUNNING") {
        const bar = document.createElement("div");
        bar.className = `bar${row.fraction === null ? " indeterminate" : ""}`;
        const fill = document.createElement("span");
        fill.style.width = row.fraction === null ? "" : `${Math.max(4, Math.round(row.fraction * 100))}%`;
        bar.append(fill);
        main.append(bar);
      }
      // The open run lists its videos (one per script) so each can be watched.
      if (open && row.videos.length > 1) {
        const chips = document.createElement("span");
        chips.className = "product-run-videos";
        for (const video of row.videos) {
          const chip = document.createElement("button");
          chip.type = "button";
          chip.className = "btn chip";
          chip.textContent = `Video ${video.index}`;
          chip.setAttribute("aria-pressed", String(video.outputPath === playing));
          chip.addEventListener("click", (event) => { event.stopPropagation(); void play(video); renderRuns(); });
          chip.addEventListener("keydown", (event) => event.stopPropagation());
          chips.append(chip);
        }
        main.append(chips);
      }
      item.append(thumb, main);
      // A running run is cancelled first, so it has no delete button.
      if (row.state !== "RUNNING") item.append(deleteProjectButton(row.title, () => void removeRun(row.dir, row.title)));
      item.addEventListener("click", () => select(row.dir));
      item.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); select(row.dir); }
      });
      return item;
    }));
  }

  /** Open a run: its first finished video plays where the preview is. "" goes back to a new video. */
  function select(dir: string): void {
    current = dir;
    setListOpen(false);
    const run = runs.find((item) => item.dir === dir);
    const video = run ? runRow(run).videos[0] : undefined;
    if (video) void play(video);
    else if (!$("#product-player-wrap").hidden) closePlayer();
    // An earlier run lists its videos with their review ("Duyệt cảnh") as a new one does.
    if (run?.status && dir !== running) renderResults(run.status, dir);
    else if (!dir && !running) $("#product-results").replaceChildren();
    renderRuns();
  }

  function setListOpen(open: boolean): void {
    $("#product-screen").classList.toggle("list-open", open);
    $("#product-list-toggle").setAttribute("aria-expanded", String(open));
  }

  /** Delete a whole run (every video of it). */
  async function removeRun(dir: string, name: string): Promise<void> {
    if (!await confirmDeleteProject(invoke, "product", dir, name)) return;
    runs = runs.filter((run) => run.dir !== dir);
    if (current === dir) {
      current = "";
      if (!$("#product-player-wrap").hidden) closePlayer();
    }
    renderRuns();
    void loadRuns();
  }

  // ---- Render -------------------------------------------------------------

  function renderResults(status: ProductStatus, outputDir: string): void {
    const list = $("#product-results");
    list.replaceChildren(...status.videos.map((video) => {
      const item = document.createElement("li");
      item.className = video.ok ? "ok" : "failed";
      const label = document.createElement("span");
      label.textContent = video.ok
        ? `Video ${video.index}: xong${video.duration_ms ? ` (${Math.round(video.duration_ms / 1000)} giây)` : ""}`
        : `Video ${video.index}: ${video.message ?? "lỗi"}`;
      item.append(label);
      if (video.ok && video.path) {
        const path = video.path;
        const name = `${runs.find((item) => item.dir === outputDir)?.name || info().name || "Video bán hàng"} · video ${video.index}`;
        const open = document.createElement("button");
        open.type = "button";
        open.className = "btn";
        open.textContent = "Mở";
        open.title = "Mở bằng trình phát của máy";
        open.addEventListener("click", () => void invoke("open_path", { path }).catch(() => undefined));
        const report = masteringOf(video);
        const review = report && !report.fallback ? { outputDir, video: video.index } : undefined;
        item.append(...videoActions({ outputPath: path, displayName: name, review }), open);
        if (report) {
          const note = document.createElement("span");
          note.className = report.fallback ? "product-mastering-note bad" : report.unreviewed ? "product-mastering-note warn" : "product-mastering-note";
          note.textContent = masteringNote(report);
          if (review && status.state !== "RUNNING") {
            const check = document.createElement("button");
            check.type = "button";
            check.className = report.unreviewed ? "btn primary" : "btn";
            check.textContent = "Duyệt cảnh";
            check.title = "Xem cảnh AI chọn cho từng câu, lý do, cảnh thay thế; ghim, loại và render lại";
            check.addEventListener("click", () => void openReviewPanel(invoke, {
              outputDir, video: video.index, videoPath: path, title: name, mediaUrl: settings.mediaUrl, cpuOnly: settings.cpuOnly,
              rerendered: () => follow(outputDir),
            }));
            item.append(check);
          }
          item.append(note);
        }
      }
      return item;
    }));
    if (status.state !== "RUNNING") {
      const folder = document.createElement("li");
      const open = document.createElement("button");
      open.type = "button";
      open.className = "link";
      open.textContent = "Mở thư mục kết quả";
      open.addEventListener("click", () => void invoke("open_folder", { path: outputDir }).catch(() => undefined));
      folder.append(open);
      // ADR-0065: a run made in a project opens it; an earlier run can become one.
      const run = runs.find((item) => item.dir === outputDir);
      if (run?.project && !sameDir(run.project, sync.dir())) {
        const project = document.createElement("button");
        project.type = "button";
        project.className = "btn";
        project.textContent = "Mở dự án của video này";
        project.title = run.project;
        project.addEventListener("click", () => void openProject(run.project ?? ""));
        folder.append(project);
      } else if (run && !run.project) {
        const make = document.createElement("button");
        make.type = "button";
        make.className = "btn";
        make.textContent = "Tạo dự án từ lần tạo này";
        make.title = "Lưu sản phẩm, kịch bản, ảnh/clip, giọng và nhạc của lần tạo này thành dự án (product.json) trong thư mục của nó";
        make.addEventListener("click", () => void projectFromRun(outputDir));
        folder.append(make);
      }
      list.append(folder);
      // #1114: a project's run has its post package ("Gói đăng bài"); the row goes away for a run outside a project.
      if (!run || run.project) {
        const post = document.createElement("li");
        post.className = "product-post-row";
        list.append(post);
        mountPostPackage(post, { invoke, outputDir, provider: () => apiKey.provider(), withKey });
      }
    }
  }

  async function poll(outputDir: string): Promise<void> {
    try {
      const status = parseStatus(await invoke<unknown>("product_status", { outputDir }));
      if (!status) return;
      $("#product-render-state").textContent = status.message;
      renderResults(status, outputDir);
      // The running row in the list follows the same status.
      const run = runs.find((item) => item.dir === outputDir);
      if (run) { run.status = status; renderRuns(); } else void loadRuns();
      if (status.state !== "RUNNING") finish();
    } catch {
      // The status file is being replaced; the next poll reads it.
    }
  }

  function finish(): void {
    window.clearInterval(polling);
    polling = 0;
    running = "";
    void loadRuns();
    $<HTMLButtonElement>("#product-render").disabled = false;
    const cancel = $<HTMLButtonElement>("#product-cancel");
    cancel.hidden = true;
    cancel.disabled = false;
    cancel.textContent = "Hủy";
  }

  async function cancel(): Promise<void> {
    if (!running) return;
    const button = $<HTMLButtonElement>("#product-cancel");
    button.disabled = true;
    button.textContent = "Đang hủy…";
    try {
      await invoke("product_cancel", { outputDir: running });
      $("#product-render-state").textContent = "Đang dừng; các video đã xong được giữ lại…";
    } catch (error) {
      button.disabled = false;
      button.textContent = "Hủy";
      $("#product-render-state").textContent = String(error).slice(0, 300);
    }
  }

  /** Follow a run that has just started (a new render or a re-render of one video). */
  function recentRuns(): string[] {
    try {
      return parseRecentRuns(window.localStorage.getItem(RECENT_RUNS_KEY));
    } catch {
      return [];
    }
  }

  function follow(outputDir: string): void {
    running = outputDir;
    try {
      window.localStorage.setItem(RECENT_RUNS_KEY, rememberRun(window.localStorage.getItem(RECENT_RUNS_KEY), outputDir));
    } catch {
      // Without storage the run is still listed while its folder is a saving folder.
    }
    $<HTMLButtonElement>("#product-render").disabled = true;
    $("#product-cancel").hidden = false;
    $("#product-render-state").textContent = "Đang khởi động…";
    void loadRuns();
    window.clearInterval(polling);
    polling = window.setInterval(() => void poll(outputDir), 1500);
  }

  async function render(): Promise<void> {
    const state = $("#product-render-state");
    // The run is made in the project's folder and recorded in it, so the project is saved (or made) first.
    await sync.flush();
    const projectDir = sync.dir();
    const chosen = selectedBackground();
    const request = buildRequest({
      info: info(), voiceId: voiceSelect.value || null, scripts, visuals: videoMedia(media), music,
      background: chosen?.path ?? null, focus: chosen ? focusOf(chosen) : CENTER,
      template, speed: Number($<HTMLSelectElement>("#product-speed").value),
      volumePercent: Number($<HTMLInputElement>("#product-volume").value), cpuOnly: settings.cpuOnly(), outputRoot: settings.outputRoot(),
      mastering: masteringSelect.value, visionProvider: apiKey.provider(),
    });
    if (typeof request === "string") {
      state.textContent = request;
      return;
    }
    // The SKU match gate (#1109): the host refuses unconfirmed outside footage; the page asks first.
    let matchConfirmed = false;
    if (projectDir) {
      const stopped = blockedBy(await readProject(projectDir) ?? sync.project(), request.visuals);
      if (stopped.length) {
        const names = stopped.slice(0, 3).map((match) => fileName(match.path)).join(", ") + (stopped.length > 3 ? ` và ${stopped.length - 3} mục khác` : "");
        matchConfirmed = await confirmDialog({
          title: "Có clip chưa được xác nhận khớp mẫu SKU",
          message: `${stopped.length} ảnh/clip lấy từ Khám phá, 1688, Taobao, Shopee hoặc Hàng đợi chưa khớp mẫu hoặc chưa được kiểm định: ${names}. `
            + "Hãy bấm “Kiểm định khớp mẫu” hoặc bỏ chọn các clip này. Chỉ xác nhận khi bạn đã tự xem kỹ từng clip là đúng sản phẩm.",
          confirmLabel: CONFIRM_RENDER, cancelLabel: "Để tôi kiểm tra", initialFocus: "cancel",
        });
        if (!matchConfirmed) {
          state.textContent = "Chưa tạo video: còn clip chưa được xác nhận khớp mẫu SKU.";
          return;
        }
      }
    }
    const button = $<HTMLButtonElement>("#product-render");
    button.disabled = true;
    $("#product-results").replaceChildren();
    state.textContent = "Đang khởi động…";
    try {
      const cleanFootage = cleanRequest(cleanMode(), request.template, media, coverStyle());
      // #1113: ducking needs music; each option left off sends nothing
      const audio = audioRequest(duckingBox.checked && music !== null, Number(clipSound.value), media, request.template);
      const chosenLook = lookRequest(request.template, look());
      const cta = ctaRequest(ctaChoice());
      const subtitleChoice = subtitleRequest(subtitles);
      const full = {
        ...request, ...(cleanFootage ? { cleanFootage } : {}), ...(audio ? { audio } : {}), ...(chosenLook ? { look: chosenLook } : {}),
        ...(cta ? { cta } : {}), ...(subtitleChoice ? { subtitles: subtitleChoice } : {}),
        // #1168: each sent only away from its old default
        ...(priceDisplay() !== "always" ? { priceDisplay: priceDisplay() } : {}),
        ...(request.template === "toan-man-hinh" && safeBox.checked ? { safeArea: true } : {}),
        // Issue #1147: the profile's cloud voice when Bán hàng's switch is on; VieNeu (voiceId) otherwise and as its fallback
        ...toolVoice(loadVibiChoice(), "product"),
      };
      follow(await invoke<string>("product_render", { request: projectDir ? { ...full, projectDir, matchConfirmed } : full }));
    } catch (error) {
      state.textContent = String(error).slice(0, 300);
      button.disabled = false;
    }
  }

  async function loadVoices(): Promise<void> {
    if (voiceSelect.options.length) return;
    try {
      const catalog = parseVoiceCatalog(await invoke<unknown>("voice_catalog"));
      voiceSelect.replaceChildren(...voiceOptionGroups(catalog, catalog.default_voice_id));
      // A project opened before the list loaded keeps its voice.
      if (pendingVoice && [...voiceSelect.options].some((option) => option.value === pendingVoice)) voiceSelect.value = pendingVoice;
    } catch (error) {
      $("#product-render-state").textContent = `Không tải được danh sách giọng: ${String(error).slice(0, 160)}`;
    }
  }

  // ---- SKU project: page ↔ product.json -------------------------------------

  function chosenFocus(): Focus {
    const id = template === "toan-man-hinh" ? undefined : memory.choice[template];
    return id ? memory.focus[focusKey(template, id)] ?? CENTER : CENTER;
  }

  function readPage(): PageState {
    return {
      name: field("#product-name").value, price: field("#product-price").value, features: field("#product-features").value,
      audience: field("#product-audience").value, notes: field("#product-notes").value, source: source.value,
      sku: field("#product-sku").value, platform: PLATFORMS.find((item) => item.id === platformSelect.value)?.id ?? "manual",
      productUrl: field("#product-url").value, affiliateLink: field("#product-affiliate").value,
      shopName: field("#product-shop").value, commission: field("#product-commission").value,
      media: media.map((item) => ({ ...item })), scripts: scripts.map((script) => ({ ...script })),
      voiceId: voiceSelect.value || pendingVoice, speed: Number($<HTMLSelectElement>("#product-speed").value) || 1, template,
      // The library id, kept even before the library has loaded; Toàn màn hình shows no background.
      background: template === "toan-man-hinh" ? null : memory.choice[template] ?? null, focus: chosenFocus(),
      music, volumePercent: Number($<HTMLInputElement>("#product-volume").value), mastering: masteringSelect.value,
      cleanMode: cleanMode(),
      ducking: duckingBox.checked, clipSound: Number(clipSound.value),
      panelColor: panelInput.value.toUpperCase(), accentColor: accentInput.value.toUpperCase(),
      cta: ctaChoice(),
      subtitles: { ...subtitles },
      priceDisplay: priceDisplay(), safeArea: safeBox.checked,
    };
  }

  /** A project's fields on the page; a field already showing the same value is left alone (the caret stays). */
  function applyPage(page: PageState): void {
    applying = true;
    try {
      checks = matchesOf(sync.project());
      const set = (id: string, value: string) => {
        const node = field(id);
        if (node.value !== value) node.value = value;
      };
      for (const [id, value] of [["#product-name", page.name], ["#product-price", page.price], ["#product-audience", page.audience],
        ["#product-notes", page.notes], ["#product-sku", page.sku], ["#product-url", page.productUrl], ["#product-affiliate", page.affiliateLink],
        ["#product-shop", page.shopName], ["#product-commission", page.commission]] as const) set(id, value);
      if (stableJson(parseFeatures(field("#product-features").value)) !== stableJson(parseFeatures(page.features))) field("#product-features").value = page.features;
      if (source.value !== page.source) source.value = page.source;
      platformSelect.value = page.platform;
      if (stableJson(media) !== stableJson(page.media)) {
        media = page.media.map((item) => ({ ...item }));
        renderPhotos();
      }
      if (stableJson(scripts) !== stableJson(page.scripts)) {
        scripts = page.scripts.map((script) => ({ ...script }));
        renderScripts();
      }
      if (page.voiceId) {
        pendingVoice = page.voiceId;
        if ([...voiceSelect.options].some((option) => option.value === page.voiceId)) voiceSelect.value = page.voiceId;
      }
      $<HTMLSelectElement>("#product-speed").value = String(page.speed);
      if (isTemplate(page.template) && page.template !== template) setTemplate(page.template);
      if (template !== "toan-man-hinh") {
        if (page.background) {
          memory.choice[template] = page.background;
          memory.focus[focusKey(template, page.background)] = page.focus;
        } else {
          delete memory.choice[template];
        }
        saveMemory(memory);
        renderBackgrounds();
      }
      music = page.music;
      showMusic();
      $<HTMLInputElement>("#product-volume").value = String(page.volumePercent);
      if (isLevel(page.mastering)) masteringSelect.value = page.mastering;
      showMastering();
      if (isCleanMode(page.cleanMode) && page.cleanMode !== cleanSelect.value) {
        cleanSelect.value = page.cleanMode;
        renderPhotos();
      }
      showClean();
      duckingBox.checked = page.ducking;
      clipSound.value = String(page.clipSound);
      panelInput.value = page.panelColor.toLowerCase();
      accentInput.value = page.accentColor.toLowerCase();
      ctaBox.checked = page.cta.enabled;
      if (ctaInput.value !== page.cta.text) ctaInput.value = page.cta.text;
      ctaSelect.value = page.cta.position;
      subtitles = { ...page.subtitles };
      priceSelect.value = page.priceDisplay;
      safeBox.checked = page.safeArea;
      showSafe();
      showSound();
      showLook();
      showCta();
      updateReadButton();
      checkLinks();
      updatePreview();
    } finally {
      applying = false;
    }
  }

  function showMusic(): void {
    $("#product-music-name").textContent = music ? fileName(music) : "Không có";
    $("#product-music-clear").hidden = !music;
    $("#product-volume-row").hidden = !music;
    showSound();
  }

  /** The links are checked as they are typed: one off the allowlist is named and not saved. */
  function checkLinks(): void {
    const problems = [
      allowedUrl(field("#product-url").value, PRODUCT_LINK_HOSTS) === null
        ? "Link sản phẩm phải là link https của Shopee, TikTok Shop, 1688, Taobao hoặc Tmall." : "",
      allowedUrl(field("#product-affiliate").value, AFFILIATE_LINK_HOSTS) === null
        ? "Link affiliate phải là link https của Shopee (shopee.vn, s.shopee.vn, shope.ee, shp.ee…) hoặc TikTok Shop." : "",
    ].filter(Boolean);
    $("#product-link-state").textContent = problems.length ? `${problems.join(" ")} Link chưa hợp lệ sẽ không được lưu.` : "";
    field("#product-url").setAttribute("aria-invalid", String(problems.some((text) => text.startsWith("Link sản phẩm"))));
    field("#product-affiliate").setAttribute("aria-invalid", String(problems.some((text) => text.startsWith("Link affiliate"))));
    showUrlTools();
  }

  /** #1160: "Mở trang Shopee" / "Mở trang Affiliate" beside "Link sản phẩm", for its link and the product's name. */
  function showUrlTools(): void {
    const other = otherShopeePage(field("#product-url").value.trim(), field("#product-name").value);
    const button = $<HTMLButtonElement>("#product-url-other");
    button.hidden = !other;
    if (other) {
      button.textContent = other.label;
      button.title = other.title;
    }
  }

  function projectRoots(): string[] {
    return [...settings.roots(), ...recentRuns(), ...(sync.dir() ? [sync.dir()] : [])].slice(0, 64);
  }

  async function loadProjects(): Promise<void> {
    try {
      projects = parseProjectList(await invoke<unknown>("product_projects", { roots: projectRoots() }));
    } catch {
      // The list is a convenience; the open project keeps saving without it.
    }
    renderProjectBar();
  }

  function renderProjectBar(): void {
    const open = sync.dir();
    const listed = projects.find((item) => sameDir(item.dir, open));
    const options = [new Option(open ? "Sản phẩm mới" : "Sản phẩm mới (chưa lưu)", "")];
    for (const item of projects) options.push(new Option(projectLabel(item), item.dir));
    if (open && !listed) options.push(new Option(projectLabel({ name: field("#product-name").value, sku: field("#product-sku").value }), open));
    projectSelect.replaceChildren(...options);
    projectSelect.value = listed?.dir ?? open;
    const folder = $<HTMLButtonElement>("#product-project-folder");
    folder.hidden = !open;
    folder.dataset.path = open;
  }

  /** Open a project in the page (what is open now is saved first). */
  async function openProject(dir: string): Promise<void> {
    if (!dir || sameDir(dir, sync.dir())) return;
    if (current) select("");
    if (!sync.dir() && hasDraft()) {
      const leave = await confirmDialog({
        title: "Mở dự án khác?",
        message: "Nội dung đang nhập chưa được lưu thành dự án. Mở dự án khác sẽ thay nội dung này.",
        confirmLabel: "Mở dự án", cancelLabel: "Ở lại",
      });
      if (!leave) {
        renderProjectBar();
        return;
      }
    }
    $("#product-results").replaceChildren();
    $("#product-render-state").textContent = "";
    if (!await sync.open(dir)) renderProjectBar();
  }

  /** "Tạo dự án từ lần tạo này": an earlier run (made before projects) becomes the project it now opens in. */
  async function projectFromRun(runDir: string): Promise<void> {
    try {
      await sync.flush();
      const found = parseProject(await invoke<unknown>("product_project_from_run", { runDir }));
      if (!found) throw new Error("Không đọc được dự án vừa tạo");
      select("");
      sync.adopt(found);
      void loadRuns();
    } catch (error) {
      $("#product-render-state").textContent = `Không tạo được dự án: ${String(error).slice(0, 200)}`;
    }
  }

  async function restoreProject(): Promise<void> {
    if (restored) return;
    restored = true;
    const dir = sync.remembered();
    if (!dir || sync.dir() || hasDraft()) {
      renderProjectBar();
      return;
    }
    if (!await sync.open(dir)) sync.forget();
  }

  // ---- Wiring -------------------------------------------------------------

  $("#product-pick").addEventListener("click", async () => {
    media = addMedia(media, await invoke<string[]>("pick_product_files", { kind: "media" }), MAX_VISUALS);
    renderPhotos();
  });
  source.addEventListener("input", updateReadButton);
  for (const id of ["#product-name", "#product-price", "#product-features"]) field(id).addEventListener("input", updatePreview);
  for (const id of ["#product-seconds", "#product-speed"]) $(id).addEventListener("change", updatePreview);
  // Everything the project keeps is saved shortly after it changes.
  const edited: HTMLElement[] = [source, ...["#product-name", "#product-price", "#product-features", "#product-audience", "#product-notes",
    "#product-sku", "#product-url", "#product-affiliate", "#product-shop", "#product-commission"].map(field), $("#product-volume")];
  for (const node of edited) {
    node.addEventListener("input", touched);
  }
  for (const node of [platformSelect, voiceSelect, masteringSelect, $<HTMLSelectElement>("#product-speed")]) node.addEventListener("change", touched);
  cleanSelect.addEventListener("change", () => {
    showClean();
    renderPhotos();
  });
  showClean();
  for (const node of [duckingBox, clipSound]) {
    node.addEventListener("input", () => {
      showSound();
      touched();
    });
  }
  for (const node of [panelInput, accentInput]) {
    node.addEventListener("input", () => {
      showLook();
      updatePreview();
      touched();
    });
  }
  $("#product-colors-reset").addEventListener("click", () => {
    panelInput.value = DEFAULT_PANEL.toLowerCase();
    accentInput.value = DEFAULT_ACCENT.toLowerCase();
    showLook();
    updatePreview();
    touched();
  });
  for (const node of [priceSelect, safeBox]) {
    node.addEventListener("change", () => {
      updatePreview();
      touched();
    });
  }
  guideBox.addEventListener("change", updatePreview);
  ctaBox.addEventListener("change", () => {
    // the label starts from the usual words, which the user can change
    if (ctaBox.checked && !ctaInput.value.trim()) ctaInput.value = ctaInput.placeholder;
    showCta();
    updatePreview();
    touched();
  });
  for (const node of [ctaInput, ctaSelect]) {
    node.addEventListener("input", () => {
      showCta();
      updatePreview();
      touched();
    });
  }
  wireSubtitleControls("product-subtitle", (next) => {
    subtitles = next;
    showSubtitles();
    updatePreview();
    touched();
  });
  showSound();
  showLook();
  showCta();
  showSafe();
  for (const id of ["#product-url", "#product-affiliate"]) field(id).addEventListener("input", checkLinks);
  projectSelect.addEventListener("change", () => {
    const chosen = projectSelect.value;
    if (chosen) void openProject(chosen);
    else void startNew();
  });
  $("#product-project-folder").addEventListener("click", () => {
    const path = $("#product-project-folder").dataset.path;
    if (path) void invoke("open_folder", { path }).catch(() => undefined);
  });
  // Leaving the page or the app: a change still waiting for its save is saved now.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) void sync.flush();
  });
  window.addEventListener("pagehide", () => void sync.flush());
  $("#product-music").addEventListener("click", async () => {
    const [picked] = await invoke<string[]>("pick_product_files", { kind: "music" });
    if (!picked) return;
    music = picked;
    showMusic();
    touched();
  });
  $("#product-music-clear").addEventListener("click", () => {
    music = null;
    showMusic();
    touched();
  });
  $("#product-read").addEventListener("click", () => withKey(readSource));
  $("#product-write").addEventListener("click", () => withKey(write));
  $("#product-add-script").addEventListener("click", () => {
    scripts.push({ text: "", use: true });
    renderScripts();
    ($("#product-scripts").lastElementChild?.querySelector("textarea") as HTMLTextAreaElement | null)?.focus();
  });
  $("#product-render").addEventListener("click", () => void render());
  const DRAFT_FIELDS = ["#product-name", "#product-price", "#product-features", "#product-audience", "#product-notes", "#product-sku",
    "#product-url", "#product-affiliate", "#product-shop", "#product-commission"];
  /** Something typed or added for the next video (what "Tạo video mới" would clear). */
  function hasDraft(): boolean {
    return media.length > 0 || Boolean(source.value.trim()) || scripts.some((script) => script.text.trim())
      || DRAFT_FIELDS.some((id) => field(id).value.trim());
  }
  /** A blank form for the next product; voice, template and music stay as they are. */
  function clearForm(): void {
    applying = true;
    try {
      media = [];
      scripts = [];
      source.value = "";
      for (const id of DRAFT_FIELDS) field(id).value = "";
      platformSelect.value = "manual";
      $("#product-results").replaceChildren();
      $("#product-render-state").textContent = "";
      renderScripts();
      renderPhotos();
      updateReadButton();
      checkLinks();
    } finally {
      applying = false;
    }
  }
  /** "Thêm mới": the open project is saved and closed, and the form is blank for the next product. */
  async function startNew(): Promise<void> {
    if (current) {
      // From an earlier video: first back to the form being typed.
      select("");
      if (hasDraft()) $("#product-render-state").textContent = "Đây là nội dung đang nhập. Bấm “Thêm mới” lần nữa nếu muốn làm trống để làm sản phẩm khác.";
    } else if (sync.dir()) {
      // Nothing is lost: the project keeps everything and opens again from the list at the top.
      const name = projectLabel({ name: field("#product-name").value, sku: field("#product-sku").value });
      await sync.close();
      clearForm();
      $("#product-render-state").textContent = `Đã lưu dự án “${name}”. Mở lại ở ô “Dự án” đầu trang.`;
    } else if (hasDraft()) {
      const clear = await confirmDialog({
        title: "Thêm video bán hàng mới",
        message: "Làm trống ảnh/clip, mô tả, thông tin sản phẩm và kịch bản đang nhập để bắt đầu sản phẩm khác? Nội dung này chưa được lưu thành dự án. Giọng đọc, mẫu video và nhạc nền giữ nguyên. Các video đã tạo không bị ảnh hưởng.",
        confirmLabel: "Làm trống, bắt đầu mới",
        cancelLabel: "Giữ nội dung đang nhập",
      });
      if (clear) clearForm();
    }
    renderProjectBar();
    select("");
    $(".product-body").scrollTop = 0;
    const first = $("#product-media-title").closest<HTMLElement>(".product-card");
    first?.classList.remove("flash");
    void first?.offsetWidth;
    first?.classList.add("flash");
  }
  $("#product-new").addEventListener("click", () => void startNew());
  $("#product-refresh").addEventListener("click", () => void loadRuns());
  $("#product-list-toggle").addEventListener("click", () => setListOpen(!$("#product-screen").classList.contains("list-open")));
  closeDrawerOutside($("#product-screen"), $("#product-list"), $("#product-list-toggle"), () => setListOpen(false));
  $("#product-player-close").addEventListener("click", () => {
    closePlayer();
    current = "";
    renderRuns();
  });
  $("#product-player-edit").addEventListener("click", () => {
    const button = $("#product-player-edit");
    if (button.dataset.path) settings.edit({ outputPath: button.dataset.path, displayName: button.dataset.name ?? fileName(button.dataset.path) });
  });
  $("#product-cancel").addEventListener("click", () => void cancel());
  $("#product-key-save").addEventListener("click", async () => {
    try {
      await apiKey.set(keyInput.value);
    } catch (error) {
      $("#product-read-state").textContent = String(error).slice(0, 200);
      return;
    }
    keyInput.value = "";
    if (!apiKey.read()) return;
    keyRow.hidden = true;
    const action = pendingKeyAction;
    pendingKeyAction = null;
    action?.();
  });
  $("#product-key-clear").addEventListener("click", async () => {
    try {
      await apiKey.clear();
      keyInput.value = "";
      $("#product-read-state").textContent = KEY_CLEARED;
    } catch (error) {
      $("#product-read-state").textContent = String(error).slice(0, 200);
    }
  });
  // The mock playback moves the cards, caption and progress bar while the page is open.
  window.setInterval(() => {
    if (!document.hidden) updatePreview();
  }, TICK_MS);
  renderPhotos();
  renderScripts();
  renderTemplates();

  // ---- Nguồn sản phẩm (#1111): Shopee / TikTok Shop pages, read only when the user presses -----------------

  /** The page's fields the dialog reads and saves into. */
  const HUB_IDS: Readonly<Record<keyof PageFields, string>> = {
    name: "#product-name", price: "#product-price", shopName: "#product-shop", commission: "#product-commission",
    productUrl: "#product-url", affiliateLink: "#product-affiliate",
  };
  function hubPage(): PageFields {
    return {
      name: field(HUB_IDS.name).value, price: field(HUB_IDS.price).value, shopName: field(HUB_IDS.shopName).value,
      commission: field(HUB_IDS.commission).value, productUrl: field(HUB_IDS.productUrl).value, affiliateLink: field(HUB_IDS.affiliateLink).value,
    };
  }
  /** What the dialog saved: on the page (a field left empty keeps what the page had, so a shopee.vn page without a
   * commission never empties the rate, link, shop or SKU; only a field the user emptied by hand in the review is
   * emptied), then saved with the project. */
  function putHub(fields: Partial<HubFields>, cleared: readonly PageKey[] = []): void {
    if (current) select("");
    const now = hubPage();
    const next = hubValues(now, fields, cleared);
    for (const key of Object.keys(HUB_IDS) as Array<keyof PageFields>) {
      if (next[key] !== now[key]) field(HUB_IDS[key]).value = next[key];
    }
    if (fields.description) source.value = mergeSource(source.value, fields.description);
    if (fields.reviews?.length) source.value = mergeReviews(source.value, fields.reviews);
    if (fields.platform) platformSelect.value = fields.platform;
    checkLinks();
    updateReadButton();
    updatePreview();
    touched();
  }
  const hub = mountAffiliateHub(invoke, (listener) => settings.onWindowMoved?.(listener), {
    page: hubPage,
    projectLabel: () => sync.dir()
      ? `Lưu vào dự án đang mở: ${projectLabel({ name: field("#product-name").value, sku: field("#product-sku").value })}.`
      : "Chưa mở dự án nào: DubFlow tạo dự án mới từ tên sản phẩm khi bạn lưu.",
    references: () => references().length,
    save: async (fields, cleared) => {
      putHub(fields, cleared);
      await sync.flush();
      return sync.dir();
    },
    refresh: () => sync.refresh(),
    openProject: async (dir) => {
      await openProject(dir);
      return sameDir(dir, sync.dir());
    },
    saveLink: async (link) => {
      putHub({ affiliateLink: link });
      await sync.flush();
      return sync.dir();
    },
    referencesAdded: (reply) => {
      took(reply);
      matchState("Đã thêm ảnh mẫu từ trang sản phẩm. Bấm “Kiểm định khớp mẫu” để AI so từng ảnh/clip với ảnh mẫu.");
    },
    ensure: async () => {
      await sync.flush();
      return sync.dir();
    },
    footageRoom: () => Math.max(0, MAX_VISUALS - media.length),
    keywordsSaved: (reply) => took(reply),
    footageAdded: (reply, paths) => {
      if (tookFootage(reply, paths)) {
        matchState("Đã thêm video từ trang sản phẩm vào footage. Video lấy từ bên ngoài phải khớp mẫu trước khi tạo video: bấm “Kiểm định khớp mẫu”.");
      }
    },
    search: (text) => settings.search?.(text),
  });
  $("#product-hub-open").addEventListener("click", () => void hub.open());
  // #1160: "Mở trang" opens "Link sản phẩm" in Nguồn sản phẩm (the dialog has no address bar of the page itself), and
  // "Mở trang Shopee" / "Mở trang Affiliate" the product's other Shopee page.
  $("#product-url-open").addEventListener("click", async () => {
    const link = field("#product-url").value.trim();
    if (!link) {
      await hub.open();
      return;
    }
    const problem = await hub.openLink(link);
    if (problem) $("#product-link-state").textContent = problem;
  });
  $("#product-url-other").addEventListener("click", async () => {
    const other = otherShopeePage(field("#product-url").value.trim(), field("#product-name").value);
    if (!other) return;
    const problem = await hub.openLink(other.url);
    if (problem) $("#product-link-state").textContent = problem;
  });
  field("#product-name").addEventListener("input", showUrlTools);
  // "Tìm nguồn gốc bằng ảnh": 1688's own search by image, with the project's reference photos open beside it.
  $("#product-reference-search").addEventListener("click", async () => {
    await hub.open("1688");
    await hub.openFolder();
  });

  $("#product-from-queue").addEventListener("click", () => settings.fromQueue?.());
  $("#product-reference-add").addEventListener("click", () => void addReferences());
  $("#product-match-check").addEventListener("click", () => withKey(() => checkNow()));
  $("#product-match-cancel").addEventListener("click", () => {
    const dir = sync.dir();
    if (dir) void invoke("product_match_cancel", { dir }).then(() => matchState("Đang dừng sau mục hiện tại…")).catch(() => undefined);
  });
  return {
    projectTarget: () => (sync.dir()
      ? { dir: sync.dir(), label: projectLabel({ name: field("#product-name").value, sku: field("#product-sku").value }) } : null),
    importFootage: async (dir, path, pageUrl) => {
      const open = sameDir(dir, sync.dir());
      if (open) {
        if (media.length >= MAX_VISUALS) throw new Error("Trang Bán hàng đã đủ 30 ảnh/clip; hãy bỏ bớt rồi thêm video từ Hàng đợi");
        await sync.flush();
      }
      const reply = await invoke<Record<string, unknown>>("product_footage_import", { dir, path, origin: "discover", pageUrl });
      const kept = typeof reply.path === "string" ? reply.path : "";
      if (kept && tookFootage(reply, [kept])) {
        matchState(`Đã gắn “${fileName(kept)}” từ Khám phá vào footage của dự án. Video lấy từ bên ngoài phải khớp mẫu trước khi tạo video: bấm “Kiểm định khớp mẫu”.`);
      }
      return kept;
    },
    agentHubOpen: (url) => hub.agentOpen(url),
    agentHubScan: () => hub.agentScan(),
    agentHubState: () => hub.agentState(),
    agentMatch: async (request) => {
      const provider = apiKey.provider();
      if (!apiKey.read()) {
        return { state: "REJECTED", message: `Chưa có khóa API ${PROVIDERS[provider].name} trong trang Bán hàng; hãy nhập khóa rồi gửi lại yêu cầu.` };
      }
      try {
        await startCheck(request.projectDir, request.footageIds, request.id);
        return { state: "STARTED", message: `DubFlow đang kiểm định khớp mẫu bằng ${PROVIDERS[provider].name}.` };
      } catch (error) {
        return { state: "REJECTED", message: String(error).slice(0, 300) };
      }
    },
    agentRender: async (request) => {
      const provider = apiKey.provider();
      try {
        // the host checks it all, as for the page's own request (the SKU match gate included: only the user confirms);
        // the app adds its own choices: CPU only, the vision AI, and the profile's cover style (Che) for Làm sạch hình
        const sent: Record<string, unknown> = { ...request.request, cpuOnly: settings.cpuOnly(), visionAi: { provider } };
        const clean = sent.cleanFootage;
        if (clean && typeof clean === "object" && !Array.isArray(clean)) sent.cleanFootage = { ...clean, coverStyle: coverStyle() };
        // Issue #1147: the profile's cloud voice, or the one the agent named for this run, with the keys the host adds
        const voice = toolVoice(loadVibiChoice(), "product", { service: request.voiceService ?? undefined, key: request.voiceKey ?? undefined });
        const run = await invoke<string>("product_render", { request: { ...sent, ...voice } });
        void loadRuns();
        const mastered = typeof sent.mastering === "string" && sent.mastering !== "off";
        const parts = [mastered ? `có tối ưu hậu kỳ (AI xem cảnh: ${PROVIDERS[provider].name})` : "", "vibi" in voice ? "đọc bằng giọng đám mây" : ""].filter(Boolean);
        return { state: "STARTED", message: `DubFlow đang tạo video bán hàng${parts.length ? " " + parts.join(", ") : ""}.`, run };
      } catch (error) {
        return { state: "REJECTED", message: String(error).slice(0, 300) };
      }
    },
    addClips: (paths) => {
      // From Hàng đợi: clips go into a new video, so the form (not an earlier run) is shown.
      const before = media.length;
      for (const path of paths) origins.set(pathKey(path), "queue");
      media = addMedia(media, [...paths], MAX_VISUALS);
      renderPhotos();
      if (current) select("");
      return media.length - before;
    },
    show: () => {
      showProvider();
      // The last project opens once the voices are there to show its voice; back on the page, a change made elsewhere shows.
      void loadVoices().then(() => (restored ? sync.refresh() : restoreProject()));
      if (!libraryLoaded) void loadLibrary();
      void loadRuns();
      void loadProjects();
      card.scale();
      updatePreview();
    },
  };
}
