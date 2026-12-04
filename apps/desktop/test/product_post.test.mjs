import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  packageSource, parsePackage, parsePackageView, POST_FILES, POST_LABELS, POST_PLATFORMS, POST_SCHEMA, POST_SYSTEM, postPrompt, postText,
} from "../src/features/product/post.ts";
import { PLATFORM_RULES } from "../src/features/seo/platforms.ts";

// Gói đăng bài (#1114): the page reads what engine/dubflow/product/post.py writes (the same fixture its tests check).
const fixture = JSON.parse(readFileSync(new URL("../../../tests/product/fixtures/post_package.json", import.meta.url), "utf8"));
const LINK = "https://s.shopee.vn/AbC123?utm=x";

{
  const pack = parsePackage(fixture);
  assert.ok(pack);
  assert.equal(pack.run, "run-0123456789ab");
  assert.equal(pack.source, "offline");
  assert.equal(pack.affiliateLink, LINK);
  assert.deepEqual(POST_PLATFORMS, ["tiktok", "facebook", "youtube"]);
  for (const platform of POST_PLATFORMS) {
    const post = pack.platforms[platform];
    assert.equal(post.label, POST_LABELS[platform]);
    assert.equal(post.file, POST_FILES[platform]);
    assert.equal(post.titles.length, 2);
    assert.ok(post.titles.every((title) => [...title].length <= PLATFORM_RULES[platform].titleMax));
    assert.ok(post.hashtags.length >= PLATFORM_RULES[platform].hashtagMin && post.hashtags.length <= PLATFORM_RULES[platform].hashtagMax);
    // the affiliate link is only in the pinned comment
    assert.ok(!JSON.stringify(post).includes("shopee"));
  }
  assert.equal(pack.pinnedComment, `Nồi chiên không dầu Lock&Lock 5.2L\nGiá: 1.290.000đ\nLink mua: ${LINK}`);
  assert.match(pack.platforms.facebook.description, /Link mua ở bình luận ghim\./);
  assert.doesNotMatch(pack.platforms.youtube.description, /link|bình luận/i);
  assert.equal(packageSource(pack), "Bản nhanh từ thông tin sản phẩm (không gửi gì đi).");
  assert.equal(packageSource({ ...pack, source: "ai" }), "Do AI viết từ thông tin sản phẩm.");
  const tiktok = pack.platforms.tiktok;
  assert.equal(postText(tiktok, 1), `${tiktok.titles[1]}\n\n${tiktok.description}\n\n${tiktok.hashtags.join(" ")}`);
}

{
  // anything else is not a package
  for (const broken of [null, "x", { ...fixture, schema_version: 2 }, { ...fixture, run: "../x" },
    { ...fixture, platforms: { ...fixture.platforms, youtube: { ...fixture.platforms.youtube, titles: ["một"] } } },
    { ...fixture, platforms: { ...fixture.platforms, tiktok: { ...fixture.platforms.tiktok, description: "" } } }]) {
    assert.equal(parsePackage(broken), null);
  }
  const view = parsePackageView({ inProject: true, package: null, folder: "D:\\x\\post_package\\run-0123456789ab",
    product: { name: "Nồi", price: "299.000đ", features: ["Ít dầu", 3], audience: "Gia đình", affiliate_link: LINK } });
  assert.deepEqual(view, { inProject: true, package: null, folder: "D:\\x\\post_package\\run-0123456789ab",
    product: { name: "Nồi", price: "299.000đ", features: ["Ít dầu"], audience: "Gia đình" } });
  assert.equal(parsePackageView({ inProject: false, package: null, folder: "", product: null }).inProject, false);
}

{
  // what the AI reads: the product, never the link; what it must not write
  const prompt = postPrompt({ name: "Nồi", price: "", features: ["Ít dầu", "Giòn"], audience: "" });
  assert.equal(prompt, "Tên sản phẩm: Nồi\nGiá: (không ghi)\nĐiểm nổi bật:\n- Ít dầu\n- Giòn");
  assert.doesNotMatch(prompt, /https?:/);
  assert.deepEqual(POST_SCHEMA.required, ["tiktok", "facebook", "youtube"]);
  for (const rule of ["Không viết link", "Không nhắc giọng đọc AI", "Không công bố y tế", "bấm link xanh dưới bình luận", "#shorts"]) {
    assert.ok(POST_SYSTEM.includes(rule), rule);
  }
  for (const platform of POST_PLATFORMS) {
    const rules = PLATFORM_RULES[platform];
    assert.ok(POST_SYSTEM.includes(`tiêu đề tối đa ${rules.titleMax} ký tự, mô tả tối đa ${rules.descriptionMax} ký tự, ${rules.hashtagMin}-${rules.hashtagMax} hashtag`));
  }
}

console.log("product post package tests passed");
