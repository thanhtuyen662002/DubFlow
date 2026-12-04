/** The "Nguồn sản phẩm" dialog (#1111): the real Shopee / TikTok Shop page over its box, read only when the user
 * presses "Lưu sản phẩm vào dự án", a review of what was read, and "Dán link Affiliate từ Clipboard". Everything read
 * is shown as text or input values, never as HTML. */
import {
  badLinks, firstPicks, HUB_SITES, missingNote, parseRead, reviewFields, room, savedNote,
  type HubFields, type HubSiteId, type PageFields, type ProductRead,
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
  /** Put the fields on the page and save the project now: its folder, or "" when none could be made. */
  save(fields: HubFields): Promise<string>;
  /** Only the affiliate link, on the page and saved: the project's folder, or "". */
  saveLink(link: string): Promise<string>;
  /** The host's reply once photos joined the reference set. */
  referencesAdded(reply: unknown): void;
};

/** The review's inputs, by the field name the reading reports when the page did not show it. */
const FIELDS: ReadonlyArray<{ key: Exclude<keyof HubFields, "platform">; id: string; missing: string }> = [
  { key: "name", id: "#affiliate-name", missing: "Tên sản phẩm" },
  { key: "price", id: "#affiliate-price", missing: "Giá" },
  { key: "shopName", id: "#affiliate-shop", missing: "Tên shop" },
  { key: "commission", id: "#affiliate-commission", missing: "Hoa hồng" },
  { key: "productUrl", id: "#affiliate-url", missing: "Link sản phẩm" },
  { key: "affiliateLink", id: "#affiliate-link", missing: "Link affiliate" },
  { key: "description", id: "#affiliate-description", missing: "Mô tả" },
];

export function mountAffiliateHub(invoke: Invoke, onWindowMoved: (listener: () => void) => void, target: HubTarget): { open(): Promise<void> } {
  const dialog = $("#affiliate-dialog");
  const box = $("#affiliate-view");
  const state = $("#affiliate-state");
  const review = $<HTMLFormElement>("#affiliate-review");
  const tabs = $("#affiliate-sites");
  const saveButton = $<HTMLButtonElement>("#affiliate-save");
  const pasteButton = $<HTMLButtonElement>("#affiliate-paste");
  const reviewSave = $<HTMLButtonElement>("#affiliate-review-save");
  const input = (id: string) => $<HTMLInputElement | HTMLTextAreaElement>(id);
  let site: HubSiteId = "shopee";
  let reviewing = false;
  let read: ProductRead | null = null;
  let picks = new Set<string>();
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
      tab.disabled = reviewing;
      tab.addEventListener("click", () => void openSite(item.id));
      return tab;
    }));
    for (const button of [saveButton, $<HTMLButtonElement>("#affiliate-back"), $<HTMLButtonElement>("#affiliate-reload")]) button.disabled = reviewing;
  }

  async function openSite(id: HubSiteId): Promise<void> {
    site = id;
    await showPage();
    say(HUB_SITES.find((item) => item.id === id)?.hint ?? "");
    try {
      await invoke("affiliate_view_open", { site: id, ...bounds() });
    } catch (error) {
      say(`Không mở được trang: ${String(error).slice(0, 160)}`, "error");
    }
  }

  /** Back to the page from the review. */
  async function showPage(): Promise<void> {
    const wasReviewing = reviewing;
    reviewing = false;
    review.hidden = true;
    box.hidden = false;
    renderTabs();
    if (!wasReviewing) return;
    await nextFrame();
    await invoke("affiliate_view_show", bounds()).catch(() => undefined);
  }

  async function open(): Promise<void> {
    if (!dialog.hidden) return;
    returnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog.hidden = false;
    reviewing = false;
    review.hidden = true;
    box.hidden = false;
    renderTabs();
    await nextFrame();
    observer?.observe(box);
    await openSite(site);
    (tabs.querySelector<HTMLButtonElement>("[aria-selected='true']") ?? saveButton).focus();
  }

  function close(): void {
    if (dialog.hidden) return;
    dialog.hidden = true;
    observer?.disconnect();
    reviewing = false;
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
    const images = read?.images ?? [];
    const free = room(target.references());
    $("#affiliate-photos-room").textContent = !images.length
      ? "Trang không hiện ảnh sản phẩm nào trên máy chủ ảnh được phép; bạn có thể thêm ảnh mẫu từ máy ở trang Bán hàng."
      : free ? `Chọn tối đa ${free} ảnh (dự án giữ tối đa 10 ảnh mẫu). Ảnh được tải từ máy chủ ảnh của Shopee/TikTok, không dùng cookie.`
        : "Dự án đã đủ 10 ảnh mẫu; hãy bỏ bớt ảnh cũ ở trang Bán hàng nếu muốn thêm.";
    $("#affiliate-photos").replaceChildren(...images.map((url, index) => {
      const row = document.createElement("li");
      const label = document.createElement("label");
      label.className = "affiliate-photo";
      const tick = document.createElement("input");
      tick.type = "checkbox";
      tick.checked = picks.has(url);
      tick.disabled = !tick.checked && picks.size >= free;
      tick.setAttribute("aria-label", `Ảnh ${index + 1}`);
      tick.addEventListener("change", () => {
        if (tick.checked) picks.add(url);
        else picks.delete(url);
        renderPhotos();
      });
      const image = document.createElement("img");
      image.alt = `Ảnh ${index + 1} trên trang`;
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

  function startReview(found: ProductRead): void {
    read = found;
    const values = reviewFields(found, target.page());
    for (const item of FIELDS) input(item.id).value = values[item.key];
    picks = firstPicks(found.images, target.references());
    $("#affiliate-missing").textContent = missingNote(found);
    $("#affiliate-target").textContent = target.projectLabel();
    markMissing();
    showLinkProblems();
    renderPhotos();
    reviewing = true;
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
      await invoke("affiliate_view_hide").catch(() => undefined);
      say("");
      startReview(found);
    } catch (error) {
      say(String(error).replace(/^Error: /, "").slice(0, 300), "error");
      saveButton.disabled = reviewing;
    }
  });

  pasteButton.addEventListener("click", async () => {
    pasteButton.disabled = true;
    try {
      const link = await invoke<string>("affiliate_clipboard_link");
      if (reviewing) {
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
    const values = fields();
    reviewSave.disabled = true;
    say("Đang lưu vào dự án…");
    try {
      const dir = await target.save(values);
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
      say(savedNote(values.name, added, failed, urls.length), failed.length ? "error" : "ok");
      await showPage();
    } catch (error) {
      say(`Chưa lưu được: ${String(error).replace(/^Error: /, "").slice(0, 300)}`, "error");
    } finally {
      reviewSave.disabled = false;
    }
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

  return { open };
}
