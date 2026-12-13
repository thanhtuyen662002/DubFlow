/** The "Nguồn sản phẩm" dialog (#1111): the real Shopee / TikTok Shop page over its box, read only when the user
 * presses "Lưu sản phẩm vào dự án", a review of what was read, and "Dán link Affiliate từ Clipboard". On 1688 / Taobao
 * (#1112) the user searches by image with the page's own picker ("Mở thư mục ảnh mẫu" opens the project's photos), and
 * "Lấy từ khóa & video từ trang" reads the Chinese titles and intro videos the page shows. "Quét danh sách trên trang"
 * (#1133) reads every product card the page shows into Kho ứng viên, which the dialog lists, filters and marks (#1137:
 * one shop's listing per product, never merged by title). #1160: an address box (and Bán hàng's "Mở trang") opens a
 * pasted link, "Mở trang Shopee" / "Mở trang Affiliate" goes to the product's other Shopee page, and reading a Shopee
 * product page also offers its videos (the shop's and buyers'), buyers' reviews and buyers' photos. Saving never
 * empties a field the page already had unless the user empties it by hand in the review. Everything read is shown as
 * text or input values, never as HTML. */
import { confirmDialog } from "../../shell/confirm.ts";
import { copyText } from "../../shell/copy.ts";
import {
  AGENT_COVERED, AGENT_NOT_A_STORE, AGENT_OPENED, AGENT_SCAN_CLOSED, agentPageSite, agentScanReport, sitePlatform, type ListScan,
  badLinks, CANDIDATE_BADGES, CANDIDATE_SORTS, CANDIDATE_STATUSES, candidateFacts, candidateQuery, candidatesCount, clearedFields, extrasNote,
  FIRST_REVIEWS, firstPicks, firstVideoPicks, HUB_SITES, missingNote, NOT_A_HUB_PAGE, otherShopeePage, pageSite, parseCandidatePage, parseRead,
  parseScan, parseSource, readFacts, reviewFields, reviewLine, room, savedNote, scanNote, SEARCH_SUFFIXES, searchText, siteKind, sourceSavedNote,
  type Candidate, type HubFields, type HubSiteId, type PageFields, type PageKey, type ProductRead, type SourceRead,
} from "./model.ts";

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

const $ = <T extends HTMLElement>(selector: string): T => {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`Missing ${selector}`);
  return node;
};

/** What the dialog needs from the Bán hàng page. */
export type HubTarget = {
  /** The page's fields now (the review keeps them where the reading found nothing). */
  page(): PageFields;
  /** "Dự án đang mở: …" or that a project will be made. */
  projectLabel(): string;
  /** Reference photos the open project has. */
  references(): number;
  /** Put the fields on the page and save the project now: its folder, or "" when none could be made. An empty field
   * keeps what the page had, unless it is one of `cleared` (emptied by hand in the review). */
  save(fields: HubFields, cleared: readonly PageKey[]): Promise<string>;
  /** Show a change saved elsewhere (an MCP client) before the review reads the page's fields. */
  refresh(): Promise<void>;
  /** Open this SKU project in Bán hàng (Kho ứng viên's "Mở trang" on a product that has one): whether it is open. */
  openProject(dir: string): Promise<boolean>;
  /** Only the affiliate link, on the page and saved: the project's folder, or "". */
  saveLink(link: string): Promise<string>;
  /** The host's reply once photos joined the reference set. */
  referencesAdded(reply: unknown): void;
  /** The page saved now (a project is made when it holds something worth keeping): its folder, or "" (1688 / Taobao). */
  ensure(): Promise<string>;
  /** How many more photos/clips the Bán hàng page takes. */
  footageRoom(): number;
  /** The host's reply once Chinese keywords joined the project. */
  keywordsSaved(reply: unknown): void;
  /** The host's reply once intro videos joined `footage\`, with their paths. */
  footageAdded(reply: unknown, paths: readonly string[]): void;
  /** Search Khám phá for this text (the dialog has closed). */
  search(text: string): void;
};

/** The review's inputs, by the field name the reading reports when the page did not show it. */
const FIELDS: ReadonlyArray<{ key: Exclude<keyof HubFields, "platform" | "reviews">; id: string; missing: string }> = [
  { key: "name", id: "#affiliate-name", missing: "Tên sản phẩm" },
  { key: "price", id: "#affiliate-price", missing: "Giá" },
  { key: "shopName", id: "#affiliate-shop", missing: "Tên shop" },
  { key: "commission", id: "#affiliate-commission", missing: "Hoa hồng" },
  { key: "productUrl", id: "#affiliate-url", missing: "Link sản phẩm" },
  { key: "affiliateLink", id: "#affiliate-link", missing: "Link affiliate" },
  { key: "description", id: "#affiliate-description", missing: "Mô tả" },
];

export function mountAffiliateHub(invoke: Invoke, onWindowMoved: (listener: () => void) => void, target: HubTarget): {
  /** Open the dialog (on `site` when given, else where it was last). */
  open(site?: HubSiteId): Promise<void>;
  /** "Mở thư mục ảnh mẫu": the project's reference photos in Explorer. */
  openFolder(): Promise<void>;
  /** "Mở trang" (Bán hàng, #1160): open a pasted link in the dialog; "" when it opens, else why not. */
  openLink(link: string): Promise<string>;
  /** #1303: an agent's request (MCP, through the inbox) to open a Shopee / TikTok page here, shown, once. */
  agentOpen(url: string): Promise<Record<string, unknown>>;
  /** #1303: an agent's request to scan the page shown, the same read-only scan as "Quét danh sách trên trang". */
  agentScan(): Promise<Record<string, unknown>>;
  /** #1303: what the dialog shows, for an agent. */
  agentState(): Promise<Record<string, unknown>>;
} {
  const dialog = $("#affiliate-dialog");
  const box = $("#affiliate-view");
  const state = $("#affiliate-state");
  const review = $<HTMLFormElement>("#affiliate-review");
  const tabs = $("#affiliate-sites");
  const saveButton = $<HTMLButtonElement>("#affiliate-save");
  const pasteButton = $<HTMLButtonElement>("#affiliate-paste");
  const reviewSave = $<HTMLButtonElement>("#affiliate-review-save");
  const folderButton = $<HTMLButtonElement>("#affiliate-folder");
  const sourceButton = $<HTMLButtonElement>("#affiliate-source");
  const sourceReview = $<HTMLFormElement>("#affiliate-source-review");
  const sourceSave = $<HTMLButtonElement>("#affiliate-source-save");
  const suffixSelect = $<HTMLSelectElement>("#affiliate-suffix");
  const scanButton = $<HTMLButtonElement>("#affiliate-scan");
  const candidatesButton = $<HTMLButtonElement>("#affiliate-candidates-open");
  const candidatesPanel = $("#affiliate-candidates");
  const candidatesList = $("#affiliate-candidates-list");
  const moreButton = $<HTMLButtonElement>("#affiliate-candidates-more");
  const clearButton = $<HTMLButtonElement>("#affiliate-candidates-clear");
  const address = $<HTMLInputElement>("#affiliate-address");
  const goButton = $<HTMLButtonElement>("#affiliate-go");
  const otherButton = $<HTMLButtonElement>("#affiliate-other");
  const input = (id: string) => $<HTMLInputElement | HTMLTextAreaElement>(id);
  let site: HubSiteId = "shopee";
  /** What covers the page: the review of a Shopee / TikTok Shop product or of a 1688 / Taobao source page, or Kho ứng viên. */
  let reviewing: "" | "product" | "source" | "candidates" = "";
  let read: ProductRead | null = null;
  let source: SourceRead | null = null;
  let keywords: Array<{ text: string; use: boolean }> = [];
  let videoPicks = new Set<string>();
  let picks = new Set<string>();
  /** #1160: the Shopee videos and buyers' reviews (by their place in the reading) ticked in the review. */
  let pageVideoPicks = new Set<string>();
  let reviewPicks = new Set<number>();
  /** The review's first values: a field shown with a value and saved empty was emptied by the user. */
  let shownValues: Partial<PageFields> = {};
  let returnFocus: HTMLElement | null = null;

  function say(text: string, kind: "" | "error" | "ok" = ""): void {
    state.textContent = text;
    state.dataset.kind = kind;
  }

  function bounds(): Record<string, number> {
    const rect = box.getBoundingClientRect();
    return { x: Math.round(rect.left), y: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) };
  }
  function syncBounds(): void {
    if (dialog.hidden || reviewing) return;
    invoke("affiliate_view_bounds", bounds()).catch(() => undefined);
  }
  const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(syncBounds);
  window.addEventListener("resize", syncBounds);
  onWindowMoved(syncBounds);
  const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => resolve(null)));

  function renderTabs(): void {
    tabs.replaceChildren(...HUB_SITES.map((item) => {
      const tab = document.createElement("button");
      tab.type = "button";
      tab.className = "affiliate-tab";
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", String(item.id === site));
      tab.textContent = item.label;
      tab.title = item.hint;
      tab.disabled = Boolean(reviewing);
      tab.addEventListener("click", () => void openSite(item.id));
      return tab;
    }));
    // Shopee / TikTok Shop pages are saved as the product; 1688 / Taobao pages give keywords and intro videos.
    const sourcePage = siteKind(site) === "source";
    pasteButton.hidden = saveButton.hidden = scanButton.hidden = sourcePage;
    folderButton.hidden = sourceButton.hidden = !sourcePage;
    for (const button of [saveButton, sourceButton, folderButton, scanButton, candidatesButton, $<HTMLButtonElement>("#affiliate-back"),
      $<HTMLButtonElement>("#affiliate-reload"), goButton, otherButton]) {
      button.disabled = Boolean(reviewing);
    }
    address.disabled = Boolean(reviewing);
  }

  /** A tab's start page, or `url` (a page of the allowlists, checked again by the host) on that tab: the page opened, or
   * "" when it did not open (the status line says why). */
  async function openSite(id: HubSiteId, url = ""): Promise<string> {
    site = id;
    await showPage();
    const hint = HUB_SITES.find((item) => item.id === id)?.hint ?? "";
    say(url ? `Đang mở ${url}` : hint);
    try {
      const opened = await invoke<unknown>("affiliate_view_open", { site: id, ...bounds(), ...(url ? { url } : {}) });
      if (url) say(hint);
      return typeof opened === "string" && opened ? opened : url || "about:blank";
    } catch (error) {
      say(`Không mở được trang: ${String(error).replace(/^Error: /, "").slice(0, 300)}`, "error");
      return "";
    }
  }

  /** "Mở trang Shopee" / "Mở trang Affiliate" for the link in the address box and the project's product name. */
  function showOther(): void {
    const other = otherShopeePage(address.value.trim(), target.page().name);
    otherButton.hidden = !other;
    if (other) {
      otherButton.textContent = other.label;
      otherButton.title = other.title;
    }
  }

  /** Back to the page from the review. */
  async function showPage(): Promise<void> {
    const wasReviewing = reviewing;
    reviewing = "";
    review.hidden = true;
    sourceReview.hidden = true;
    candidatesPanel.hidden = true;
    box.hidden = false;
    renderTabs();
    if (!wasReviewing) return;
    await nextFrame();
    await invoke("affiliate_view_show", bounds()).catch(() => undefined);
  }

  async function open(next?: HubSiteId, url = ""): Promise<string> {
    if (!dialog.hidden) {
      if (reviewing) return "";
      if (url) return await openSite(next ?? site, url);
      if (next && next !== site) return await openSite(next);
      return "";
    }
    if (next) site = next;
    // The address box starts with the product's link (Bán hàng's "Link sản phẩm"), ready to open or switch.
    address.value = url || target.page().productUrl;
    showOther();
    returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog.hidden = false;
    reviewing = "";
    review.hidden = true;
    sourceReview.hidden = true;
    candidatesPanel.hidden = true;
    box.hidden = false;
    renderTabs();
    await nextFrame();
    observer?.observe(box);
    const opened = await openSite(site, url);
    (tabs.querySelector<HTMLButtonElement>("[aria-selected='true']") ?? saveButton).focus();
    return opened;
  }

  /** The address box, Bán hàng's "Mở trang": a pasted page of the allowlists, on its tab; "" when it opens, else why not. */
  async function openLink(value: string): Promise<string> {
    const url = value.trim();
    const at = pageSite(url);
    if (!at) return NOT_A_HUB_PAGE;
    address.value = url;
    showOther();
    await open(at, url);
    return "";
  }

  async function go(): Promise<void> {
    if (reviewing) return;
    if (!address.value.trim()) {
      say("Dán link trang sản phẩm (Shopee, Shopee Affiliate, TikTok Shop, 1688 hoặc Taobao) vào ô rồi bấm “Mở”.", "error");
      return;
    }
    const problem = await openLink(address.value);
    if (problem) say(problem, "error");
  }
  goButton.addEventListener("click", () => void go());
  address.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    void go();
  });
  address.addEventListener("input", showOther);
  otherButton.addEventListener("click", () => {
    const other = otherShopeePage(address.value.trim(), target.page().name);
    const at = other && pageSite(other.url);
    if (other && at && !reviewing) void open(at, other.url);
  });

  function close(): void {
    if (dialog.hidden) return;
    dialog.hidden = true;
    observer?.disconnect();
    reviewing = "";
    void invoke("affiliate_view_close").catch(() => undefined);
    if (returnFocus?.isConnected) returnFocus.focus();
  }

  function fields(): HubFields {
    const value = (id: string) => input(id).value.trim();
    return {
      platform: read?.platform ?? (site.startsWith("tiktok") ? "tiktok_shop" : "shopee"),
      name: value("#affiliate-name"), price: value("#affiliate-price"), description: input("#affiliate-description").value.trim(),
      shopName: value("#affiliate-shop"), commission: value("#affiliate-commission"),
      productUrl: value("#affiliate-url"), affiliateLink: value("#affiliate-link"),
    };
  }

  function showLinkProblems(): string[] {
    const problems = badLinks(fields());
    $("#affiliate-link-state").textContent = problems.join(" ");
    input("#affiliate-url").setAttribute("aria-invalid", String(problems.some((text) => text.startsWith("Link sản phẩm"))));
    input("#affiliate-link").setAttribute("aria-invalid", String(problems.some((text) => text.startsWith("Link affiliate"))));
    return problems;
  }

  /** A field the page did not show and that is still empty is marked for the user to type. */
  function markMissing(): void {
    for (const item of FIELDS) {
      const label = input(item.id).closest("label");
      if (label) label.dataset.missing = String(Boolean(read?.missing.includes(item.missing)) && !input(item.id).value.trim());
    }
  }

  function renderPhotos(): void {
    const shopPhotos = read?.images.length ?? 0;
    // The shop's photos, then buyers' photos in their reviews (#1160; none ticked at first).
    const images = [...(read?.images ?? []), ...(read?.buyerPhotos ?? [])];
    const free = room(target.references());
    $("#affiliate-photos-room").textContent = !images.length
      ? "Trang không hiện ảnh sản phẩm nào trên máy chủ ảnh được phép; bạn có thể thêm ảnh mẫu từ máy ở trang Bán hàng."
      : free ? `Chọn tối đa ${free} ảnh (dự án giữ tối đa 10 ảnh mẫu). Ảnh được tải từ máy chủ ảnh của Shopee/TikTok, không dùng cookie.`
        + (read?.buyerPhotos.length ? ` ${read.buyerPhotos.length} ảnh cuối là ảnh người mua chụp trong đánh giá.` : "")
        : "Dự án đã đủ 10 ảnh mẫu; hãy bỏ bớt ảnh cũ ở trang Bán hàng nếu muốn thêm.";
    $("#affiliate-photos").replaceChildren(...images.map((url, index) => {
      const what = index < shopPhotos ? `Ảnh ${index + 1}` : `Ảnh người mua ${index - shopPhotos + 1}`;
      const row = document.createElement("li");
      const label = document.createElement("label");
      label.className = "affiliate-photo";
      const tick = document.createElement("input");
      tick.type = "checkbox";
      tick.checked = picks.has(url);
      tick.disabled = !tick.checked && picks.size >= free;
      tick.setAttribute("aria-label", what);
      tick.addEventListener("change", () => {
        if (tick.checked) picks.add(url);
        else picks.delete(url);
        renderPhotos();
      });
      const image = document.createElement("img");
      image.alt = `${what} trên trang`;
      image.loading = "lazy";
      image.referrerPolicy = "no-referrer";
      image.draggable = false;
      image.src = url;
      label.title = url;
      label.append(tick, image);
      row.append(label);
      return row;
    }));
  }

  /** #1160: the Shopee videos the page holds, the shop's own first. */
  function renderPageVideos(): void {
    const videos = read?.videos ?? [];
    const free = Math.min(5, target.footageRoom());
    $("#affiliate-page-videos-room").textContent = read?.platform !== "shopee" ? "Chỉ lấy được video trên trang sản phẩm Shopee."
      : !videos.length ? "Trang chưa hiện video nào trên máy chủ video của Shopee: bấm phát video của sản phẩm (và video trong phần Đánh giá) rồi đọc lại."
        : free ? `Chọn tối đa ${free} video. Video tải từ máy chủ video của Shopee, không dùng cookie, tối đa 300 MB mỗi video.`
          : "Trang Bán hàng đã đủ 30 ảnh/clip; hãy bỏ bớt trước khi thêm video.";
    let shop = 0;
    let buyer = 0;
    $("#affiliate-page-videos").replaceChildren(...videos.map((video) => {
      const row = document.createElement("li");
      const label = document.createElement("label");
      const tick = document.createElement("input");
      tick.type = "checkbox";
      tick.checked = pageVideoPicks.has(video.url);
      tick.disabled = !tick.checked && pageVideoPicks.size >= free;
      tick.addEventListener("change", () => {
        if (tick.checked) pageVideoPicks.add(video.url);
        else pageVideoPicks.delete(video.url);
        renderPageVideos();
      });
      const name = document.createElement("span");
      const file = decodeURIComponent(new URL(video.url).pathname.split("/").pop() ?? "").slice(0, 60);
      name.textContent = `${video.buyer ? `Video người mua ${++buyer}` : `Video của shop ${++shop}`}: ${new URL(video.url).hostname}/…/${file}`;
      label.title = video.url;
      label.append(tick, name);
      row.append(label);
      return row;
    }));
  }

  /** #1160: buyers' reviews, without their names; the ticked ones join "Mô tả sản phẩm". */
  function renderReviews(): void {
    const reviews = read?.reviews ?? [];
    $("#affiliate-reviews-room").textContent = reviews.length
      ? "Đánh giá được chọn thêm vào “Mô tả sản phẩm” (không kèm tên người mua); AI dùng làm tư liệu khi viết kịch bản ở bước 4."
      : "Trang chưa hiện đánh giá nào: cuộn tới phần Đánh giá sản phẩm (có thể lọc “Có Hình Ảnh / Video”) rồi đọc lại.";
    $("#affiliate-reviews").replaceChildren(...reviews.map((review, index) => {
      const row = document.createElement("li");
      const label = document.createElement("label");
      const tick = document.createElement("input");
      tick.type = "checkbox";
      tick.checked = reviewPicks.has(index);
      tick.setAttribute("aria-label", `Đánh giá ${index + 1}`);
      tick.addEventListener("change", () => {
        if (tick.checked) reviewPicks.add(index);
        else reviewPicks.delete(index);
      });
      const said = document.createElement("span");
      said.textContent = reviewLine(review).slice(2) + (review.media ? " (có ảnh/video)" : "");
      label.append(tick, said);
      row.append(label);
      return row;
    }));
  }

  function startReview(found: ProductRead): void {
    read = found;
    const values = reviewFields(found, target.page());
    for (const item of FIELDS) input(item.id).value = values[item.key];
    shownValues = { ...values };
    picks = firstPicks(found.images, target.references());
    pageVideoPicks = found.platform === "shopee" ? firstVideoPicks(found.videos, target.footageRoom()) : new Set();
    reviewPicks = new Set(found.reviews.slice(0, FIRST_REVIEWS).map((_, index) => index));
    $("#affiliate-missing").textContent = [missingNote(found), readFacts(found)].filter(Boolean).join(" ");
    $("#affiliate-target").textContent = target.projectLabel();
    markMissing();
    showLinkProblems();
    renderPhotos();
    renderPageVideos();
    renderReviews();
    reviewing = "product";
    box.hidden = true;
    review.hidden = false;
    renderTabs();
    input("#affiliate-name").focus();
  }

  saveButton.addEventListener("click", async () => {
    saveButton.disabled = true;
    say("Đang đọc thông tin trang đang hiện…");
    try {
      const found = parseRead(await invoke<unknown>("affiliate_read"));
      if (!found) throw new Error("Không đọc được thông tin sản phẩm trên trang");
      // The review starts from the project as saved now (an MCP client may have changed it meanwhile).
      await target.refresh().catch(() => undefined);
      await invoke("affiliate_view_hide").catch(() => undefined);
      say("");
      startReview(found);
    } catch (error) {
      say(String(error).replace(/^Error: /, "").slice(0, 300), "error");
      saveButton.disabled = Boolean(reviewing);
    }
  });

  pasteButton.addEventListener("click", async () => {
    pasteButton.disabled = true;
    try {
      const link = await invoke<string>("affiliate_clipboard_link");
      if (reviewing === "product") {
        input("#affiliate-link").value = link;
        markMissing();
        showLinkProblems();
        say(`Đã dán link affiliate: ${link}`, "ok");
      } else {
        const dir = await target.saveLink(link);
        say(dir ? `Đã lưu link affiliate vào dự án: ${link}`
          : `Đã dán ${link} vào ô Link affiliate của trang Bán hàng; nhập tên sản phẩm hoặc mã SKU để tạo dự án.`, "ok");
      }
    } catch (error) {
      say(String(error).replace(/^Error: /, "").slice(0, 300), "error");
    } finally {
      pasteButton.disabled = false;
    }
  });

  for (const item of FIELDS) input(item.id).addEventListener("input", () => {
    markMissing();
    if (item.key === "productUrl" || item.key === "affiliateLink") showLinkProblems();
  });

  review.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (showLinkProblems().length) return;
    const reviews = (read?.reviews ?? []).filter((_, index) => reviewPicks.has(index));
    const values: HubFields = { ...fields(), ...(reviews.length ? { reviews } : {}) };
    reviewSave.disabled = true;
    say("Đang lưu vào dự án…");
    try {
      const dir = await target.save(values, clearedFields(shownValues, values));
      if (!dir) {
        say("Chưa tạo được dự án: hãy nhập tên sản phẩm hoặc mã SKU rồi lưu lại.", "error");
        return;
      }
      const urls = [...picks].slice(0, room(target.references()));
      let added = 0;
      let failed: Array<{ error: string }> = [];
      if (urls.length) {
        say(`Đang tải ${urls.length} ảnh mẫu từ máy chủ ảnh…`);
        const reply = await invoke<Record<string, unknown>>("product_reference_fetch", { dir, urls });
        target.referencesAdded(reply);
        added = typeof reply.added === "number" ? reply.added : 0;
        failed = (Array.isArray(reply.failed) ? reply.failed : []).map((item) => ({ error: String((item as Record<string, unknown>)?.error ?? "").slice(0, 200) }));
      }
      // #1160: the Shopee videos the user kept join footage\ (checked against the reference photos before a render).
      const videoUrls = read?.platform === "shopee" ? [...pageVideoPicks].slice(0, Math.min(5, target.footageRoom())) : [];
      let videosAdded = 0;
      let videoFailed: Array<{ error: string }> = [];
      if (videoUrls.length) {
        say(`Đang tải ${videoUrls.length} video từ máy chủ video của Shopee (tối đa 300 MB mỗi video)…`);
        try {
          const reply = await invoke<Record<string, unknown>>("product_footage_fetch",
            { dir, urls: videoUrls, origin: "shopee", pageUrl: values.productUrl || read?.productUrl || "" });
          const paths = (Array.isArray(reply.added) ? reply.added : []).filter((item): item is string => typeof item === "string");
          videosAdded = paths.length;
          videoFailed = (Array.isArray(reply.failed) ? reply.failed : []).map((item) => ({ error: String((item as Record<string, unknown>)?.error ?? "").slice(0, 200) }));
          target.footageAdded(reply, paths);
        } catch (error) {
          videoFailed = [{ error: String(error).replace(/^Error: /, "").slice(0, 200) }];
        }
      }
      say([savedNote(values.name, added, failed, urls.length), extrasNote(reviews.length, videosAdded, videoFailed, videoUrls.length)].filter(Boolean).join(" "),
        failed.length || videoFailed.length ? "error" : "ok");
      if (values.productUrl) address.value = values.productUrl;
      showOther();
      await showPage();
    } catch (error) {
      say(`Chưa lưu được: ${String(error).replace(/^Error: /, "").slice(0, 300)}`, "error");
    } finally {
      reviewSave.disabled = false;
    }
  });

  // ---- 1688 / Taobao (#1112): search by image, then keywords and intro videos -------------------------------

  async function openFolder(): Promise<void> {
    const dir = await target.ensure();
    if (!dir) {
      say("Chưa có dự án: hãy nhập tên sản phẩm hoặc mã SKU ở trang Bán hàng và thêm ảnh mẫu, rồi mở lại thư mục.", "error");
      return;
    }
    try {
      await invoke("product_reference_folder", { dir });
      say(target.references()
        ? "Đã mở thư mục ảnh mẫu. Trên trang, bấm biểu tượng máy ảnh ở ô tìm kiếm rồi chọn ảnh từ thư mục này, hoặc kéo ảnh vào trang."
        : "Đã mở thư mục ảnh mẫu nhưng dự án chưa có ảnh mẫu: thêm ảnh ở trang Bán hàng (“Thêm ảnh mẫu…”) hoặc lưu từ trang Shopee / TikTok Shop.", "ok");
    } catch (error) {
      say(`Không mở được thư mục ảnh mẫu: ${String(error).replace(/^Error: /, "").slice(0, 200)}`, "error");
    }
  }

  /** The first ticked keyword with the chosen suffix, as Khám phá will search it. */
  function searchFor(): string {
    const first = keywords.find((item) => item.use && item.text.trim());
    return first ? searchText(first.text, suffixSelect.value) : "";
  }

  function showSearch(): void {
    const text = searchFor();
    $("#affiliate-search-preview").textContent = text ? `Khám phá sẽ tìm: ${text}` : "Chọn một từ khóa để tìm trên Khám phá.";
    $<HTMLButtonElement>("#affiliate-source-search").disabled = !text;
  }

  function renderKeywords(): void {
    $("#affiliate-keywords").replaceChildren(...keywords.map((item, index) => {
      const row = document.createElement("li");
      const tick = document.createElement("input");
      tick.type = "checkbox";
      tick.checked = item.use;
      tick.setAttribute("aria-label", `Dùng từ khóa ${index + 1}`);
      tick.addEventListener("change", () => {
        item.use = tick.checked;
        showSearch();
      });
      const text = document.createElement("input");
      text.type = "text";
      text.maxLength = 100;
      text.lang = "zh";
      text.value = item.text;
      text.setAttribute("aria-label", `Từ khóa ${index + 1}`);
      text.addEventListener("input", () => {
        item.text = text.value;
        showSearch();
      });
      row.append(tick, text);
      return row;
    }));
    showSearch();
  }

  function renderVideos(): void {
    const videos = source?.videos ?? [];
    const free = Math.min(5, target.footageRoom());
    $("#affiliate-videos-room").textContent = !videos.length
      ? "Trang không hiện video giới thiệu nào trên alicdn.com / cloud.video.taobao.com (hãy bấm phát video trên trang rồi đọc lại)."
      : free ? `Chọn tối đa ${free} video. Video tải từ alicdn.com / cloud.video.taobao.com, không dùng cookie, tối đa 300 MB mỗi video.`
        : "Trang Bán hàng đã đủ 30 ảnh/clip; hãy bỏ bớt trước khi thêm video.";
    $("#affiliate-videos").replaceChildren(...videos.map((url, index) => {
      const row = document.createElement("li");
      const label = document.createElement("label");
      const tick = document.createElement("input");
      tick.type = "checkbox";
      tick.checked = videoPicks.has(url);
      tick.disabled = !tick.checked && videoPicks.size >= free;
      tick.addEventListener("change", () => {
        if (tick.checked) videoPicks.add(url);
        else videoPicks.delete(url);
        renderVideos();
      });
      const name = document.createElement("span");
      const parsed = new URL(url);
      name.textContent = `Video ${index + 1}: ${parsed.hostname}/…/${decodeURIComponent(parsed.pathname.split("/").pop() ?? "").slice(0, 60)}`;
      label.title = url;
      label.append(tick, name);
      row.append(label);
      return row;
    }));
  }

  function startSourceReview(found: SourceRead): void {
    source = found;
    keywords = found.keywords.map((text) => ({ text, use: true }));
    videoPicks = new Set(found.videos.slice(0, Math.min(5, target.footageRoom())));
    const platform = found.platform === "1688" ? "1688" : "Taobao";
    $("#affiliate-source-target").textContent = target.projectLabel();
    $("#affiliate-source-note").textContent = found.keywords.length
      ? `Đã đọc ${found.keywords.length} tiêu đề tiếng Trung và ${found.videos.length} video trên trang ${platform}. Bỏ chọn hoặc sửa trước khi lưu.`
      : `Trang ${platform} không hiện tiêu đề tiếng Trung nào; hãy mở trang chi tiết sản phẩm rồi đọc lại.`;
    renderKeywords();
    renderVideos();
    reviewing = "source";
    box.hidden = true;
    sourceReview.hidden = false;
    renderTabs();
    (sourceReview.querySelector<HTMLInputElement>("input") ?? sourceSave).focus();
  }

  suffixSelect.replaceChildren(...SEARCH_SUFFIXES.map((suffix) => {
    const option = document.createElement("option");
    option.value = suffix;
    option.textContent = suffix;
    option.lang = "zh";
    return option;
  }));
  suffixSelect.addEventListener("change", showSearch);

  folderButton.addEventListener("click", () => void openFolder());

  sourceButton.addEventListener("click", async () => {
    sourceButton.disabled = true;
    say("Đang đọc tiêu đề và video trang đang hiện…");
    try {
      const found = parseSource(await invoke<unknown>("affiliate_source_read"));
      if (!found) throw new Error("Không đọc được trang 1688 / Taobao");
      await invoke("affiliate_view_hide").catch(() => undefined);
      say("");
      startSourceReview(found);
    } catch (error) {
      say(String(error).replace(/^Error: /, "").slice(0, 300), "error");
      sourceButton.disabled = Boolean(reviewing);
    }
  });

  $("#affiliate-source-search").addEventListener("click", () => {
    const text = searchFor();
    if (!text) return;
    close();
    target.search(text);
  });

  sourceReview.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!source) return;
    const kept = [...new Set(keywords.filter((item) => item.use).map((item) => item.text.replace(/\s+/g, " ").trim()).filter(Boolean))].slice(0, 10);
    const urls = [...videoPicks].slice(0, Math.min(5, target.footageRoom()));
    if (!kept.length && !urls.length) {
      say("Chọn ít nhất một từ khóa hoặc một video để lưu.", "error");
      return;
    }
    sourceSave.disabled = true;
    say("Đang lưu vào dự án…");
    try {
      const dir = await target.ensure();
      if (!dir) {
        say("Chưa có dự án: hãy nhập tên sản phẩm hoặc mã SKU ở trang Bán hàng rồi lưu lại.", "error");
        return;
      }
      if (kept.length) target.keywordsSaved(await invoke<unknown>("product_project_keywords", { dir, keywords: kept }));
      let added: string[] = [];
      let failed: Array<{ error: string }> = [];
      if (urls.length) {
        say(`Đang tải ${urls.length} video giới thiệu (tối đa 300 MB mỗi video)…`);
        const reply = await invoke<Record<string, unknown>>("product_footage_fetch", { dir, urls, origin: source.platform, pageUrl: source.pageUrl });
        added = (Array.isArray(reply.added) ? reply.added : []).filter((item): item is string => typeof item === "string");
        failed = (Array.isArray(reply.failed) ? reply.failed : []).map((item) => ({ error: String((item as Record<string, unknown>)?.error ?? "").slice(0, 200) }));
        target.footageAdded(reply, added);
      }
      say(sourceSavedNote(kept.length, added.length, failed, urls.length), failed.length ? "error" : "ok");
      await showPage();
    } catch (error) {
      say(`Chưa lưu được: ${String(error).replace(/^Error: /, "").slice(0, 300)}`, "error");
    } finally {
      sourceSave.disabled = false;
    }
  });

  // ---- Quét danh sách trên trang and Kho ứng viên (#1133) -----------------------------------------------------

  /** The scan the button runs; `agent` (#1303): an agent asked for it, which the status line and the host's last-scan
   * record say. Throws with the reason shown. */
  async function runScan(agent: boolean): Promise<ListScan> {
    scanButton.disabled = true;
    say(`${agent ? "Agent (Claude) yêu cầu quét qua MCP: " : ""}Đang quét các thẻ sản phẩm trang đang hiện… (chỉ đọc, không bấm hay cuộn trang)`);
    try {
      const scan = parseScan(await invoke<unknown>("affiliate_list_scan", agent ? { agent: true } : {}));
      if (!scan) throw new Error("Không đọc được kết quả quét");
      say(`${agent ? "Agent (Claude) đã quét trang qua MCP. " : ""}${scanNote(scan)}`, scan.remaining ? "error" : "ok");
      return scan;
    } catch (error) {
      say(String(error).replace(/^Error: /, "").slice(0, 300), "error");
      throw error;
    } finally {
      scanButton.disabled = Boolean(reviewing);
    }
  }
  scanButton.addEventListener("click", () => void runScan(false).catch(() => undefined));

  // ---- An agent's requests (#1303, ADR-0065 amendment): open a page, scan the page shown, say what is shown --------
  // Never a scroll, click or fetch on the page: the user scrolls; the scan is the button's own.

  async function agentOpen(url: string): Promise<Record<string, unknown>> {
    const at = agentPageSite(url);
    if (!at) return { state: "REJECTED", message: "Agent chỉ được mở trang https của Shopee, Shopee Affiliate, TikTok Shop hoặc TikTok Creator Center." };
    if (!dialog.hidden && reviewing) return { state: "REJECTED", message: AGENT_COVERED };
    address.value = url;
    showOther();
    const opened = await open(at, url);
    if (!opened) return { state: "FAILED", message: state.textContent || "Không mở được trang" };
    say(AGENT_OPENED, "ok");
    return { state: "ANSWERED", message: "DubFlow đã mở trang trong Nguồn sản phẩm; người dùng cuộn trang trước khi quét.", url: opened,
      platform: sitePlatform(at) };
  }

  async function agentScan(): Promise<Record<string, unknown>> {
    if (dialog.hidden) return { state: "FAILED", message: AGENT_SCAN_CLOSED };
    if (reviewing) return { state: "FAILED", message: AGENT_COVERED };
    if (siteKind(site) !== "product") return { state: "FAILED", message: AGENT_NOT_A_STORE };
    try {
      return agentScanReport(await runScan(true));
    } catch (error) {
      const reason = String(error).replace(/^Error: /, "").slice(0, 300);
      return { state: "FAILED", message: `${reason} Hãy mở trang tìm kiếm hoặc danh sách sản phẩm, cuộn để trang hiện các thẻ sản phẩm, rồi quét lại.`.slice(0, 400) };
    }
  }

  async function agentState(): Promise<Record<string, unknown>> {
    const view = dialog.hidden ? null : await invoke<Record<string, unknown>>("affiliate_view_state").catch(() => null);
    const open = Boolean(view && view.open === true);
    return { state: "ANSWERED", window_open: !dialog.hidden, page_shown: open && !reviewing,
      url: open && typeof view?.url === "string" ? view.url : "", platform: open && typeof view?.platform === "string" ? view.platform : "",
      readable: open && view?.readable === true };
  }

  const platformFilter = $<HTMLSelectElement>("#affiliate-candidates-platform");
  const statusFilter = $<HTMLSelectElement>("#affiliate-candidates-status");
  const rateFilter = $<HTMLInputElement>("#affiliate-candidates-rate");
  const badgeFilter = $<HTMLSelectElement>("#affiliate-candidates-badge");
  const xtraFilter = $<HTMLInputElement>("#affiliate-candidates-xtra");
  const keywordFilter = $<HTMLInputElement>("#affiliate-candidates-keyword");
  const sortFilter = $<HTMLSelectElement>("#affiliate-candidates-sort");
  statusFilter.append(...CANDIDATE_STATUSES.map((status) => new Option(status.label, status.id)));
  badgeFilter.replaceChildren(new Option("Tất cả", "all"), ...CANDIDATE_BADGES.map((badge) => new Option(badge.label, badge.id)));
  sortFilter.replaceChildren(...CANDIDATE_SORTS.map((sort) => new Option(sort.label, sort.id)));
  let shown: Candidate[] = [];
  let loading = 0;

  function candidateRow(item: Candidate): HTMLLIElement {
    const row = document.createElement("li");
    row.className = "affiliate-candidate";
    row.dataset.status = item.status;
    const photo = document.createElement("img");
    photo.className = "affiliate-candidate-photo";
    photo.alt = "";
    photo.loading = "lazy";
    photo.referrerPolicy = "no-referrer";
    photo.draggable = false;
    if (item.imageUrl) photo.src = item.imageUrl;
    const body = document.createElement("div");
    body.className = "affiliate-candidate-body";
    const title = document.createElement("span");
    title.className = "affiliate-candidate-title";
    title.textContent = item.title || item.productUrl;
    title.title = item.title;
    const facts = document.createElement("span");
    facts.className = "affiliate-candidate-facts";
    facts.textContent = candidateFacts(item);
    facts.title = facts.textContent;
    body.append(title, facts);
    if (item.note || item.projectDir) {
      const note = document.createElement("span");
      note.className = "affiliate-candidate-note";
      note.textContent = [item.note, item.projectDir && `Dự án: ${item.projectDir}`].filter(Boolean).join(" · ");
      note.title = note.textContent;
      body.append(note);
    }
    const tools = document.createElement("div");
    tools.className = "affiliate-candidate-tools";
    const status = document.createElement("select");
    status.setAttribute("aria-label", `Trạng thái của ${item.title || "sản phẩm"}`);
    status.append(...CANDIDATE_STATUSES.map((choice) => new Option(choice.label, choice.id, false, choice.id === item.status)));
    status.addEventListener("change", async () => {
      status.disabled = true;
      try {
        await invoke("affiliate_candidates_mark", { keys: [item.candidateKey], status: status.value });
        item.status = status.value as Candidate["status"];
        row.dataset.status = item.status;
        say(`Đã đánh dấu “${(item.title || "sản phẩm").slice(0, 60)}” là ${CANDIDATE_STATUSES.find((choice) => choice.id === item.status)?.label}.`, "ok");
      } catch (error) {
        status.value = item.status;
        say(`Chưa đánh dấu được: ${String(error).replace(/^Error: /, "").slice(0, 200)}`, "error");
      } finally {
        status.disabled = false;
      }
    });
    const visit = document.createElement("button");
    visit.type = "button";
    visit.className = "btn";
    visit.textContent = "Mở trang";
    visit.title = item.projectDir
      ? `Mở ${item.productUrl} trong khung này và mở dự án ${item.projectDir} ở Bán hàng`
      : `Mở ${item.productUrl} trong khung này`;
    visit.addEventListener("click", async () => {
      await showPage();
      say(`Đang mở ${item.productUrl}`);
      try {
        await invoke("affiliate_view_go", { url: item.productUrl });
        // A product with a SKU project: "Lưu sản phẩm vào dự án" then saves into that project.
        if (item.projectDir && await target.openProject(item.projectDir)) {
          say(`Đã mở trang sản phẩm và dự án ${item.projectDir} ở Bán hàng.`, "ok");
        }
      } catch (error) {
        say(`Không mở được trang sản phẩm: ${String(error).replace(/^Error: /, "").slice(0, 200)}`, "error");
      }
    });
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "btn";
    copy.textContent = "Sao chép link";
    copy.addEventListener("click", async () => {
      const copied = await copyText(item.productUrl, { clipboard: navigator.clipboard ?? null });
      copy.textContent = copied ? "Đã sao chép" : "Không sao chép được";
      window.setTimeout(() => { copy.textContent = "Sao chép link"; }, 1600);
    });
    tools.append(status, visit, copy);
    row.append(photo, body, tools);
    return row;
  }

  /** The list again from the first page (`more`: the next page after what is shown). */
  async function loadCandidates(more = false): Promise<void> {
    const ticket = ++loading;
    const filters = { platform: platformFilter.value, status: statusFilter.value, minRate: rateFilter.value, badge: badgeFilter.value,
      xtra: xtraFilter.checked, keyword: keywordFilter.value, sort: sortFilter.value };
    moreButton.disabled = true;
    try {
      const page = parseCandidatePage(await invoke<unknown>("affiliate_candidates_list", { query: candidateQuery(filters, more ? shown.length : 0) }));
      if (ticket !== loading) return;
      shown = more ? [...shown, ...page.items] : page.items;
      if (more) candidatesList.append(...page.items.map(candidateRow));
      else candidatesList.replaceChildren(...page.items.map(candidateRow));
      $("#affiliate-candidates-count").textContent = candidatesCount(page, shown.length)
        + (page.skipped ? ` · ${page.skipped} dòng hỏng trong kho bị bỏ qua` : "");
      moreButton.hidden = !page.hasMore;
      clearButton.disabled = !page.totalCount;
    } catch (error) {
      if (ticket === loading) say(`Không đọc được Kho ứng viên: ${String(error).replace(/^Error: /, "").slice(0, 200)}`, "error");
    } finally {
      if (ticket === loading) moreButton.disabled = false;
    }
  }

  candidatesButton.addEventListener("click", async () => {
    await invoke("affiliate_view_hide").catch(() => undefined);
    reviewing = "candidates";
    box.hidden = true;
    review.hidden = true;
    sourceReview.hidden = true;
    candidatesPanel.hidden = false;
    renderTabs();
    say("");
    await loadCandidates();
    keywordFilter.focus();
  });
  let typing = 0;
  for (const control of [platformFilter, statusFilter, badgeFilter, xtraFilter, sortFilter]) control.addEventListener("change", () => void loadCandidates());
  for (const control of [rateFilter, keywordFilter]) control.addEventListener("input", () => {
    window.clearTimeout(typing);
    typing = window.setTimeout(() => void loadCandidates(), 250);
  });
  moreButton.addEventListener("click", () => void loadCandidates(true));
  clearButton.addEventListener("click", async () => {
    const sure = await confirmDialog({
      title: "Xóa toàn bộ kho ứng viên?",
      message: "Mọi sản phẩm đã quét cùng trạng thái và ghi chú của chúng sẽ bị xóa khỏi Kho ứng viên và không khôi phục được. Dự án sản phẩm đã tạo không bị ảnh hưởng.",
      confirmLabel: "Xóa toàn bộ", cancelLabel: "Giữ lại", danger: true, initialFocus: "cancel",
    });
    if (!sure) return;
    clearButton.disabled = true;
    try {
      const removed = await invoke<number>("affiliate_candidates_clear");
      say(`Đã xóa ${Number(removed) || 0} sản phẩm khỏi Kho ứng viên.`, "ok");
      await loadCandidates();
    } catch (error) {
      say(`Chưa xóa được: ${String(error).replace(/^Error: /, "").slice(0, 200)}`, "error");
      clearButton.disabled = false;
    }
  });
  $("#affiliate-candidates-back").addEventListener("click", () => {
    say("");
    void showPage();
  });

  $("#affiliate-source-back").addEventListener("click", () => {
    say("");
    void showPage();
  });

  $("#affiliate-review-back").addEventListener("click", () => {
    say("");
    void showPage();
  });
  $("#affiliate-back").addEventListener("click", () => void invoke("affiliate_view_back").catch(() => undefined));
  $("#affiliate-reload").addEventListener("click", () => void invoke("affiliate_view_reload").catch(() => undefined));
  $("#affiliate-close").addEventListener("click", close);
  dialog.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      close();
    }
  });

  return { open: async (next?: HubSiteId) => { await open(next); }, openFolder, openLink, agentOpen, agentScan, agentState };
}
