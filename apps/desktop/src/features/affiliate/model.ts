/** Nguồn sản phẩm, the Affiliate Hub (ADR-0065, #1111): the tabs, what a page reading holds, and how it reaches the
 * Bán hàng page. The host reads and checks the page (`affiliate.rs`); this side checks it again and never shows any
 * of it as HTML. */
import {
  AFFILIATE_LINK_HOSTS, allowedUrl, hostAllowed, MEDIA_HOSTS, PRODUCT_LINK_HOSTS, SHOPEE_HOSTS, SOURCE_HOSTS, TIKTOK_HOSTS, type Platform,
} from "../product/project.ts";

export type HubSiteId = "shopee" | "shopee_affiliate" | "tiktok_shop" | "tiktok_creator" | "1688" | "taobao";

/**
 * The dialog's tabs, in order; the host opens each one's start page (`affiliate.rs::SITES`). `product` pages are read
 * by "Lưu sản phẩm vào dự án"; `source` pages (1688 / Taobao, #1112) by "Lấy từ khóa & video từ trang".
 */
export const HUB_SITES: ReadonlyArray<{ id: HubSiteId; label: string; kind: "product" | "source"; hint: string }> = [
  { id: "shopee", label: "Shopee", kind: "product", hint: "shopee.vn: tìm sản phẩm rồi bấm “Quét danh sách trên trang” để đưa cả trang kết quả vào Kho ứng viên, hoặc mở trang sản phẩm rồi bấm “Lưu sản phẩm vào dự án” (lấy cả video và đánh giá của người mua: cuộn tới phần Đánh giá, bấm phát video, rồi bấm lưu)." },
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
/** Shopee's product and buyers' review videos (`product_footage.rs::SHOPEE_VIDEO_HOSTS`, #1160). */
export const SHOPEE_VIDEO_HOSTS = ["*.vod.susercontent.com", "cvf.shopee.vn", "*.vod.shopee.com"] as const;
/** Short affiliate links (`affiliate.rs::SHORT_LINK_HOSTS`): the dialog never opens one (#1160). */
export const SHORT_LINK_HOSTS = ["s.shopee.vn", "shope.ee", "shp.ee", "vn.shp.ee", "vt.tiktok.com", "vm.tiktok.com"] as const;
/** Why a pasted link is not opened (`affiliate.rs::NOT_A_HUB_PAGE`). */
export const NOT_A_HUB_PAGE = "Link không mở được ở đây: chỉ trang https của Shopee, Shopee Affiliate, TikTok Shop, 1688 hoặc Taobao. "
  + "Link rút gọn affiliate (s.shopee.vn, vt.tiktok.com…) không mở ở đây: mở link affiliate của chính bạn sẽ bị tính là một lượt bấm.";

/**
 * The tab of a page the address box or Bán hàng's "Mở trang" opens (`affiliate.rs::hub_page`, #1160): an https page of
 * the Shopee, TikTok, 1688 or Taobao / Tmall allowlist. null for anything else, and for a short affiliate link: opening
 * the user's own link would count as a click on it.
 */
export function pageSite(value: string): HubSiteId | null {
  const link = allowedUrl(value, PRODUCT_LINK_HOSTS);
  if (!link) return null;
  const host = (link.slice(8).split(/[/?#]/, 1)[0] ?? "").toLowerCase();
  if ((SHORT_LINK_HOSTS as readonly string[]).includes(host)) return null;
  if (host === "affiliate.shopee.vn") return "shopee_affiliate";
  if (hostAllowed(host, SHOPEE_HOSTS)) return "shopee";
  if (host === "affiliate.tiktok.com" || host === "affiliate-vn.tiktok.com") return "tiktok_creator";
  if (hostAllowed(host, TIKTOK_HOSTS)) return "tiktok_shop";
  return hostAllowed(host, ["1688.com", "*.1688.com"]) ? "1688" : "taobao";
}

/** A Shopee product link's ids: `…-i.<shop>.<item>`, `/product/<shop>/<item>`, or Shopee Affiliate's
 * `/offer/product_offer/<item>` (no shop). */
export function shopeeIds(value: string): { shop: string; item: string } | null {
  const link = allowedUrl(value, SHOPEE_HOSTS);
  if (!link) return null;
  const path = (link.slice(8).replace(/^[^/?#]*/, "").split(/[?#]/, 1)[0]) ?? "";
  const offer = /^\/offer\/product_offer\/(\d+)/.exec(path);
  if (offer) return { shop: "", item: offer[1] ?? "" };
  const found = /-i\.(\d+)\.(\d+)/.exec(path) ?? /^\/product\/(\d+)\/(\d+)/.exec(path);
  return found ? { shop: found[1] ?? "", item: found[2] ?? "" } : null;
}

/**
 * The product's other Shopee page (#1160): from a shopee.vn product page, its "Chi tiết Hoa hồng" page on Shopee
 * Affiliate (to make the affiliate link); from that page, which names the item only, a shopee.vn search for the
 * product's name (to open the shop's page and read its videos and buyers' reviews). null for any other link.
 */
export function otherShopeePage(link: string, name: string): { label: string; url: string; title: string } | null {
  const ids = shopeeIds(link);
  if (!ids) return null;
  if (ids.shop) {
    return { label: "Mở trang Affiliate", url: `https://affiliate.shopee.vn/offer/product_offer/${ids.item}`,
      title: "Mở trang Chi tiết Hoa hồng của sản phẩm trên Shopee Affiliate: bấm “Lấy link” rồi “Dán link Affiliate từ Clipboard”." };
  }
  const words = name.replace(/\s+/g, " ").trim().slice(0, 100);
  if (!words) return null;
  return { label: "Mở trang Shopee", url: `https://shopee.vn/search?keyword=${encodeURIComponent(words)}`,
    title: "Tìm sản phẩm theo tên trên shopee.vn (trang Affiliate chỉ ghi mã sản phẩm): mở đúng sản phẩm của shop rồi bấm “Lưu sản phẩm vào dự án” để lấy video, ảnh và đánh giá của người mua." };
}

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

/** A video on Shopee's video servers: the shop's own, or a buyer's in a review (`affiliate.rs::PageVideo`). */
export type PageVideo = { url: string; buyer: boolean };
/** A buyer's review the page shows, without the buyer's name (`affiliate.rs::BuyerReview`); `stars` 0 is unknown. */
export type BuyerReview = { stars: number; variant: string; text: string; media: boolean };

/** What "Lưu sản phẩm vào dự án" read from the page (`affiliate.rs::ProductRead`). */
export type ProductRead = {
  platform: Exclude<Platform, "manual">;
  productUrl: string; name: string; price: string; description: string; shopName: string; commission: string;
  /** Shown in the review only (a SKU project has no field for them): the rating, sold count and "Hoa hồng ước tính". */
  rating: string; sold: string; estCommission: string;
  affiliateLinks: string[]; images: string[]; missing: string[];
  /** #1160: the shop's videos first, then buyers'; the reviews in the page's order; buyers' photos in them. */
  videos: PageVideo[]; reviews: BuyerReview[]; buyerPhotos: string[];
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
    videos: pageVideos(raw.videos),
    reviews: buyerReviews(raw.reviews),
    buyerPhotos: links(raw.buyerPhotos, MEDIA_HOSTS, 12),
  };
}

const record = (value: unknown): Record<string, unknown> => (value && typeof value === "object" ? value as Record<string, unknown> : {});

/** Videos on Shopee's video servers, each once, the shop's own first; at most 10. */
function pageVideos(value: unknown): PageVideo[] {
  const found: PageVideo[] = [];
  for (const item of Array.isArray(value) ? value : []) {
    const url = allowedUrl(record(item).url, SHOPEE_VIDEO_HOSTS);
    if (url && !found.some((known) => known.url === url)) found.push({ url, buyer: record(item).buyer === true });
  }
  return [...found.filter((video) => !video.buyer), ...found.filter((video) => video.buyer)].slice(0, 10);
}

/** Buyers' reviews with text, each once, one line; at most 20. */
function buyerReviews(value: unknown): BuyerReview[] {
  const found: BuyerReview[] = [];
  for (const item of Array.isArray(value) ? value : []) {
    const raw = record(item);
    const said = text(raw.text, 600).replace(/\s+/g, " ").trim();
    if (!said || found.some((known) => known.text === said)) continue;
    const stars = typeof raw.stars === "number" && Number.isInteger(raw.stars) && raw.stars >= 1 && raw.stars <= 5 ? raw.stars : 0;
    found.push({ stars, variant: text(raw.variant, 80).replace(/\s+/g, " ").trim(), text: said, media: raw.media === true });
  }
  return found.slice(0, 20);
}

/** Reviews ticked at first in the review: the first ones the page shows. */
export const FIRST_REVIEWS = 8;

/** Videos ticked at first: the first ones (the shop's own come first), as many as the Bán hàng page has room for, at
 * most 5 (one download). */
export function firstVideoPicks(videos: readonly PageVideo[], footageRoom: number): Set<string> {
  return new Set(videos.slice(0, Math.max(0, Math.min(5, footageRoom))).map((video) => video.url));
}

/** The heading of the buyers' reviews in "Mô tả sản phẩm" (#1160); Viết kịch bản reads the lines under it. */
export const REVIEWS_HEADING = "Đánh giá của người đã mua (Shopee):";

/** One review as a line of "Mô tả sản phẩm": "- ★5 · Phân loại: Trắng — what the buyer wrote". */
export function reviewLine(review: BuyerReview): string {
  const head = [review.stars ? `★${review.stars}` : "", review.variant ? `Phân loại: ${review.variant}` : ""].filter(Boolean).join(" · ");
  return `- ${head ? `${head} — ` : ""}${review.text}`;
}

/**
 * "Mô tả sản phẩm" with the reviews under REVIEWS_HEADING: a line already there is kept once; new lines go at the end of
 * that section (made at the end of the text when there is none). The text stays within SOURCE_LIMIT: a review that
 * does not fit is left out.
 */
export function mergeReviews(existing: string, reviews: readonly BuyerReview[]): string {
  const lines = existing.replace(/\r\n?/g, "\n").split("\n");
  const fresh = [...new Set(reviews.map(reviewLine))].filter((line) => !lines.includes(line));
  if (!fresh.length) return existing;
  let base = lines;
  let at = lines.findIndex((line) => line.trim() === REVIEWS_HEADING);
  if (at < 0) {
    const kept = existing.replace(/\r\n?/g, "\n").trim();
    base = kept ? [...kept.split("\n"), "", REVIEWS_HEADING] : [REVIEWS_HEADING];
    at = base.length - 1;
  }
  let end = at + 1;
  while (end < base.length && (base[end] ?? "").startsWith("- ")) end++;
  const out = [...base];
  let size = out.join("\n").length;
  let added = 0;
  for (const line of fresh) {
    if (size + line.length + 1 > SOURCE_LIMIT) continue;
    out.splice(end + added, 0, line);
    size += line.length + 1;
    added++;
  }
  return added ? out.join("\n") : existing;
}

/** The buyers' reviews saved in "Mô tả sản phẩm" (the lines under REVIEWS_HEADING), for Viết kịch bản; "" when none. */
export function savedReviews(source: string, limit = 3000): string {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const at = lines.findIndex((line) => line.trim() === REVIEWS_HEADING);
  const kept: string[] = [];
  let size = 0;
  for (const line of at < 0 ? [] : lines.slice(at + 1)) {
    if (!line.startsWith("- ") || size + line.length + 1 > limit) break;
    kept.push(line);
    size += line.length + 1;
  }
  return kept.join("\n");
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

/** The fields the review saves into the Bán hàng page; `reviews` join "Mô tả sản phẩm" under REVIEWS_HEADING (#1160). */
export type HubFields = {
  platform: Exclude<Platform, "manual">;
  name: string; price: string; description: string; shopName: string; commission: string; productUrl: string; affiliateLink: string;
  reviews?: readonly BuyerReview[];
};

/** What the page had for a field, when the reading did not find it (so saving never empties a field). */
export type PageFields = Omit<HubFields, "platform" | "description" | "reviews">;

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
export type ListScan = {
  pageTotal: number; added: number; updated: number; total: number; dropped: number; remaining: number;
  /** #1303: the page scanned, its platform ("shopee" / "tiktok_shop", "" from an older host) and the keys added. */
  url: string; platform: string; newKeys: string[];
};
export function parseScan(value: unknown): ListScan | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  return { pageTotal: count(raw.pageTotal), added: count(raw.added), updated: count(raw.updated), total: count(raw.total),
    dropped: count(raw.dropped), remaining: count(raw.remaining), url: typeof raw.url === "string" ? raw.url.slice(0, 2048) : "",
    platform: raw.platform === "shopee" || raw.platform === "tiktok_shop" ? raw.platform : "",
    newKeys: Array.isArray(raw.newKeys) ? raw.newKeys.filter((key): key is string => typeof key === "string" && key.length > 0 && key.length <= 200) : [] };
}

// ---- An agent's Nguồn sản phẩm requests (#1303, ADR-0065 amendment) -----------------------------------------------

/** An agent's request through the inbox: open a page (`url`), scan the page shown, or say what the dialog shows. */
export type AgentHubRequest = { id: string; kind: "open" | "scan" | "state"; url: string };
/** The new keys an answer carries at most (the inbox answer is at most 16 KiB); the rest are counted. */
export const AGENT_NEW_KEYS = 200;

/** take_inbox's Nguồn sản phẩm requests (inbox.rs already checked them), checked again: an open names a Shopee /
 * TikTok page of the allowlists (never 1688 / Taobao, never a short affiliate link). */
export function parseAgentHubRequests(value: unknown): AgentHubRequest[] {
  if (!Array.isArray(value)) return [];
  const kinds: Record<string, AgentHubRequest["kind"]> = { affiliate_open: "open", affiliate_scan: "scan", affiliate_state: "state" };
  const found: AgentHubRequest[] = [];
  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const raw = item as Record<string, unknown>;
    const kind = typeof raw.kind === "string" ? kinds[raw.kind] : undefined;
    if (!kind || typeof raw.id !== "string" || !/^mcp-[0-9a-z-]{8,64}$/.test(raw.id)) continue;
    const url = kind === "open" && typeof raw.url === "string" ? raw.url : "";
    if (kind === "open" && !agentPageSite(url)) continue;
    found.push({ id: raw.id, kind, url });
  }
  return found;
}

/** The tab of a page an agent may open: a store tab (Shopee, Shopee Affiliate, TikTok Shop, TikTok Creator Center). */
export function agentPageSite(url: string): HubSiteId | null {
  const site = pageSite(url);
  return site && siteKind(site) === "product" ? site : null;
}

/** The platform of a store tab, as a scan names it. */
export function sitePlatform(site: HubSiteId): "shopee" | "tiktok_shop" | "" {
  if (site === "shopee" || site === "shopee_affiliate") return "shopee";
  return site === "tiktok_shop" || site === "tiktok_creator" ? "tiktok_shop" : "";
}

/** What the status line says once an agent opened a page. */
export const AGENT_OPENED = "Agent (Claude) đã mở trang này qua MCP. Hãy tự cuộn trang (và đăng nhập nếu cần) cho đến khi các thẻ sản phẩm cần xem hiện ra; agent sẽ quét những gì trang đang hiện, không tự cuộn hay bấm.";
/** Why an agent's scan did not run: the dialog is closed. */
export const AGENT_SCAN_CLOSED = "Cửa sổ Nguồn sản phẩm đang đóng. Hãy mở trang tìm kiếm hoặc danh sách sản phẩm Shopee / TikTok Shop (agent có thể mở bằng open_affiliate_source), cuộn để trang hiện các thẻ sản phẩm, rồi quét lại.";
/** Why an agent's request waits on the user: a review or Kho ứng viên covers the page. */
export const AGENT_COVERED = "Nguồn sản phẩm đang hiện bảng xem lại hoặc Kho ứng viên nên trang bị che. Hãy bấm “Quay lại trang”, cuộn trang để hiện các thẻ sản phẩm, rồi để agent thử lại.";
/** Why an agent's scan did not run on a 1688 / Taobao tab. */
export const AGENT_NOT_A_STORE = "Trang đang mở là 1688 / Taobao: chỉ quét được trang tìm kiếm hoặc danh sách sản phẩm Shopee / TikTok Shop. Hãy mở trang đó, cuộn để hiện các thẻ sản phẩm, rồi quét lại.";

/** The answer an agent's scan gets (`inbox_report`, MCP scan_affiliate_page). */
export function agentScanReport(scan: ListScan): Record<string, unknown> {
  return {
    state: "ANSWERED", message: scanNote(scan), url: scan.url, platform: scan.platform, page_total: scan.pageTotal, added: scan.added,
    updated: scan.updated, dropped: scan.dropped, remaining: scan.remaining, total: scan.total,
    new_keys: scan.newKeys.slice(0, AGENT_NEW_KEYS), new_keys_more: Math.max(0, scan.newKeys.length - AGENT_NEW_KEYS),
  };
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

/** What the save added besides the fields and photos (#1160): buyers' reviews and videos; "" when neither. */
export function extrasNote(reviews: number, videos: number, failed: ReadonlyArray<{ error: string }>, tried: number): string {
  const parts: string[] = [];
  if (reviews) parts.push(`Đã lưu ${reviews} đánh giá của người mua vào “Mô tả sản phẩm” (Viết kịch bản dùng làm tư liệu).`);
  if (tried) parts.push(videos ? `Đã thêm ${videos} video vào footage (cần kiểm định khớp mẫu trước khi dựng).` : "Chưa thêm được video nào.");
  if (failed.length) parts.push(`${failed.length} video không tải được: ${failed[0]?.error ?? ""}`);
  return parts.join(" ");
}

/** The line after "Lưu vào dự án". */
export function savedNote(name: string, added: number, failed: ReadonlyArray<{ error: string }>, tried: number): string {
  const parts = [`Đã lưu “${name || "sản phẩm"}” vào dự án.`];
  if (tried) parts.push(added ? `Đã thêm ${added} ảnh mẫu.` : "Chưa thêm được ảnh mẫu nào.");
  if (failed.length) parts.push(`${failed.length} ảnh không tải được: ${failed[0]?.error ?? ""}`);
  return parts.join(" ");
}
