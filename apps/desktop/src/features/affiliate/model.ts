/** Nguồn sản phẩm, the Affiliate Hub (ADR-0065, #1111): the tabs, what a page reading holds, and how it reaches the
 * Bán hàng page. The host reads and checks the page (`affiliate.rs`); this side checks it again and never shows any
 * of it as HTML. */
import { AFFILIATE_LINK_HOSTS, allowedUrl, MEDIA_HOSTS, PRODUCT_LINK_HOSTS, SOURCE_HOSTS, type Platform } from "../product/project.ts";

export type HubSiteId = "shopee" | "shopee_affiliate" | "tiktok_shop" | "tiktok_creator" | "1688" | "taobao";

/**
 * The dialog's tabs, in order; the host opens each one's start page (`affiliate.rs::SITES`). `product` pages are read
 * by "Lưu sản phẩm vào dự án"; `source` pages (1688 / Taobao, #1112) by "Lấy từ khóa & video từ trang".
 */
export const HUB_SITES: ReadonlyArray<{ id: HubSiteId; label: string; kind: "product" | "source"; hint: string }> = [
  { id: "shopee", label: "Shopee", kind: "product", hint: "shopee.vn: tìm sản phẩm rồi bấm “Quét danh sách trên trang” để đưa cả trang kết quả vào Kho ứng viên, hoặc mở trang sản phẩm rồi bấm “Lưu sản phẩm vào dự án”." },
  { id: "shopee_affiliate", label: "Shopee Affiliate", kind: "product", hint: "affiliate.shopee.vn: đăng nhập, mở danh sách sản phẩm (có % hoa hồng) rồi “Quét danh sách trên trang”; bấm “Lấy link” của sản phẩm rồi “Dán link Affiliate từ Clipboard”." },
  { id: "tiktok_shop", label: "TikTok Shop", kind: "product", hint: "tiktok.com/shop: tìm sản phẩm rồi “Quét danh sách trên trang”, hoặc mở trang sản phẩm rồi bấm “Lưu sản phẩm vào dự án”." },
  { id: "tiktok_creator", label: "TikTok Creator Center", kind: "product", hint: "affiliate.tiktok.com: đăng nhập tài khoản nhà sáng tạo, mở danh sách sản phẩm rồi “Quét danh sách trên trang”; sao chép link sản phẩm rồi “Dán link Affiliate từ Clipboard”." },
  { id: "1688", label: "1688", kind: "source", hint: "1688.com: bấm biểu tượng máy ảnh ở ô tìm kiếm và chọn ảnh mẫu (thư mục ảnh mẫu đã mở sẵn), hoặc kéo ảnh từ thư mục vào trang; mở sản phẩm khớp rồi bấm “Lấy từ khóa & video từ trang”." },
  { id: "taobao", label: "Taobao", kind: "source", hint: "taobao.com: bấm biểu tượng máy ảnh ở ô tìm kiếm và chọn ảnh mẫu (thư mục ảnh mẫu đã mở sẵn), hoặc kéo ảnh vào trang; mở sản phẩm khớp rồi bấm “Lấy từ khóa & video từ trang”." },
];

/** The kind of a tab. */
export function siteKind(id: HubSiteId): "product" | "source" {
  return HUB_SITES.find((site) => site.id === id)?.kind ?? "product";
}

/** 1688 / Taobao intro videos (`product_footage.rs::VIDEO_HOSTS`). */
export const VIDEO_HOSTS = ["*.alicdn.com", "cloud.video.taobao.com"] as const;

/** What "Lấy từ khóa & video từ trang" read from a 1688 / Taobao page (`affiliate.rs::SourceRead`). */
export type SourceRead = { platform: "1688" | "taobao"; pageUrl: string; keywords: string[]; videos: string[] };

/** The host's reading of a 1688 / Taobao page, checked again; null when it is not one. */
export function parseSource(value: unknown): SourceRead | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  if (raw.platform !== "1688" && raw.platform !== "taobao") return null;
  const keywords = (Array.isArray(raw.keywords) ? raw.keywords : []).filter((item): item is string => typeof item === "string" && /[㐀-鿿]/.test(item))
    .map((item) => item.slice(0, 100)).slice(0, 10);
  return { platform: raw.platform, pageUrl: allowedUrl(raw.pageUrl, SOURCE_HOSTS) ?? "", keywords, videos: links(raw.videos, VIDEO_HOSTS, 5) };
}

/** The words a Khám phá search adds for clean footage (the owner's three, from `discovery/model.ts::SUFFIXES`). */
export const SEARCH_SUFFIXES = ["空镜", "无字幕", "4K 超清"] as const;

/** A Khám phá search from a Chinese title: its first 30 characters, then the suffix (at most 100 in all). */
export function searchText(keyword: string, suffix: string): string {
  const base = keyword.replace(/\s+/g, " ").trim().slice(0, 30).trim();
  return [base, suffix.trim()].filter(Boolean).join(" ").slice(0, 100);
}

/** The line after the 1688 / Taobao save. */
export function sourceSavedNote(keywords: number, added: number, failed: ReadonlyArray<{ error: string }>, tried: number): string {
  const parts: string[] = [];
  if (keywords) parts.push(`Đã lưu ${keywords} từ khóa tiếng Trung vào dự án.`);
  if (tried) parts.push(added ? `Đã thêm ${added} video vào footage của dự án (cần kiểm định khớp mẫu trước khi dựng).` : "Chưa thêm được video nào.");
  if (failed.length) parts.push(`${failed.length} video không tải được: ${failed[0]?.error ?? ""}`);
  return parts.join(" ") || "Chưa chọn từ khóa hay video nào.";
}

/** The most photos a project keeps as its reference set (`product_project.rs::MAX_REFERENCES`). */
export const MAX_REFERENCES = 10;
/** Photos ticked at first in the review: the first ones the page shows, as many as there is room for. */
export const FIRST_PICKS = 3;
/** "Mô tả sản phẩm" holds at most this much (`#product-source`, `source_text`). */
export const SOURCE_LIMIT = 12000;

/** What "Lưu sản phẩm vào dự án" read from the page (`affiliate.rs::ProductRead`). */
export type ProductRead = {
  platform: Exclude<Platform, "manual">;
  productUrl: string; name: string; price: string; description: string; shopName: string; commission: string;
  /** Shown in the review only (a SKU project has no field for them): the rating, sold count and "Hoa hồng ước tính". */
  rating: string; sold: string; estCommission: string;
  affiliateLinks: string[]; images: string[]; missing: string[];
};

const text = (value: unknown, limit: number): string => (typeof value === "string" ? value.slice(0, limit) : "");
const links = (value: unknown, hosts: readonly string[], limit: number): string[] =>
  (Array.isArray(value) ? value : []).map((item) => allowedUrl(item, hosts)).filter((item): item is string => Boolean(item)).slice(0, limit);

/** The host's reading, checked again; null when it is not one. */
export function parseRead(value: unknown): ProductRead | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  if (raw.platform !== "shopee" && raw.platform !== "tiktok_shop") return null;
  return {
    platform: raw.platform,
    productUrl: allowedUrl(raw.productUrl, PRODUCT_LINK_HOSTS) ?? "",
    name: text(raw.name, 120), price: text(raw.price, 60), description: text(raw.description, SOURCE_LIMIT),
    shopName: text(raw.shopName, 120), commission: text(raw.commission, 20),
    rating: text(raw.rating, 20), sold: text(raw.sold, 60), estCommission: text(raw.estCommission, 60),
    affiliateLinks: links(raw.affiliateLinks, AFFILIATE_LINK_HOSTS, 5),
    images: links(raw.images, MEDIA_HOSTS, 20),
    missing: (Array.isArray(raw.missing) ? raw.missing : []).filter((item): item is string => typeof item === "string").map((item) => item.slice(0, 40)).slice(0, 8),
  };
}

/** The line over the review: what the page did not show. */
export function missingNote(read: ProductRead): string {
  if (!read.missing.length) return "Đã đọc đủ thông tin trang đang hiện. Kiểm tra lại rồi bấm “Lưu vào dự án”.";
  const affiliate = read.missing.includes("Link affiliate")
    ? " Link affiliate: bấm “Lấy link” trên trang Affiliate rồi “Dán link Affiliate từ Clipboard”, hoặc dán tay." : "";
  return `Trang chưa hiện: ${read.missing.join(", ")}. Hãy nhập tay vào ô được đánh dấu.${affiliate}`;
}

/** What else the page showed (Shopee Affiliate's "Chi tiết Hoa hồng Sản phẩm"): the rate, the commission per order,
 * the rating and the sold count; "" when it showed none of them. */
export function readFacts(read: ProductRead): string {
  const facts = [read.commission && `Hoa hồng ${read.commission}`, read.estCommission && `ước tính ${read.estCommission}/đơn`,
    read.rating && `★ ${read.rating}`, read.sold].filter(Boolean);
  return facts.length ? `Trang hiện: ${facts.join(" · ")}.` : "";
}

/** The fields the review saves into the Bán hàng page. */
export type HubFields = {
  platform: Exclude<Platform, "manual">;
  name: string; price: string; description: string; shopName: string; commission: string; productUrl: string; affiliateLink: string;
};

/** What the page had for a field, when the reading did not find it (so saving never empties a field). */
export type PageFields = Omit<HubFields, "platform" | "description">;

/** The review's first values: what was read, else what the Bán hàng page already has. */
export function reviewFields(read: ProductRead, page: PageFields): HubFields {
  return {
    platform: read.platform,
    name: read.name || page.name, price: read.price || page.price, description: read.description,
    shopName: read.shopName || page.shopName, commission: read.commission || page.commission,
    productUrl: read.productUrl || page.productUrl, affiliateLink: read.affiliateLinks[0] ?? page.affiliateLink,
  };
}

/** The Bán hàng page's fields the review saves into. */
export const HUB_PAGE_KEYS = ["name", "price", "shopName", "commission", "productUrl", "affiliateLink"] as const;
export type PageKey = (typeof HUB_PAGE_KEYS)[number];

/** The Bán hàng page's fields once the review is saved: each value the review has; an empty one keeps what the page
 * had (a shopee.vn page shows no commission, so the rate read on Shopee Affiliate, the affiliate link and the shop
 * stay), unless the user emptied that field by hand in the review (`cleared`). */
export function hubValues(page: PageFields, fields: Partial<HubFields>, cleared: readonly PageKey[] = []): PageFields {
  const next = { ...page };
  for (const key of HUB_PAGE_KEYS) {
    const value = fields[key]?.trim() ?? "";
    if (value) next[key] = value;
    else if (cleared.includes(key)) next[key] = "";
  }
  return next;
}

/** The fields the user emptied by hand in the review: shown with a value, now empty. */
export function clearedFields(shown: Partial<PageFields>, now: Partial<PageFields>): PageKey[] {
  return HUB_PAGE_KEYS.filter((key) => Boolean(shown[key]?.trim()) && !now[key]?.trim());
}

/** The links typed in the review that are off the allowlists (named, and not saved). */
export function badLinks(fields: Pick<HubFields, "productUrl" | "affiliateLink">): string[] {
  return [
    allowedUrl(fields.productUrl, PRODUCT_LINK_HOSTS) === null ? "Link sản phẩm phải là link https của Shopee, TikTok Shop, 1688, Taobao hoặc Tmall." : "",
    allowedUrl(fields.affiliateLink, AFFILIATE_LINK_HOSTS) === null ? "Link affiliate phải là link https của Shopee hoặc TikTok Shop." : "",
  ].filter(Boolean);
}

/** "Mô tả sản phẩm" with the page's description added once (after what is already there), within its limit. */
export function mergeSource(existing: string, description: string): string {
  const added = description.trim();
  const kept = existing.trim();
  if (!added || kept.includes(added)) return existing;
  return (kept ? `${kept}\n\n${added}` : added).slice(0, SOURCE_LIMIT);
}

/** How many photos may still be ticked: the project keeps at most MAX_REFERENCES. */
export function room(references: number): number {
  return Math.max(0, MAX_REFERENCES - references);
}

/** The photos ticked at first. */
export function firstPicks(images: readonly string[], references: number): Set<string> {
  return new Set(images.slice(0, Math.min(FIRST_PICKS, room(references))));
}

// ---- Kho ứng viên (#1133, #1137) --------------------------------------------------------------------------------

/** A product's judgement in Kho ứng viên (`affiliate_candidates.rs::STATUSES`), with the label the dialog shows. */
export const CANDIDATE_STATUSES = [
  { id: "new", label: "Mới" },
  { id: "shortlisted", label: "Đã chọn" },
  { id: "rejected", label: "Loại" },
  { id: "project_created", label: "Đã tạo dự án" },
] as const;
export type CandidateStatus = (typeof CANDIDATE_STATUSES)[number]["id"];
/** The orders Kho ứng viên lists in (`affiliate_candidates.rs::SORTS`); the first is the default. */
export const CANDIDATE_SORTS = [
  { id: "est_commission_desc", label: "Hoa hồng/đơn cao trước" },
  { id: "commission_desc", label: "% hoa hồng cao trước" },
  { id: "sold_desc", label: "Bán chạy trước" },
  { id: "price_desc", label: "Giá cao trước" },
  { id: "scanned_desc", label: "Mới quét trước" },
] as const;
/** The shop's label on a card (`affiliate_candidates.rs::BADGES`). */
export const CANDIDATE_BADGES = [
  { id: "mall", label: "Shopee Mall" },
  { id: "preferred_plus", label: "Yêu thích+" },
  { id: "preferred", label: "Yêu thích" },
  { id: "normal", label: "Shop thường" },
] as const;
export type CandidateBadge = (typeof CANDIDATE_BADGES)[number]["id"];
/** Products a page of the list asks for (the host gives at most 200). */
export const CANDIDATE_PAGE = 50;

/** One product of Kho ứng viên, as the host lists it: one shop's listing of one item (`candidateKey`), never merged by
 * title. */
export type Candidate = {
  candidateKey: string; platform: "shopee" | "tiktok_shop"; shopId: string; itemId: string; title: string;
  priceText: string; priceVnd: number | null; rateText: string; ratePct: number | null; amountText: string; estVnd: number | null;
  isXtra: boolean; badge: CandidateBadge; soldText: string; soldCount: number | null; ratingText: string; shopName: string;
  productUrl: string; imageUrl: string; scannedAt: number; status: CandidateStatus; note: string; projectDir: string;
};

/** A page of Kho ứng viên (`affiliate_candidates.rs::list`). */
export type CandidatePage = { totalCount: number; filteredCount: number; offset: number; hasMore: boolean; skipped: number; items: Candidate[] };

const count = (value: unknown): number => (typeof value === "number" && Number.isFinite(value) && value >= 0 ? Math.floor(value) : 0);
const known = (value: unknown, high: number): number | null =>
  (typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= high ? value : null);
const digits = (value: unknown): string => (typeof value === "string" && /^\d{1,24}$/.test(value) ? value : "");
const STATUS_IDS: readonly string[] = CANDIDATE_STATUSES.map((status) => status.id);
const BADGE_IDS: readonly string[] = CANDIDATE_BADGES.map((badge) => badge.id);

/** One listed product checked again: null when its link is not on the Shopee / TikTok Shop allowlists. */
export function parseCandidate(value: unknown): Candidate | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  if (raw.platform !== "shopee" && raw.platform !== "tiktok_shop") return null;
  const productUrl = allowedUrl(raw.product_url, AFFILIATE_LINK_HOSTS);
  const candidateKey = text(raw.candidate_key, 200);
  if (!productUrl || !candidateKey) return null;
  return {
    candidateKey, platform: raw.platform, shopId: digits(raw.shop_id), itemId: digits(raw.item_id), title: text(raw.title, 300),
    priceText: text(raw.price_text, 60), priceVnd: known(raw.price_vnd, 1e12),
    rateText: text(raw.commission_rate_text, 40), ratePct: known(raw.commission_rate_pct, 100), amountText: text(raw.commission_amount_text, 60),
    estVnd: known(raw.est_commission_vnd, 1e12), isXtra: raw.is_xtra === true,
    badge: (BADGE_IDS.includes(String(raw.shop_badge)) ? raw.shop_badge : "normal") as CandidateBadge,
    soldText: text(raw.sold_text, 60), soldCount: known(raw.sold_count, 1e12), ratingText: text(raw.rating_text, 20), shopName: text(raw.shop_name, 120),
    productUrl, imageUrl: allowedUrl(raw.image_url, MEDIA_HOSTS) ?? "",
    scannedAt: count(raw.scanned_at), status: (STATUS_IDS.includes(String(raw.status)) ? raw.status : "new") as CandidateStatus,
    note: text(raw.note_vi, 500), projectDir: text(raw.project_dir, 1024),
  };
}

/** The host's page of Kho ứng viên, checked again. */
export function parseCandidatePage(value: unknown): CandidatePage {
  const raw = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
  const items = (Array.isArray(raw.items) ? raw.items : []).map(parseCandidate).filter((item): item is Candidate => item !== null).slice(0, 200);
  return {
    totalCount: count(raw.total_count), filteredCount: count(raw.filtered_count), offset: count(raw.offset), hasMore: raw.has_more === true,
    skipped: count(raw.skipped), items,
  };
}

/** The dialog's filters, as the host's query (`affiliate_candidates_list`). */
export type CandidateFilters = { platform: string; status: string; minRate: string; badge: string; xtra: boolean; keyword: string; sort: string };
export function candidateQuery(filters: CandidateFilters, offset: number): Record<string, unknown> {
  const rate = Number(filters.minRate.replace(",", "."));
  return {
    platform: ["shopee", "tiktok_shop"].includes(filters.platform) ? filters.platform : "all",
    status: STATUS_IDS.includes(filters.status) ? filters.status : "all",
    min_commission_pct: Number.isFinite(rate) && rate > 0 ? Math.min(rate, 100) : 0,
    shop_badge: BADGE_IDS.includes(filters.badge) ? filters.badge : "all",
    ...(filters.xtra ? { is_xtra: true } : {}),
    keyword: filters.keyword.replace(/\s+/g, " ").trim().slice(0, 100),
    sort_by: CANDIDATE_SORTS.some((sort) => sort.id === filters.sort) ? filters.sort : CANDIDATE_SORTS[0].id,
    offset: Math.max(0, Math.floor(offset)), limit: CANDIDATE_PAGE,
  };
}

/** "₫41.905" of an amount in đồng. */
export function dong(value: number): string {
  return `₫${Math.round(value).toLocaleString("vi-VN")}`;
}

/** A product's facts on one line: price, commission (with its estimate per order and Xtra), shop label, sold, rating,
 * shop and site (only those the page showed). */
export function candidateFacts(item: Candidate): string {
  const amount = item.amountText || (item.estVnd !== null ? `~${dong(item.estVnd)}` : "");
  const commission = [item.rateText && `Hoa hồng ${item.rateText}`, amount && (item.rateText ? `(${amount}/đơn)` : `Hoa hồng ${amount}/đơn`)]
    .filter(Boolean).join(" ");
  const badge = item.badge === "normal" ? "" : CANDIDATE_BADGES.find((choice) => choice.id === item.badge)?.label ?? "";
  return [item.priceText || "Chưa rõ giá", commission, item.isXtra && "XTRA", badge, item.soldText, item.ratingText && `★ ${item.ratingText}`,
    item.shopName, item.platform === "shopee" ? "Shopee" : "TikTok Shop"].filter(Boolean).join(" · ");
}

/** What "Quét danh sách trên trang" did (`affiliate.rs::ListScan`). */
export type ListScan = { pageTotal: number; added: number; updated: number; total: number; dropped: number; remaining: number };
export function parseScan(value: unknown): ListScan | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  return { pageTotal: count(raw.pageTotal), added: count(raw.added), updated: count(raw.updated), total: count(raw.total),
    dropped: count(raw.dropped), remaining: count(raw.remaining) };
}

/** The line after a scan: "Đã quét thêm +X sản phẩm mới (cập nhật Y) · Tổng Z sản phẩm trong kho", then what was not read. */
export function scanNote(scan: ListScan): string {
  const parts = [`Đã quét thêm +${scan.added} sản phẩm mới (cập nhật ${scan.updated}) · Tổng ${scan.total} sản phẩm trong kho`];
  if (scan.dropped) parts.push(`bỏ qua ${scan.dropped} thẻ không phải trang sản phẩm Shopee / TikTok Shop`);
  if (scan.remaining) parts.push(`còn ${scan.remaining} thẻ chưa đọc: bấm quét lại để đọc tiếp`);
  return parts.join(" · ");
}

/** The line over Kho ứng viên's list. */
export function candidatesCount(page: Pick<CandidatePage, "totalCount" | "filteredCount">, shown: number): string {
  if (!page.totalCount) return "Kho đang trống: mở trang tìm kiếm hoặc danh sách sản phẩm, cuộn cho trang hiện thêm thẻ rồi bấm “Quét danh sách trên trang”.";
  const filtered = page.filteredCount === page.totalCount ? `${page.totalCount} sản phẩm` : `${page.filteredCount}/${page.totalCount} sản phẩm khớp bộ lọc`;
  return `${filtered} · đang hiện ${shown}`;
}

/** The line after "Lưu vào dự án". */
export function savedNote(name: string, added: number, failed: ReadonlyArray<{ error: string }>, tried: number): string {
  const parts = [`Đã lưu “${name || "sản phẩm"}” vào dự án.`];
  if (tried) parts.push(added ? `Đã thêm ${added} ảnh mẫu.` : "Chưa thêm được ảnh mẫu nào.");
  if (failed.length) parts.push(`${failed.length} ảnh không tải được: ${failed[0]?.error ?? ""}`);
  return parts.join(" ");
}
