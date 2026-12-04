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
  { id: "shopee", label: "Shopee", kind: "product", hint: "shopee.vn: tìm sản phẩm, mở trang sản phẩm rồi bấm “Lưu sản phẩm vào dự án”." },
  { id: "shopee_affiliate", label: "Shopee Affiliate", kind: "product", hint: "affiliate.shopee.vn: đăng nhập, bấm “Lấy link” của sản phẩm, rồi “Dán link Affiliate từ Clipboard”." },
  { id: "tiktok_shop", label: "TikTok Shop", kind: "product", hint: "tiktok.com/shop: mở trang sản phẩm rồi bấm “Lưu sản phẩm vào dự án”." },
  { id: "tiktok_creator", label: "TikTok Creator Center", kind: "product", hint: "affiliate.tiktok.com: đăng nhập tài khoản nhà sáng tạo, sao chép link sản phẩm rồi “Dán link Affiliate từ Clipboard”." },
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

/** The line after "Lưu vào dự án". */
export function savedNote(name: string, added: number, failed: ReadonlyArray<{ error: string }>, tried: number): string {
  const parts = [`Đã lưu “${name || "sản phẩm"}” vào dự án.`];
  if (tried) parts.push(added ? `Đã thêm ${added} ảnh mẫu.` : "Chưa thêm được ảnh mẫu nào.");
  if (failed.length) parts.push(`${failed.length} ảnh không tải được: ${failed[0]?.error ?? ""}`);
  return parts.join(" ");
}
