/**
 * The Mẫu mode of the editor (Issue #426), for Bán hàng videos: what the
 * video was made from (template, name, price, highlights, background and
 * its focal point, voice, music, script) with the Bán hàng page's controls
 * and live preview. "Áp dụng mẫu" makes the video again in a new run beside
 * the old one, reusing the narration when the script, voice and speed are
 * unchanged, and carries the edit draft over to it.
 */
import { WORDS_PER_SECOND } from "../product/ai.ts";
import {
  backgroundFit, backgroundHint, backgroundItems, captionAt, createImages, mountPreviewCard, PREVIEW_SIDE, previewCardHtml,
  templateButtonsHtml, templateNote, THUMB_SIDE, wireTemplates,
} from "../product/look.ts";
import {
  buildRequest, CENTER, fileName, formatFeatures, isImage, keepsVoice, MAX_VISUALS, moveItem, parseBackgrounds, parseFeatures, parseProductSpec,
  parseStatus, TEMPLATES, type Focus, type LibraryBackground, type ProductSpec, type SpecInfo, type Template,
} from "../product/model.ts";
import {
  CTA_DEFAULT_TEXT, CTA_MAX_CHARS, CTA_POSITIONS, ctaRequest, DEFAULT_ACCENT, DEFAULT_PANEL, isCtaPosition, lookNotes, lookOf, rerenderOptions,
} from "../product/sound_look.ts";
import { showSubtitleControls, subtitleControlsHtml, wireSubtitleControls } from "../product/subtitles.ts";
import { isLevel } from "../mastering/model.ts";
import { parseVoiceCatalog, voiceOptionGroups } from "../voices/model.ts";
import { loadChoice as loadVibiChoice, toolVoice } from "../vibi/model.ts";
import { formatClock, outputDuration, retargetEdit, serializeProject, type Edit, type Media } from "./model.ts";

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

/** The video the editor has open, as the Mẫu mode needs it. */
export type TemplateTarget = { kind: string; outputPath: string; displayName: string };

export type TemplateContext = {
  /** The draft to carry to the new render, with its bookkeeping. */
  draft(): { edit: Edit; changes: number; selected: string | null; recent: Media[] } | null;
  /** Save the draft now. */
  flush(): Promise<void>;
  pause(): void;
  cpuOnly(): boolean;
  /** Leave this video and open the new render in the Mẫu mode. */
  reopen(target: TemplateTarget): Promise<void>;
  /** The panel's state changed (the unsaved badge, the exit question). */
  changed(): void;
};

export type TemplateMode = {
  begin(target: TemplateTarget): void;
  end(): void;
  /** Draw the panel when shown. */
  render(shown: boolean): void;
  /** Changes not applied yet. */
  dirty(): boolean;
  /** A new render is being made. */
  readonly busy: boolean;
};

const CURRENT = "current";
const TICK_MS = 200;
const POLL_MS = 1500;

const $ = <T extends HTMLElement>(selector: string): T => {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`Missing template element: ${selector}`);
  return node;
};

export function mountTemplate(invoke: Invoke, context: TemplateContext): TemplateMode {
  const root = $("#edit-template");
  root.innerHTML = `
    <p id="tpl-intro" class="edit-note"></p>
    <figure class="tpl-preview">${previewCardHtml("tpl", "Xem trước mẫu mới")}</figure>
    <fieldset id="tpl-fields" class="tpl-fields">
      <legend class="visually-hidden">Mẫu video</legend>
      <div class="edit-field">
        <span class="edit-label">Mẫu</span>
        <div id="tpl-templates" class="product-templates tpl-templates" role="radiogroup" aria-label="Mẫu video">${templateButtonsHtml()}</div>
        <small id="tpl-template-note" class="edit-note"></small>
        <small id="tpl-media-note" class="edit-note warn" hidden></small>
      </div>
      <div id="tpl-media-block" class="edit-field">
        <span class="edit-label">Ảnh và clip <small id="tpl-media-count" class="edit-note"></small></span>
        <ul id="tpl-media" class="product-thumbs tpl-media"></ul>
        <span class="tpl-media-actions"><button id="tpl-media-add" class="link" type="button">Thêm ảnh/clip…</button>
          <small class="edit-note">Bấm ‹ › để đổi thứ tự, × để bỏ khỏi video. Clip giữ tiếng gốc và ảnh giữ “Che chữ” như bản cũ.</small></span>
      </div>
      <div class="tpl-pair">
        <label class="edit-field">Tên sản phẩm<input id="tpl-name" type="text" maxlength="120" /></label>
        <label class="edit-field">Giá<input id="tpl-price" type="text" maxlength="60" /></label>
      </div>
      <label class="edit-field">Điểm nổi bật (mỗi dòng một ý)<textarea id="tpl-features" rows="3"></textarea>
        <small class="edit-note">Mẫu “Chỉ chữ” hiện mỗi ý thành một thẻ chữ.</small></label>
      <div id="tpl-background-block" class="edit-field">
        <span class="edit-label">Ảnh nền <small id="tpl-background-size" class="edit-note"></small></span>
        <ul id="tpl-backgrounds" class="product-backgrounds" role="radiogroup" aria-label="Ảnh nền"></ul>
        <small id="tpl-background-hint" class="edit-note"></small>
      </div>
      <div id="tpl-colors-block" class="edit-field product-colors">
        <span class="edit-label">Màu mẫu Bản tin</span>
        <label>Màu nền <input id="tpl-panel-color" type="color" value="#0e7a3b" /></label>
        <label>Màu chữ nổi <input id="tpl-accent-color" type="color" value="#ffd400" /></label>
        <button id="tpl-colors-reset" class="link" type="button">Màu mặc định</button>
        <small id="tpl-colors-hint" class="edit-note"></small>
      </div>
      <div class="edit-field product-cta">
        <label class="product-check"><input id="tpl-cta" type="checkbox" /> Nhãn CTA trên video</label>
        <input id="tpl-cta-text" type="text" maxlength="${CTA_MAX_CHARS}" placeholder="${CTA_DEFAULT_TEXT}" aria-label="Chữ của nhãn CTA" hidden />
        <select id="tpl-cta-position" aria-label="Vị trí nhãn CTA" hidden>${CTA_POSITIONS.map((item) => `<option value="${item.id}">${item.label}</option>`).join("")}</select>
      </div>
      <div class="edit-field product-cta">
        <label>Hiển thị giá <select id="tpl-price-display"><option value="always">Suốt video</option><option value="ending">Chỉ cuối video (6 giây cuối)</option><option value="hidden">Không hiện giá</option></select></label>
        <small class="edit-note">Nên chọn “Chỉ cuối video” cho sản phẩm từ 500K trở lên để tránh sốc giá ở 3 giây đầu.</small>
        <label id="tpl-safe-row" class="product-check"><input id="tpl-safe-area" type="checkbox" /> Vùng an toàn 9:16 (TikTok/Reels/Shorts không che chữ)</label>
        <label class="product-check"><input id="tpl-guide" type="checkbox" /> Xem vùng che TikTok/Reels/Shorts</label>
      </div>
      <div id="tpl-subtitles" class="edit-field product-subtitles">${subtitleControlsHtml("tpl-subtitle")}</div>
      <label class="edit-field">Kịch bản <span id="tpl-words" class="edit-note"></span><textarea id="tpl-script" rows="6" maxlength="3000"></textarea></label>
      <div class="tpl-pair">
        <label class="edit-field">Giọng đọc<select id="tpl-voice"></select></label>
        <label class="edit-field">Tốc độ đọc<select id="tpl-speed"><option value="1">Bình thường</option><option value="1.1">Hơi nhanh</option><option value="1.2">Nhanh</option><option value="1.3">Rất nhanh</option></select></label>
      </div>
      <div class="edit-field">
        <span class="edit-label">Nhạc nền <span class="tpl-music"><span id="tpl-music-name">Không có</span>
          <button id="tpl-music" class="link" type="button">Chọn…</button><button id="tpl-music-clear" class="link" type="button" hidden>Bỏ</button></span></span>
        <label class="edit-label">Âm lượng nhạc <output id="tpl-volume-value">15%</output></label>
        <input id="tpl-volume" type="range" min="0" max="50" value="15" aria-label="Âm lượng nhạc nền" />
        <label id="tpl-ducking-row" class="product-check" hidden><input id="tpl-ducking" type="checkbox" /> Tự giảm nhạc khi có giọng đọc</label>
      </div>
      <label class="edit-field">Tối ưu hậu kỳ tự động
        <select id="tpl-mastering"><option value="off">Tắt</option><option value="light">Nhẹ</option><option value="balanced">Cân bằng</option><option value="dynamic">Mạnh</option></select>
        <small class="edit-note">Giữ mức của bản cũ trừ khi bạn đổi.</small></label>
    </fieldset>
    <div class="tpl-foot">
      <p id="tpl-voice-note" class="edit-note"></p>
      <p id="tpl-state" class="edit-hint" role="status"></p>
      <div class="tpl-actions">
        <button id="tpl-reset" class="btn" type="button">Hoàn lại</button>
        <button id="tpl-apply" class="btn primary" type="button">Áp dụng mẫu</button>
        <button id="tpl-cancel" class="btn danger" type="button" hidden>Hủy</button>
      </div>
    </div>`;
  const images = createImages(invoke);
  const field = <T extends HTMLElement>(name: string) => $<T>(`#tpl-${name}`);
  let target: TemplateTarget | null = null;
  let info: SpecInfo | null = null;
  let form: ProductSpec | null = null;
  let library: LibraryBackground[] = [];
  /** The background in use when it is not in the library (or not found yet). */
  let current: LibraryBackground | null = null;
  let token = 0;
  let shown = false;
  let running = "";
  let polling = 0;
  let notice = "";
  let playStarted = performance.now();

  const templates = wireTemplates(field("templates"), (next) => {
    if (!form) return;
    form.template = next;
    playStarted = performance.now();
    renderForm();
  });

  function chosenBackground(): LibraryBackground | null {
    if (!form?.background || form.template === "toan-man-hinh") return null;
    const path = form.background.toLocaleLowerCase("en");
    return library.find((entry) => entry.path.toLocaleLowerCase("en") === path) ?? (current && current.path === form.background ? current : null);
  }

  function totalMs(): number {
    if (form && info && form.script.trim() === info.spec.script.trim() && form.speed === info.spec.speed && info.durationMs) return info.durationMs;
    const words = form?.script.split(/\s+/).filter(Boolean).length ?? 0;
    return Math.max(3000, Math.round((words / (WORDS_PER_SECOND * (form?.speed ?? 1))) * 1000) + 1000);
  }

  const card = mountPreviewCard({
    preview: field("preview"), stage: field("stage"), base: field("stage-base"), card: field("stage-card"), caption: field("stage-caption"),
    fill: field("progress-fill"), time: field("progress-time"),
  }, {
    visible: () => shown && !!form,
    state: () => {
      const spec = form!;
      const total = totalMs();
      const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      const time = still ? 0 : (performance.now() - playStarted) % total;
      const first = spec.template === "chi-chu" ? undefined : spec.visuals[0];
      const chosen = chosenBackground();
      const fit = backgroundFit(spec.template, chosen);
      const image = (path: string) => images.now(path, PREVIEW_SIDE, () => card.update());
      return {
        template: spec.template, name: spec.name, price: spec.price, features: spec.features, caption: captionAt(spec.script, time, total),
        media: first ? { url: image(first), label: fileName(first) } : null,
        background: chosen && fit ? { url: image(chosen.path), width: chosen.width, height: chosen.height, focus: spec.focus, box: fit.box } : null,
        timeMs: time, totalMs: total,
        look: spec.template === "ban-tin" && spec.look ? lookOf(spec.look.panel, spec.look.accent) : null,
        cta: spec.cta ? ctaRequest({ enabled: true, ...spec.cta }) ?? null : null,
        subtitles: spec.subtitles, script: spec.script,
        priceDisplay: spec.priceDisplay, safeArea: spec.safeArea, guide: field<HTMLInputElement>("guide").checked,
      };
    },
    background: () => {
      const chosen = chosenBackground();
      const fit = form ? backgroundFit(form.template, chosen) : null;
      return chosen && fit && form ? { entry: chosen, box: fit.box, focus: form.focus } : null;
    },
    focus: (focus: Focus, save) => {
      if (!form) return;
      form.focus = focus;
      if (save) renderFoot();
    },
  });

  function same(a: ProductSpec, b: ProductSpec): boolean {
    return JSON.stringify(a) === JSON.stringify(b);
  }

  function dirty(): boolean {
    return !!form && !!info && !same(form, info.spec);
  }

  function renderBackgrounds(): void {
    if (!form) return;
    const meta = TEMPLATES.find((item) => item.id === form!.template)!;
    field("background-block").hidden = !meta.size;
    field("background-size").textContent = meta.size ? `cỡ đẹp nhất ${meta.size}` : "";
    const chosen = chosenBackground();
    const shownLibrary = current && !library.some((entry) => entry.path.toLocaleLowerCase("en") === current!.path.toLocaleLowerCase("en"))
      ? [current, ...library] : library;
    field("backgrounds").replaceChildren(...backgroundItems({
      template: form.template, library: shownLibrary, chosen, images,
      choose: (id) => {
        if (!form) return;
        const entry = shownLibrary.find((item) => item.id === id) ?? null;
        form.background = entry?.path ?? null;
        form.focus = entry && info?.spec.background === entry.path ? info.spec.focus : CENTER;
        renderForm();
      },
      remove: (entry) => void removeBackground(entry),
      add: () => void addBackground(),
    }));
    const missing = !!form.background && !chosen && form.template !== "toan-man-hinh";
    field("background-hint").textContent = missing ? "Ảnh nền của bản này không còn trên máy; hãy chọn ảnh khác." : backgroundHint(form.template, chosen);
  }

  function renderForm(): void {
    if (!form) return;
    templates.render(form.template);
    field("template-note").textContent = templateNote(form.template);
    const needsMedia = form.template !== "chi-chu" && !form.visuals.length;
    field("media-note").hidden = !needsMedia;
    field("media-note").textContent = needsMedia ? "Mẫu này cần ảnh hoặc clip: thêm ở “Ảnh và clip” bên dưới, hoặc chọn mẫu “Chỉ chữ”." : "";
    renderMedia();
    const values: Array<[string, string]> = [["name", form.name], ["price", form.price], ["script", form.script]];
    for (const [name, value] of values) {
      const input = field<HTMLInputElement | HTMLTextAreaElement>(name);
      if (document.activeElement !== input) input.value = value;
    }
    const features = field<HTMLTextAreaElement>("features");
    if (document.activeElement !== features) features.value = formatFeatures(form.features);
    field<HTMLSelectElement>("speed").value = String(form.speed);
    const voice = field<HTMLSelectElement>("voice");
    if ([...voice.options].some((option) => option.value === form!.voiceId)) voice.value = form.voiceId;
    field("music-name").textContent = form.music ? fileName(form.music) : "Không có";
    field("music-name").title = form.music ?? "";
    field("music-clear").hidden = !form.music;
    field<HTMLInputElement>("volume").value = String(Math.round(form.musicVolume * 100));
    field("volume-value").textContent = `${Math.round(form.musicVolume * 100)}%`;
    field("ducking-row").hidden = !form.music;
    field<HTMLInputElement>("ducking").checked = form.ducking;
    field<HTMLSelectElement>("mastering").value = form.mastering;
    renderLook();
    renderBackgrounds();
    renderFoot();
    card.update();
  }

  /** "Ảnh và clip": the video's photos and clips in order, to remove, move or add to (Mẫu, #1113). */
  function renderMedia(): void {
    if (!form) return;
    field("media-block").hidden = form.template === "chi-chu";
    field("media-count").textContent = `${form.visuals.length}/${MAX_VISUALS}`;
    field<HTMLButtonElement>("media-add").disabled = form.visuals.length >= MAX_VISUALS;
    field("media").replaceChildren(...form.visuals.map((path, index) => {
      const row = document.createElement("li");
      row.className = "product-thumb";
      row.title = path;
      const image = document.createElement("img");
      image.alt = "";
      void images.url(path, THUMB_SIDE).then((url) => {
        if (url) image.src = url;
      });
      row.append(image);
      if (!isImage(path)) {
        const clip = document.createElement("span");
        clip.className = "product-clip";
        clip.textContent = form!.sounds[path] ? `Clip · ${Math.round(form!.sounds[path] * 100)}%` : "Clip";
        row.append(clip);
      }
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "product-remove";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Bỏ ${fileName(path)}`);
      remove.addEventListener("click", () => {
        if (!form) return;
        form.visuals = form.visuals.filter((item) => item !== path);
        delete form.sounds[path];
        renderForm();
      });
      const order = document.createElement("span");
      order.className = "product-order";
      for (const [label, step, text] of [["Lên trước", -1, "‹"], ["Ra sau", 1, "›"]] as const) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = text;
        button.setAttribute("aria-label", `${label}: ${fileName(path)}`);
        button.disabled = index + step < 0 || index + step >= form!.visuals.length;
        button.addEventListener("click", () => {
          if (!form) return;
          form.visuals = moveItem(form.visuals, index, index + step);
          renderForm();
        });
        order.append(button);
      }
      row.append(remove, order);
      return row;
    }));
  }

  function renderLook(): void {
    if (!form) return;
    field("colors-block").hidden = form.template !== "ban-tin";
    const chosen = form.look ? lookOf(form.look.panel, form.look.accent) : null;
    const panel = field<HTMLInputElement>("panel-color");
    const accent = field<HTMLInputElement>("accent-color");
    if (document.activeElement !== panel) panel.value = (form.look?.panel ?? DEFAULT_PANEL).toLowerCase();
    if (document.activeElement !== accent) accent.value = (form.look?.accent ?? DEFAULT_ACCENT).toLowerCase();
    field("colors-hint").textContent = lookNotes(chosen).join(" ") || (chosen ? "Chữ đọc rõ trên màu nền đã chọn." : "Màu mặc định của mẫu Bản tin.");
    field("colors-reset").hidden = !chosen;
    const cta = field<HTMLInputElement>("cta");
    const text = field<HTMLInputElement>("cta-text");
    const position = field<HTMLSelectElement>("cta-position");
    cta.checked = form.cta !== null;
    text.hidden = position.hidden = form.cta === null;
    if (form.cta) {
      if (document.activeElement !== text) text.value = form.cta.text;
      position.value = form.cta.position;
    }
    field<HTMLSelectElement>("price-display").value = form.priceDisplay;
    field("safe-row").hidden = form.template !== "toan-man-hinh";
    field<HTMLInputElement>("safe-area").checked = form.safeArea;
    showSubtitleControls("tpl-subtitle", form.subtitles, form.template, form.look?.panel ?? DEFAULT_PANEL, root);
  }

  function renderFoot(): void {
    const words = form?.script.split(/\s+/).filter(Boolean).length ?? 0;
    field("words").textContent = words ? `${words} chữ` : "";
    const busy = !!running;
    field<HTMLFieldSetElement>("fields").disabled = busy || !form;
    field<HTMLButtonElement>("apply").hidden = busy;
    field<HTMLButtonElement>("apply").disabled = !form || !dirty();
    field<HTMLButtonElement>("apply").title = dirty() ? "Dựng lại video theo mẫu này thành bản mới; bản cũ vẫn giữ" : "Chưa đổi gì trong mẫu";
    field<HTMLButtonElement>("reset").hidden = busy || !dirty();
    field<HTMLButtonElement>("cancel").hidden = !busy;
    if (form && info) {
      const reuse = keepsVoice(info, form);
      field("voice-note").textContent = !dirty() ? ""
        : reuse ? "Kịch bản, giọng và tốc độ không đổi: dùng lại giọng đọc cũ, dựng nhanh hơn."
          : "Kịch bản, giọng hoặc tốc độ đã đổi: giọng sẽ được đọc lại.";
    }
    context.changed();
  }

  async function loadVoices(): Promise<void> {
    const select = field<HTMLSelectElement>("voice");
    if (select.options.length) return;
    try {
      const catalog = parseVoiceCatalog(await invoke<unknown>("voice_catalog"));
      select.replaceChildren(...voiceOptionGroups(catalog, null));
    } catch (error) {
      field("state").textContent = `Không tải được danh sách giọng: ${String(error).slice(0, 160)}`;
    }
  }

  async function loadLibrary(): Promise<void> {
    try {
      library = parseBackgrounds(await invoke<unknown>("product_backgrounds"));
    } catch {
      library = [];
    }
  }

  /** The background in use when the library does not have it: its size from a downscaled copy (the aspect is what matters). */
  async function measureCurrent(path: string, ticket: number): Promise<void> {
    if (library.some((entry) => entry.path.toLocaleLowerCase("en") === path.toLocaleLowerCase("en"))) return;
    const url = await images.url(path, PREVIEW_SIDE);
    if (!url || ticket !== token) return;
    const image = new Image();
    image.src = url;
    try {
      await image.decode();
    } catch {
      return;
    }
    if (ticket !== token || !image.naturalWidth) return;
    current = { id: CURRENT, extension: "", name: "Ảnh nền của bản này", width: image.naturalWidth, height: image.naturalHeight, path };
    renderForm();
  }

  async function addBackground(): Promise<void> {
    const [picked] = await invoke<string[]>("pick_product_files", { kind: "background" }).catch(() => [] as string[]);
    if (!picked || !form) return;
    field("background-hint").textContent = "Đang lưu ảnh nền vào kho…";
    try {
      const [added] = parseBackgrounds([await invoke<unknown>("product_background_add", { path: picked })]);
      await loadLibrary();
      if (added && form) {
        form.background = added.path;
        form.focus = CENTER;
      }
      renderForm();
    } catch (error) {
      field("background-hint").textContent = String(error).slice(0, 200);
    }
  }

  async function removeBackground(entry: LibraryBackground): Promise<void> {
    if (!form) return;
    // The image in use is not in the library: choosing another one is enough.
    if (entry.id === CURRENT) {
      form.background = null;
      renderForm();
      return;
    }
    field("background-hint").textContent = "Xóa ảnh khỏi kho ở trang Bán hàng. Ở đây chỉ chọn ảnh nền cho video này.";
  }

  function stopPolling(): void {
    window.clearInterval(polling);
    polling = 0;
  }

  async function poll(run: string, ticket: number): Promise<void> {
    let status;
    try {
      status = parseStatus(await invoke<unknown>("product_status", { outputDir: run }));
    } catch {
      return;
    }
    if (!status || ticket !== token || running !== run) return;
    field("state").textContent = status.message;
    if (status.state === "RUNNING") return;
    stopPolling();
    running = "";
    const video = status.videos.find((item) => item.ok && item.path);
    if (status.state !== "COMPLETED" || !video?.path) {
      field("state").textContent = status.state === "CANCELLED" ? "Đã hủy dựng lại; video đang sửa vẫn như cũ." : `Không dựng lại được: ${status.message}`;
      renderFoot();
      return;
    }
    await carry(video.path, (video as { reused_voice?: boolean }).reused_voice === true);
  }

  /** Save the draft for the new render and open it. */
  async function carry(path: string, reused: boolean): Promise<void> {
    const draft = context.draft();
    const name = form?.name || info?.spec.name || "Video bán hàng";
    const next: TemplateTarget = { kind: "product", outputPath: path, displayName: `${name} · video 1` };
    let warning = "";
    try {
      const loaded = await invoke<{ duration: number; width: number; height: number; fps?: number; has_audio: boolean }>("edit_project_load", { outputPath: path, kind: "product" });
      if (draft) {
        const before = outputDuration(draft.edit);
        const { edit, trimmed } = retargetEdit(draft.edit, loaded.duration, {
          path, title: next.displayName, width: loaded.width, height: loaded.height, fps: loaded.fps ?? 30, hasAudio: loaded.has_audio,
        });
        await invoke("edit_project_save", { outputPath: path, kind: "product", project: serializeProject(edit, draft.changes, draft.selected, draft.recent) });
        if (Math.abs(loaded.duration - draft.edit.duration) > 0.05) {
          warning = ` Video mới dài ${formatClock(loaded.duration)} (trước ${formatClock(draft.edit.duration)})`
            + (trimmed ? `: ${trimmed} phần cắt ghép, chèn, âm thanh hoặc chữ nằm ngoài độ dài mới đã được cắt bớt hoặc bỏ — hãy xem lại.` : `; bản sửa dài ${formatClock(outputDuration(edit))} (trước ${formatClock(before)}).`);
        }
      }
    } catch (error) {
      warning = ` Chưa chuyển được bản nháp chỉnh sửa sang video mới: ${String(error).slice(0, 160)}`;
    }
    notice = `Đã dựng lại theo mẫu mới thành bản mới (bản cũ vẫn giữ trong thư mục cũ). ${reused ? "Đã dùng lại giọng đọc cũ." : "Giọng đã được đọc lại."}${warning}`;
    await context.reopen(next);
  }

  async function apply(): Promise<void> {
    if (!form || !info || running || !dirty()) return;
    if (form.template !== "chi-chu" && !form.visuals.length) {
      field("state").textContent = "Mẫu này cần ảnh hoặc clip: thêm ở “Ảnh và clip” hoặc chọn mẫu “Chỉ chữ”.";
      return;
    }
    const built = buildRequest({
      info: { name: form.name.trim(), price: form.price.trim(), features: form.features, audience: "", notes: "" },
      voiceId: form.voiceId || null, scripts: [{ text: form.script, use: true }], visuals: form.visuals, music: form.music,
      volumePercent: form.musicVolume * 100, cpuOnly: context.cpuOnly(), outputRoot: null,
      background: chosenBackground() ? form.background : null, template: form.template, speed: form.speed, focus: form.focus,
      // the mastering level (and its AI) the earlier render had, unless changed here
      mastering: form.mastering, visionProvider: form.visionProvider,
    });
    // the sound, colours, CTA and "Làm sạch hình" of the earlier render, for the photos and clips the video now has
    const request = typeof built === "string" ? built : { ...built, ...rerenderOptions(form) };
    if (typeof request === "string") {
      field("state").textContent = request;
      return;
    }
    context.pause();
    await context.flush();
    field("state").textContent = "Đang bắt đầu dựng lại…";
    try {
      // Issue #1147: Bán hàng's cloud voice as the profile has it now (its narration is reused when it is the same voice)
      const run = await invoke<string>("product_render", { request: { ...request, reuseAudioFrom: info.run, ...toolVoice(loadVibiChoice(), "product") } });
      running = run;
      const ticket = token;
      stopPolling();
      polling = window.setInterval(() => void poll(run, ticket), POLL_MS);
      renderFoot();
      void poll(run, ticket);
    } catch (error) {
      field("state").textContent = `Không dựng lại được: ${String(error).slice(0, 240)}`;
    }
  }

  async function cancel(): Promise<void> {
    if (!running) return;
    field<HTMLButtonElement>("cancel").disabled = true;
    try {
      await invoke("product_cancel", { outputDir: running });
      field("state").textContent = "Đang dừng…";
    } catch (error) {
      field("state").textContent = String(error).slice(0, 200);
    } finally {
      field<HTMLButtonElement>("cancel").disabled = false;
    }
  }

  async function load(next: TemplateTarget, ticket: number): Promise<void> {
    field("state").textContent = notice || "Đang đọc mẫu của video…";
    notice = "";
    try {
      const [loaded] = await Promise.all([invoke<unknown>("product_spec", { outputPath: next.outputPath }), loadVoices(), loadLibrary()]);
      if (ticket !== token) return;
      info = parseProductSpec(loaded);
      if (!info) throw new Error("Không đọc được thông tin mẫu của video này");
      form = structuredClone(info.spec);
      current = null;
      if (field("state").textContent === "Đang đọc mẫu của video…") field("state").textContent = "";
      field("intro").textContent = `Video ${info.variant} của lần tạo này. Đổi mẫu, chữ, nền, giọng hoặc kịch bản rồi bấm “Áp dụng mẫu” để dựng lại thành bản mới; bản cũ vẫn giữ.`;
      renderForm();
      if (info.spec.background) void measureCurrent(info.spec.background, ticket);
    } catch (error) {
      if (ticket !== token) return;
      info = form = null;
      field("intro").textContent = "";
      field("state").textContent = String(error).slice(0, 240);
      renderFoot();
    }
  }

  // Inputs change the form; the preview follows.
  for (const name of ["name", "price", "script"] as const) {
    field<HTMLInputElement | HTMLTextAreaElement>(name).addEventListener("input", (event) => {
      if (!form) return;
      form[name] = (event.target as HTMLInputElement).value;
      renderFoot();
      card.update();
    });
  }
  field<HTMLTextAreaElement>("features").addEventListener("input", (event) => {
    if (!form) return;
    form.features = parseFeatures((event.target as HTMLTextAreaElement).value);
    renderFoot();
    card.update();
  });
  field<HTMLSelectElement>("voice").addEventListener("change", (event) => {
    if (form) form.voiceId = (event.target as HTMLSelectElement).value;
    renderFoot();
  });
  field<HTMLSelectElement>("speed").addEventListener("change", (event) => {
    if (form) form.speed = Number((event.target as HTMLSelectElement).value) || 1;
    renderFoot();
    card.update();
  });
  field<HTMLInputElement>("volume").addEventListener("input", (event) => {
    if (!form) return;
    form.musicVolume = Number((event.target as HTMLInputElement).value) / 100;
    field("volume-value").textContent = `${Math.round(form.musicVolume * 100)}%`;
    renderFoot();
  });
  field("music").addEventListener("click", async () => {
    const [picked] = await invoke<string[]>("pick_product_files", { kind: "music" }).catch(() => [] as string[]);
    if (picked && form) {
      form.music = picked;
      renderForm();
    }
  });
  field("music-clear").addEventListener("click", () => {
    if (form) form.music = null;
    renderForm();
  });
  field("media-add").addEventListener("click", async () => {
    const picked = await invoke<string[]>("pick_product_files", { kind: "media" }).catch(() => [] as string[]);
    if (!form || !picked.length) return;
    form.visuals = [...new Set([...form.visuals, ...picked])].slice(0, MAX_VISUALS);
    renderForm();
  });
  field<HTMLInputElement>("ducking").addEventListener("change", (event) => {
    if (form) form.ducking = (event.target as HTMLInputElement).checked;
    renderFoot();
  });
  field<HTMLSelectElement>("mastering").addEventListener("change", (event) => {
    const value = (event.target as HTMLSelectElement).value;
    if (form && isLevel(value)) form.mastering = value;
    renderFoot();
  });
  const colours = () => {
    if (!form) return;
    const chosen = lookOf(field<HTMLInputElement>("panel-color").value, field<HTMLInputElement>("accent-color").value);
    form.look = chosen;
    renderLook();
    renderFoot();
    card.update();
  };
  for (const name of ["panel-color", "accent-color"]) field(name).addEventListener("input", colours);
  field("colors-reset").addEventListener("click", () => {
    if (!form) return;
    form.look = null;
    renderLook();
    renderFoot();
    card.update();
  });
  const ctaChanged = (event: Event) => {
    if (!form) return;
    const on = field<HTMLInputElement>("cta").checked;
    const text = field<HTMLInputElement>("cta-text");
    // turned on: the label starts from the usual words, which can be changed
    if (on && event.target === field("cta") && !text.value.trim()) text.value = CTA_DEFAULT_TEXT;
    const position = field<HTMLSelectElement>("cta-position").value;
    form.cta = on ? { text: text.value, position: isCtaPosition(position) ? position : "bottom" } : null;
    renderLook();
    renderFoot();
    card.update();
  };
  for (const name of ["cta", "cta-position"]) field(name).addEventListener("change", ctaChanged);
  field("cta-text").addEventListener("input", ctaChanged);
  // #1168: when the price shows and Toàn màn hình's safe area keep the voice too
  const priceShown = () => {
    if (!form) return;
    const value = field<HTMLSelectElement>("price-display").value;
    form.priceDisplay = value === "ending" || value === "hidden" ? value : "always";
    form.safeArea = field<HTMLInputElement>("safe-area").checked;
    renderLook();
    renderFoot();
    card.update();
  };
  for (const name of ["price-display", "safe-area"]) field(name).addEventListener("change", priceShown);
  field("guide").addEventListener("change", () => card.update());
  // Hiệu ứng phụ đề (#1141): another style, colour, place or size keeps the voice
  wireSubtitleControls("tpl-subtitle", (next) => {
    if (!form) return;
    form.subtitles = next;
    renderLook();
    renderFoot();
    card.update();
  }, root);
  field("apply").addEventListener("click", () => void apply());
  field("cancel").addEventListener("click", () => void cancel());
  field("reset").addEventListener("click", () => {
    if (!info) return;
    form = structuredClone(info.spec);
    field("state").textContent = "";
    renderForm();
  });
  // The mock playback moves the cards and caption while the panel is open.
  window.setInterval(() => {
    if (shown && !document.hidden) card.update();
  }, TICK_MS);

  return {
    get busy() { return !!running; },
    begin(next) {
      target = next;
      token += 1;
      info = form = null;
      running = "";
      stopPolling();
      if (target.kind === "product") void load(target, token);
    },
    end() {
      token += 1;
      target = null;
      info = form = null;
      running = "";
      stopPolling();
      field("state").textContent = "";
    },
    render(next) {
      const was = shown;
      shown = next && target?.kind === "product";
      root.hidden = !shown;
      if (shown && !was) {
        card.reset();
        card.scale();
      }
      if (shown) card.update();
    },
    dirty,
  };
}
