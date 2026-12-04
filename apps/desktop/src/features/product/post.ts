import { askJson, type Provider } from "../ai/provider.ts";
import { PLATFORM_RULES } from "../seo/platforms.ts";

/**
 * Gói đăng bài (#1114): what `engine/dubflow/product/post.py` writes to `<project>\post_package\<run>\` for a finished
 * run, and the AI draft the page may write instead (with the user's own key; the engine checks it like its own).
 */
export type PostPlatform = "tiktok" | "facebook" | "youtube";
export const POST_PLATFORMS: readonly PostPlatform[] = ["tiktok", "facebook", "youtube"];
/** post.py LABELS */
export const POST_LABELS: Record<PostPlatform, string> = { tiktok: "TikTok", facebook: "Facebook Reels", youtube: "YouTube Shorts" };
/** post.py FILES */
export const POST_FILES: Record<PostPlatform, string> = { tiktok: "tiktok.txt", facebook: "facebook_reels.txt", youtube: "youtube_shorts.txt" };

export type PlatformPackage = { label: string; file: string; titles: string[]; description: string; hashtags: string[] };
export type PostPackage = {
  run: string; createdAt: number; source: "offline" | "ai"; name: string; price: string; affiliateLink: string;
  platforms: Record<PostPlatform, PlatformPackage>; pinnedComment: string; warnings: string[];
};
/** `product_post_package`: whether the run is a project's, its package (null until made), the package's folder and
 * what the AI may read about the run's product. */
export type PackageView = { inProject: boolean; package: PostPackage | null; folder: string; product: PostProduct };

const text = (value: unknown, limit: number): string => typeof value === "string" ? value.slice(0, limit) : "";
const texts = (value: unknown, count: number, limit: number): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === "string").slice(0, count).map((item) => item.slice(0, limit)) : [];

/** A package as the engine wrote it; null when it is not one. */
export function parsePackage(value: unknown): PostPackage | null {
  if (!value || typeof value !== "object") return null;
  const object = value as Record<string, unknown>;
  if (object.schema_version !== 1 || typeof object.run !== "string" || !/^run-[0-9a-f]{12}$/.test(object.run)) return null;
  const platforms = {} as Record<PostPlatform, PlatformPackage>;
  for (const platform of POST_PLATFORMS) {
    const item = ((object.platforms ?? {}) as Record<string, unknown>)[platform] as Record<string, unknown> | undefined;
    const rules = PLATFORM_RULES[platform];
    const titles = texts(item?.titles, 2, rules.titleMax);
    const description = text(item?.description, rules.descriptionMax);
    if (titles.length !== 2 || !description) return null;
    platforms[platform] = {
      label: POST_LABELS[platform], file: POST_FILES[platform], titles, description, hashtags: texts(item?.hashtags, rules.hashtagMax, 41),
    };
  }
  return {
    run: object.run,
    createdAt: typeof object.created_at === "number" ? object.created_at : 0,
    source: object.source === "ai" ? "ai" : "offline",
    name: text(object.name, 120), price: text(object.price, 60), affiliateLink: text(object.affiliate_link, 2048),
    platforms,
    pinnedComment: text(object.pinned_comment, 2400),
    warnings: texts(object.warnings, 20, 300),
  };
}

export function parsePackageView(value: unknown): PackageView {
  const object = (value ?? {}) as Record<string, unknown>;
  const product = (object.product ?? {}) as Record<string, unknown>;
  return {
    inProject: object.inProject === true, package: parsePackage(object.package), folder: text(object.folder, 4096),
    product: { name: text(product.name, 120), price: text(product.price, 60), features: texts(product.features, 8, 200), audience: text(product.audience, 200) },
  };
}

/** One platform's post to paste: the chosen title, the description, the hashtags. */
export function postText(post: PlatformPackage, title = 0): string {
  return [post.titles[title] ?? post.titles[0], post.description, post.hashtags.join(" ")].filter(Boolean).join("\n\n");
}

/** What the package's source line says. */
export function packageSource(pack: PostPackage): string {
  return pack.source === "ai" ? "Do AI viết từ thông tin sản phẩm." : "Bản nhanh từ thông tin sản phẩm (không gửi gì đi).";
}

// ---- The AI draft -----------------------------------------------------------------------------------------------------

/** What the AI is sent: never the affiliate link (it goes into the pinned comment as the project has it). */
export type PostProduct = { name: string; price: string; features: readonly string[]; audience: string };

const PLATFORM_SCHEMA = {
  type: "object",
  properties: {
    titles: { type: "array", items: { type: "string" } },
    description: { type: "string" },
    hashtags: { type: "array", items: { type: "string" } },
  },
  required: ["titles", "description", "hashtags"],
  additionalProperties: false,
};

export const POST_SCHEMA = {
  type: "object",
  properties: { tiktok: PLATFORM_SCHEMA, facebook: PLATFORM_SCHEMA, youtube: PLATFORM_SCHEMA },
  required: ["tiktok", "facebook", "youtube"],
  additionalProperties: false,
};

const limits = (platform: PostPlatform): string => {
  const rules = PLATFORM_RULES[platform];
  return `tiêu đề tối đa ${rules.titleMax} ký tự, mô tả tối đa ${rules.descriptionMax} ký tự, ${rules.hashtagMin}-${rules.hashtagMax} hashtag`;
};

export const POST_SYSTEM = `Bạn viết nội dung đăng bài cho video bán hàng ngắn dạng dọc bằng tiếng Việt, cho 3 nền tảng: tiktok (TikTok), facebook (Facebook Reels), youtube (YouTube Shorts).
Mỗi nền tảng trả về:
- titles: đúng 2 tiêu đề A và B, khác nhau rõ về góc tiếp cận, tự nhiên, đúng sản phẩm, không giật tít sai sự thật;
- description: mô tả nhiều dòng ngắn, nêu tên sản phẩm, giá (nếu có) và vài lợi ích;
- hashtags: hashtag phổ biến ở Việt Nam, viết liền không dấu chữ thường (ví dụ #noichienkhongdau).
Giới hạn: TikTok ${limits("tiktok")}; Facebook Reels ${limits("facebook")}; YouTube Shorts ${limits("youtube")}.
Quy tắc bắt buộc:
- Chỉ dùng thông tin sản phẩm được cung cấp. Không bịa giá, khuyến mãi, quà tặng, chứng nhận, số liệu.
- Không công bố y tế: không chữa bệnh, điều trị, đặc trị, khỏi bệnh, thay thế thuốc, ung thư, tiểu đường, huyết áp.
- Không nhắc giọng đọc AI, lồng tiếng AI, hay tên công cụ, phần mềm làm video.
- Không viết link, đường dẫn hay tên miền nào. Link mua được ghim riêng trong bình luận.
- TikTok và Facebook Reels: có thể kết bằng "Link mua ở bình luận ghim."
- YouTube Shorts: không dùng câu kiểu "bấm link xanh dưới bình luận", không nhắc link hay bình luận ghim; kết bằng lời mời theo dõi kênh hoặc lưu video; có #shorts.`;

/** The text the AI reads about the product. */
export function postPrompt(product: PostProduct): string {
  return [
    `Tên sản phẩm: ${product.name}`,
    product.price ? `Giá: ${product.price}` : "Giá: (không ghi)",
    product.features.length ? `Điểm nổi bật:\n${product.features.map((feature) => `- ${feature}`).join("\n")}` : "",
    product.audience ? `Dành cho: ${product.audience}` : "",
  ].filter(Boolean).join("\n");
}

/** Ask the chosen provider for a draft, with the user's own key; the engine checks it before it is written. */
export async function writePostDraft(provider: Provider, apiKey: string, product: PostProduct): Promise<unknown> {
  return askJson(provider, apiKey, { system: POST_SYSTEM, schema: POST_SCHEMA, effort: "low", parts: [{ text: postPrompt(product) }] });
}
