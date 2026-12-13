//! Nguồn sản phẩm, the Affiliate Hub (ADR-0065, #1111): the real Shopee and TikTok Shop pages inside DubFlow.
//!
//! - **The page.** A webview of its own over the dialog's box ([`EMBED`]). It shares the app's browser profile, so a
//!   login made here is kept, and no script is added to it: the user logs in, searches and makes affiliate links on the
//!   site itself. There is no hidden window, no API call, and no automatic click, scroll or request on Shopee or TikTok.
//!   The page closes with the dialog.
//! - **Reading.** Only when the user presses "Lưu sản phẩm vào dự án", and only on an https page of the Shopee or
//!   TikTok allowlist ([`readable`]): [`READ_SCRIPT`], a fixed script, reads what the page shows (name, price,
//!   description, commission when shown, photos, short affiliate links) and returns it as text. It never clicks,
//!   scrolls, fetches or reads a password field. Everything it returns is untrusted: [`parse_read`] keeps text without
//!   control or direction characters within the project's limits, links on the allowlists only, photos on the image
//!   CDN allowlist only, and names each field it did not find so the user can type it.
//! - **Clipboard.** "Dán link Affiliate từ Clipboard" reads the clipboard's text ([`affiliate_clipboard_link`]) and keeps
//!   the first https link on the Shopee / TikTok Shop allowlist ([`clipboard_link`]); nothing else of the clipboard
//!   leaves this module.
//! - **Quét danh sách trên trang** (#1133). Only when the user presses it, and only on an https page of the Shopee or
//!   TikTok allowlist (checked before every run): [`LIST_SCRIPT`], a fixed read-only script, reads the product cards
//!   the page shows (link, text, photo, shop) in runs of [`LIST_BATCH`] until every card is read, so a page of any
//!   length loses none. `affiliate_candidates` checks each card and adds it to Kho ứng viên (no ceiling); a card whose
//!   link is not a product page of the allowlists is counted, not kept. "Mở trang sản phẩm" there moves this page to a
//!   product of the store ([`affiliate_view_go`]).
//! - **Photos.** The photos the user keeps are downloaded by `product_match::product_reference_fetch`.
//! - **1688 / Taobao** (#1112). Two more tabs open those sites for a search by photo: the user presses the page's own
//!   camera button and picks a reference photo (the project's `reference\` folder opens beside it), or drags one from
//!   Explorer onto the page; this page alone lets files dropped on it reach the page. "Lấy từ khóa & video từ trang" runs
//!   [`SOURCE_SCRIPT`], a fixed read-only script, on an https 1688 / Taobao / Tmall page only: the Chinese titles shown
//!   and the intro videos the page holds. [`parse_source`] keeps titles with Chinese text (at most 10, 100 characters)
//!   and videos on `*.alicdn.com` / `cloud.video.taobao.com` only (at most 5).
//! - **Opening a link** (#1160). The dialog's address box and Bán hàng's "Mở trang" open a page the user pasted
//!   ([`hub_page`]): an https page of the Shopee, TikTok, 1688 or Taobao / Tmall allowlist, never a short affiliate link.
//! - **Shopee videos and buyers' reviews** (#1160). The same reading also keeps the videos the product page holds on
//!   Shopee's video servers (the shop's own, and buyers' videos in their reviews), the reviews the page shows (stars,
//!   the variant bought and what the buyer wrote; never the buyer's name) and the buyers' photos in them.
//! - **An agent's requests** (#1303, ADR-0065 amendment). Through the inbox (`inbox.rs`), an agent may have the open app
//!   load one page of [`agent_page`] in this dialog, shown, as if the user pasted it, and run [`affiliate_list_scan`] on
//!   the page shown. Nothing else: the user still scrolls, logs in and searches on the page; no loop, hidden window,
//!   API call or added script. [`affiliate_view_state`] reads the page's address; [`LAST_SCAN`] records each scan.

use serde::{Deserialize, Serialize};

use crate::product_footage::{SHOPEE_VIDEO_HOSTS, VIDEO_HOSTS};
use crate::product_project::{allowed_url, host_allowed, MEDIA_HOSTS, SHOPEE_HOSTS, SOURCE_HOSTS, TIKTOK_HOSTS};
use crate::affiliate_candidates;
use crate::{fail, open_embedded, Embed, EmbeddedView, ViewBounds};

pub const VIEW: &str = "affiliate";
/// Stands in for [`VIEW`] where child webviews cannot be created: a frameless window kept over the dialog's box.
pub const FALLBACK_WINDOW: &str = "affiliate-window";
/// Files dragged from Explorer reach the page (1688 / Taobao's own photo search box), not DubFlow.
const EMBED: Embed = Embed { child: VIEW, window: FALLBACK_WINDOW, title: "Nguồn sản phẩm", script: None, keep_popups: true, drops: true };

/// The start pages (tabs of the dialog), by id.
pub const SITES: [(&str, &str); 6] = [
    ("shopee", "https://shopee.vn/"),
    ("shopee_affiliate", "https://affiliate.shopee.vn/"),
    ("tiktok_shop", "https://www.tiktok.com/shop"),
    ("tiktok_creator", "https://affiliate.tiktok.com/"),
    ("1688", "https://www.1688.com/"),
    ("taobao", "https://www.taobao.com/"),
];
/// Short affiliate links ("Lấy link" / "Chia sẻ"): the only links the page reading offers as the affiliate link.
pub const SHORT_LINK_HOSTS: [&str; 6] = ["s.shopee.vn", "shope.ee", "shp.ee", "vn.shp.ee", "vt.tiktok.com", "vm.tiktok.com"];

const MAX_READ_BYTES: usize = 1024 * 1024;
const MAX_CLIPBOARD_CHARS: usize = 64 * 1024;
const MAX_PHOTOS: usize = 20;
const MAX_LINKS: usize = 5;
// The project's own limits (product_project.rs::normalize); the description goes into "Mô tả sản phẩm" (12 000).
const NAME_LIMIT: usize = 120;
const PRICE_LIMIT: usize = 60;
const DESCRIPTION_LIMIT: usize = 8000;
const SHOP_LIMIT: usize = 120;
const COMMISSION_LIMIT: usize = 20;
/// Videos kept from one reading (#1160): the download takes at most 5 at a time.
const MAX_PAGE_VIDEOS: usize = 10;
/// Buyers' reviews kept from one reading, and the length of each.
const MAX_REVIEWS: usize = 20;
const REVIEW_LIMIT: usize = 600;
const VARIANT_LIMIT: usize = 80;
/// Buyers' photos kept from one reading (offered as reference photos, not ticked at first).
const MAX_BUYER_PHOTOS: usize = 12;

/// The start page of a tab.
pub fn site_url(site: &str) -> Result<tauri::Url, String> {
    let (_, url) = SITES.iter().find(|(id, _)| *id == site).ok_or_else(|| fail("Trang nguồn sản phẩm không hợp lệ"))?;
    tauri::Url::parse(url).map_err(|error| fail(error.to_string()))
}

/// The platform of a page DubFlow may read: an https page on the Shopee or TikTok allowlist.
pub fn readable(url: &tauri::Url) -> Option<&'static str> {
    if url.scheme() != "https" || url.port().is_some() || !url.username().is_empty() || url.password().is_some() {
        return None;
    }
    let host = url.host_str()?.to_ascii_lowercase();
    if host_allowed(&host, &SHOPEE_HOSTS) {
        Some("shopee")
    } else if host_allowed(&host, &TIKTOK_HOSTS) {
        Some("tiktok_shop")
    } else {
        None
    }
}

/// The source of a page DubFlow may read titles and videos from: an https page on 1688 (`1688`) or Taobao / Tmall
/// (`taobao`).
pub fn source_page(url: &tauri::Url) -> Option<&'static str> {
    if url.scheme() != "https" || url.port().is_some() || !url.username().is_empty() || url.password().is_some() {
        return None;
    }
    let host = url.host_str()?.to_ascii_lowercase();
    if !host_allowed(&host, &SOURCE_HOSTS) {
        return None;
    }
    Some(if host_allowed(&host, &["1688.com", "*.1688.com"]) { "1688" } else { "taobao" })
}

/// Reads the Chinese titles a 1688 / Taobao page shows (its heading, then product cards in the top three screens,
/// then its `og:title` and title) and the intro videos it holds (`video` / `source` addresses, `og:video`). Read
/// only, run once per press of "Lấy từ khóa & video từ trang"; checked again by [`parse_source`].
pub const SOURCE_SCRIPT: &str = r##"(() => {
  const flat = (value, limit) => String(value == null ? "" : value).replace(/\s+/g, " ").trim().slice(0, limit);
  const abs = (value) => { try { return new URL(String(value || ""), location.href).href; } catch (e) { return ""; } };
  const shown = (el) => {
    if (!el || !el.getClientRects().length) return false;
    const box = el.getBoundingClientRect();
    if (box.width < 2 || box.height < 2) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none" && style.opacity !== "0";
  };
  const meta = (name) => flat((document.querySelector(`meta[property='${name}'], meta[name='${name}']`) || {}).content, 2000);
  const CJK = /[\u3400-\u9fff]/;
  const result = { url: location.href, canonical: "", titles: [], videos: [] };
  try {
    const canonical = document.querySelector("link[rel='canonical']");
    result.canonical = canonical ? abs(canonical.getAttribute("href")) : "";
    const addTitle = (value) => {
      const text = flat(value, 200).replace(/\s*[-_|–]\s*(淘宝网|天猫|tmall\.com天猫|阿里巴巴|1688\.com|1688)\s*$/i, "");
      if (CJK.test(text) && !result.titles.includes(text) && result.titles.length < 30) result.titles.push(text);
    };
    const heading = Array.from(document.querySelectorAll("h1")).find(shown);
    if (heading) addTitle(heading.innerText);
    const top = window.innerHeight * 3;
    for (const el of document.querySelectorAll("[class*='title' i], [title]")) {
      if (result.titles.length >= 30) break;
      if (!shown(el) || el.getBoundingClientRect().top + window.scrollY > top) continue;
      addTitle(el.getAttribute("title") || el.innerText);
    }
    addTitle(meta("og:title"));
    addTitle(document.title);
    const addVideo = (value) => { const url = abs(value); if (url.startsWith("https://") && !result.videos.includes(url) && result.videos.length < 20) result.videos.push(url); };
    for (const video of document.querySelectorAll("video")) {
      addVideo(video.currentSrc || video.getAttribute("src"));
      for (const source of video.querySelectorAll("source[src]")) addVideo(source.getAttribute("src"));
    }
    addVideo(meta("og:video"));
    addVideo(meta("og:video:url"));
  } catch (error) {
    return JSON.stringify({ error: String(error).slice(0, 200) });
  }
  return JSON.stringify(result);
})()"##;

#[derive(Deserialize, Default)]
#[serde(default)]
struct RawSource {
    url: String,
    canonical: String,
    titles: Vec<String>,
    videos: Vec<String>,
    error: Option<String>,
}

/// What "Lấy từ khóa & video từ trang" read from a 1688 / Taobao page, checked.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct SourceRead {
    /// `1688` or `taobao` (the footage items' origin).
    pub platform: &'static str,
    pub page_url: String,
    pub keywords: Vec<String>,
    pub videos: Vec<String>,
}

/// Text with at least three Chinese characters: a title, not a menu label such as 首页 or 店铺.
fn chinese(value: &str) -> bool {
    value.chars().filter(|ch| ('\u{3400}'..='\u{9FFF}').contains(ch)).count() >= 3
}

/// The reading of a 1688 / Taobao page, checked (see the module notes).
pub fn parse_source(platform: &'static str, json_text: &str) -> Result<SourceRead, String> {
    if json_text.len() > MAX_READ_BYTES {
        return Err(fail("Trang trả về quá nhiều dữ liệu; hãy mở đúng trang sản phẩm rồi thử lại"));
    }
    let inner: String = serde_json::from_str(json_text).map_err(|_| fail("Trang chưa sẵn sàng; hãy đợi trang tải xong rồi thử lại"))?;
    let raw: RawSource = serde_json::from_str(&inner).map_err(|_| fail("Không đọc được tiêu đề và video trên trang"))?;
    if let Some(error) = raw.error.as_deref() {
        return Err(fail(format!("Không đọc được trang: {}", text(error, 160, false))));
    }
    let mut keywords: Vec<String> = Vec::new();
    for title in raw.titles.iter().take(30).map(|title| text(title, 100, false)).filter(|title| chinese(title)) {
        if !keywords.contains(&title) && keywords.len() < 10 {
            keywords.push(title);
        }
    }
    let mut videos: Vec<String> = Vec::new();
    for link in raw.videos.iter().take(20).filter_map(|value| allowed_url(value, &VIDEO_HOSTS).filter(|link| !link.is_empty())) {
        if !videos.contains(&link) && videos.len() < 5 {
            videos.push(link);
        }
    }
    let page_url = [&raw.canonical, &raw.url].iter()
        .find_map(|candidate| allowed_url(candidate.split('#').next().unwrap_or_default(), &SOURCE_HOSTS).filter(|link| !link.is_empty()))
        .unwrap_or_default();
    Ok(SourceRead { platform, page_url, keywords, videos })
}

/// Reads what the product page shows, run once per press of "Lưu sản phẩm vào dự án". Read only: no click, scroll,
/// network request or password field. The page's own schema.org Product (its `ld+json`) and `og:` tags fill only
/// what the visible page does not show plainly. Everything returned is checked again by [`parse_read`].
pub const READ_SCRIPT: &str = r##"(() => {
  const flat = (value, limit) => String(value == null ? "" : value).replace(/\s+/g, " ").trim().slice(0, limit);
  const block = (value, limit) => String(value == null ? "" : value).replace(/\r\n?/g, "\n").split("\n")
    .map((line) => line.replace(/[ \t\f\v ]+/g, " ").trim()).join("\n").replace(/\n{3,}/g, "\n\n").trim().slice(0, limit);
  const abs = (value) => { try { return new URL(String(value || ""), location.href).href; } catch (e) { return ""; } };
  const shown = (el) => {
    if (!el || !el.getClientRects().length) return false;
    const box = el.getBoundingClientRect();
    if (box.width < 2 || box.height < 2) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none" && style.opacity !== "0";
  };
  const meta = (name) => flat((document.querySelector(`meta[property='${name}'], meta[name='${name}']`) || {}).content, 4000);
  const SHORT = /^https:\/\/(s\.shopee\.vn|shope\.ee|shp\.ee|vn\.shp\.ee|vt\.tiktok\.com|vm\.tiktok\.com)\/[^\s"'<>]+$/i;
  const result = { url: location.href, canonical: "", name: "", price: "", description: "", shop: "", commission: "", rating: "", sold: "",
    estCommission: "", images: [], links: [], videos: [], reviews: [], buyerImages: [] };
  try {
    let product = null;
    for (const script of document.querySelectorAll("script[type='application/ld+json']")) {
      let data = null;
      try { data = JSON.parse(script.textContent || ""); } catch (e) { continue; }
      const queue = [].concat(data);
      for (let i = 0; i < queue.length && i < 50 && !product; i++) {
        const item = queue[i];
        if (!item || typeof item !== "object") continue;
        if (Array.isArray(item["@graph"])) queue.push(...item["@graph"]);
        if ([].concat(item["@type"] || []).map(String).includes("Product")) product = item;
      }
      if (product) break;
    }
    product = product || {};
    const offer = [].concat(product.offers || [])[0] || {};
    const canonical = document.querySelector("link[rel='canonical']");
    result.canonical = canonical ? abs(canonical.getAttribute("href")) : "";

    const heading = Array.from(document.querySelectorAll("h1")).find(shown);
    result.name = flat(heading && heading.innerText, 300) || flat(product.name, 300)
      || flat(meta("og:title").replace(/\s*[|\-–]\s*(Shopee Việt Nam|Shopee|TikTok Shop|TikTok)\s*$/i, ""), 300);

    // The price is the largest price text near the top of the page (suggestions further down are other products).
    const PRICE = /^(?:₫\s?\d[\d.,]*(?:\s?[-–]\s?₫?\s?\d[\d.,]*)?|\d[\d.,]*\s?(?:₫|đ|VND|vnđ)(?:\s?[-–]\s?\d[\d.,]*\s?(?:₫|đ|VND|vnđ)?)?)$/i;
    const LABEL = /^(mô tả sản phẩm|chi tiết sản phẩm|mô tả|product description|description|product details)$/i;
    const top = window.innerHeight * 2;
    let size = 0;
    const all = document.body ? document.body.getElementsByTagName("*") : [];
    for (let i = 0; i < all.length && i < 20000; i++) {
      const el = all[i];
      if (el.childElementCount > 3 || el.tagName === "SCRIPT" || el.tagName === "STYLE") continue;
      const text = flat(el.textContent, 80);
      if (!text || text.length > 60) continue;
      if (PRICE.test(text) && shown(el) && el.getBoundingClientRect().top + window.scrollY <= top) {
        const fontSize = parseFloat(getComputedStyle(el).fontSize) || 0;
        if (fontSize > size) { size = fontSize; result.price = text; }
      } else if (!result.description && el.childElementCount === 0 && LABEL.test(text) && shown(el)) {
        let node = el;
        for (let depth = 0; depth < 3 && node && !result.description; depth++) {
          const next = node.nextElementSibling;
          if (next && shown(next)) result.description = block(next.innerText, 12000);
          node = node.parentElement;
        }
      }
    }
    if (!result.price && offer.price !== undefined && isFinite(Number(offer.price))) {
      const currency = flat(offer.priceCurrency, 8).toUpperCase();
      result.price = Number(offer.price).toLocaleString("vi-VN") + (!currency || currency === "VND" ? "₫" : " " + currency);
    }
    result.description = result.description || block(product.description, 12000) || meta("og:description") || meta("description");

    const named = Array.from(document.querySelectorAll("[class*='shop-name' i], [class*='shopname' i], [class*='seller-name' i], [class*='store-name' i], [data-e2e*='shop-name' i]")).find(shown);
    result.shop = flat(named && named.innerText, 200);
    if (!result.shop) {
      // Shopee: the box with "Xem Shop" starts with the shop's name.
      const visit = Array.from(document.querySelectorAll("a, button")).find((el) => /^(xem shop|view shop|visit shop|ghé shop)$/i.test(flat(el.textContent, 30)) && shown(el));
      let box = visit ? visit.parentElement : null;
      for (let depth = 0; box && depth < 5 && !result.shop; depth++, box = box.parentElement) {
        const lines = String(box.innerText || "").split("\n").map((line) => flat(line, 200)).filter(Boolean);
        const name = lines.find((line) => !/^(xem shop|view shop|visit shop|chat ngay|chat now|yêu thích|mall|online|đang hoạt động|theo dõi|follow)/i.test(line) && !/^\d/.test(line));
        if (lines.length >= 3 && name) result.shop = name;
      }
    }

    const text = String(document.body ? document.body.innerText : "").slice(0, 300000);
    const lines = text.split("\n").map((line) => flat(line, 200)).filter(Boolean).slice(0, 20000);
    // Shopee Affiliate's "Chi tiết Hoa hồng Sản phẩm": the rate of the "Mạng xã hội" channel (where a video earns), on
    // its line or one of the three after it; else the first rate after a commission label.
    for (let i = 0; i < lines.length && !result.commission; i++) {
      if (!/mạng xã hội|social media/i.test(lines[i])) continue;
      for (let j = i; j < lines.length && j <= i + 3 && !result.commission; j++) {
        const found = /(\d{1,2}(?:[.,]\d{1,2})?)\s?%/.exec(lines[j]);
        if (found) result.commission = found[1] + "%";
      }
    }
    if (!result.commission) {
      const commission = text.match(/(?:hoa\s*hồng|commission)[^\n%]{0,40}?(\d{1,2}(?:[.,]\d{1,2})?\s?%)/i);
      result.commission = commission ? commission[1].replace(/\s/g, "") : "";
    }
    // "Hoa hồng ước tính": the amount on its line (after the label) or on one of the two after it.
    const MONEY = /₫\s?\d[\d.,]*|\d[\d.,]*\s?(?:₫|đ(?![\p{L}])|vnđ|vnd)/iu;
    for (let i = 0; i < lines.length && !result.estCommission; i++) {
      const label = /hoa\s*hồng\s*ước\s*tính|estimated\s*commission/i.exec(lines[i]);
      if (!label) continue;
      for (let j = i; j < lines.length && j <= i + 2 && !result.estCommission; j++) {
        const found = MONEY.exec(j === i ? lines[j].slice(label.index + label[0].length) : lines[j]);
        if (found) result.estCommission = found[0];
      }
    }
    // The rating: "4.9" beside stars or "/5", or on a line of its own with a count of ratings in the three after it.
    for (let i = 0; i < lines.length && !result.rating; i++) {
      const beside = /(?:★|⭐)\s?([1-5][.,]\d)(?![\d.,])|(?:^|\s)([1-5][.,]\d)\s?(?:★|⭐|\/\s?5)(?![\d])/.exec(lines[i]);
      if (beside) result.rating = beside[1] || beside[2];
      else if (/^[1-5][.,]\d$/.test(lines[i]) && lines.slice(i + 1, i + 4).some((line) => /đánh giá|ratings?|reviews?/i.test(line))) result.rating = lines[i];
    }
    // How many were sold: "Đã bán 10k+", "10k+ lượt bán", or a number on the line before "Đã bán".
    for (let i = 0; i < lines.length && !result.sold; i++) {
      const found = /(?:đã bán|sold)\s*:?\s*\d[\d.,]*\s?[kKmM]?\+?|\d[\d.,]*\s?[kKmM]?\+?\s*(?:đã bán|lượt bán|sold)/i.exec(lines[i]);
      if (found) result.sold = found[0];
      else if (/^(đã bán|sold|lượt bán)$/i.test(lines[i]) && i > 0 && /^\d[\d.,]*\s?[kKmM]?\+?$/.test(lines[i - 1])) result.sold = lines[i - 1] + " " + lines[i];
    }

    const addImage = (value) => { const url = abs(value); if (url.startsWith("https://") && !result.images.includes(url) && result.images.length < 60) result.images.push(url); };
    for (const value of [].concat(product.image || [])) addImage(typeof value === "string" ? value : value && (value.url || value.contentUrl));
    addImage(meta("og:image"));
    for (const img of document.images) {
      if (!shown(img)) continue;
      const box = img.getBoundingClientRect();
      if (box.width >= 48 && box.height >= 48 && box.top + window.scrollY <= top) addImage(img.currentSrc || img.src);
    }
    for (const el of document.querySelectorAll("[style*='background-image']")) {
      const found = /url\(["']?([^"')]+)["']?\)/.exec(el.style.backgroundImage || "");
      const box = el.getBoundingClientRect();
      if (found && shown(el) && box.width >= 48 && box.height >= 48 && box.top + window.scrollY <= top) addImage(found[1]);
    }

    const addLink = (value) => { const link = flat(value, 2100).replace(/[.,;:!?)\]}>"'”’]+$/, ""); if (SHORT.test(link) && !result.links.includes(link) && result.links.length < 20) result.links.push(link); };
    for (const el of document.querySelectorAll("input:not([type='password']):not([type='hidden']), textarea")) {
      if (shown(el)) for (const found of String(el.value || "").match(/https:\/\/[^\s"'<>]+/gi) || []) addLink(found);
    }
    for (const found of text.match(/https:\/\/[^\s"'<>]+/gi) || []) addLink(found);
    for (const a of document.querySelectorAll("a[href]")) { const href = abs(a.getAttribute("href")); if (SHORT.test(href) && shown(a)) addLink(href); }

    // #1160: buyers' reviews the page shows ("Đánh giá sản phẩm") and the videos it holds. A review is the largest
    // block, up to 8 levels above its date line ("2024-05-12 14:03 | Phân loại hàng: Trắng"), that holds one date
    // only; its lines after the date are kept, never the buyer's name above it. Shopee lists a few reviews at a time:
    // the user scrolls to them (and may filter "Có Hình Ảnh / Video") before pressing.
    const DATE = /^(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[-\/]\d{1,2}[-\/]\d{4})\s+\d{1,2}:\d{2}/;
    const NOISE = /^(?:\d+|\d{1,2}:\d{2}|hữu ích\??|helpful\??|báo cáo|report|xem thêm|thu gọn|see more|show less|\d+\s*(?:lượt thích|likes?))$/i;
    const STOP = /^(?:phản hồi của người bán|seller'?s? response)/i;
    const blocks = [];
    for (let i = 0; i < all.length && i < 20000 && blocks.length < 30; i++) {
      const el = all[i];
      if (el.childElementCount > 6) continue;
      const own = el.textContent || "";
      if (own.length > 300 || !DATE.test(flat(own, 300)) || !shown(el)) continue;
      if (Array.from(el.children).some((child) => DATE.test(flat(child.textContent, 300)))) continue;
      let block = el;
      for (let depth = 0; depth < 8 && block.parentElement && block.parentElement !== document.body; depth++) {
        const above = String(block.parentElement.innerText || "");
        if (above.length > 4000 || above.split("\n").filter((line) => DATE.test(line.trim())).length > 1) break;
        block = block.parentElement;
      }
      if (!blocks.some((known) => known.contains(block) || block.contains(known))) blocks.push(block);
    }
    const addVideo = (value, buyer) => {
      if (!value) return;
      const url = abs(value);
      if (url.startsWith("https://") && !result.videos.some((item) => item.url === url) && result.videos.length < 30) result.videos.push({ url, buyer });
    };
    const addBuyerImage = (value) => { const url = value ? abs(value) : ""; if (url.startsWith("https://") && !result.buyerImages.includes(url) && result.buyerImages.length < 30) result.buyerImages.push(url); };
    for (const block of blocks) {
      const lines = String(block.innerText || "").split("\n").map((line) => flat(line, 1000)).filter(Boolean);
      const at = lines.findIndex((line) => DATE.test(line));
      if (at < 0) continue;
      const kept = [];
      for (const line of lines.slice(at + 1)) {
        if (STOP.test(line)) break;
        if (!NOISE.test(line)) kept.push(line);
      }
      let media = 0;
      for (const video of block.querySelectorAll("video")) {
        media++;
        addVideo(video.currentSrc || video.getAttribute("src"), true);
        for (const source of video.querySelectorAll("source[src]")) addVideo(source.getAttribute("src"), true);
      }
      for (const el of block.querySelectorAll("img, [style*='background-image']")) {
        const box = el.getBoundingClientRect();
        if (box.width < 56 || box.height < 56 || !shown(el)) continue;
        const found = el.tagName === "IMG" ? (el.currentSrc || el.src) : (/url\(["']?([^"')]+)["']?\)/.exec(el.style.backgroundImage || "") || [])[1];
        if (found) { media++; addBuyerImage(found); }
      }
      const stars = block.querySelectorAll("[class*='solid--active']").length;
      const variant = (/(?:phân loại(?: hàng)?|variation)\s*:\s*(.+)$/i.exec(lines[at]) || [])[1];
      if (kept.length && result.reviews.length < 30) result.reviews.push({ stars, variant: flat(variant, 120), text: kept.join(" / ").slice(0, 1200), media });
    }
    // The shop's product video (the page's gallery, once played) and a buyer's video opened from a review.
    for (const video of document.querySelectorAll("video")) {
      const buyer = blocks.some((block) => block.contains(video)) || Boolean(video.closest("[class*='rating' i], [class*='review' i]"));
      addVideo(video.currentSrc || video.getAttribute("src"), buyer);
      for (const source of video.querySelectorAll("source[src]")) addVideo(source.getAttribute("src"), buyer);
    }
    for (const name of ["og:video", "og:video:url", "og:video:secure_url"]) addVideo(meta(name), false);
  } catch (error) {
    return JSON.stringify({ error: String(error).slice(0, 200) });
  }
  return JSON.stringify(result);
})()"##;

/// Reads the product cards a list page shows (a search, a category, Shopee Affiliate's or TikTok's offer list), run
/// only when the user presses "Quét danh sách trên trang". Read only: no click, scroll, network request or form; the
/// page shows what the user scrolled to, and that is what is read. A card is the largest element (up to 8 levels
/// above a product link) that holds one product only; it gives its link, text lines, first photo, shop name and the
/// short texts of its pictures and labels (a Mall / Yêu thích+ / Xtra badge drawn as a picture). The
/// host replaces `__START__` and `__BATCH__` to read the cards `START..START+BATCH` of the page's `total`, so a page
/// with any number of cards is read in several runs. Everything returned is checked by
/// `affiliate_candidates::parse_batch`.
pub const LIST_SCRIPT: &str = r##"(() => {
  const START = __START__, BATCH = __BATCH__;
  const flat = (value, limit) => String(value == null ? "" : value).replace(/\s+/g, " ").trim().slice(0, limit);
  const abs = (value) => { try { return new URL(String(value || ""), location.href).href; } catch (e) { return ""; } };
  const keyOf = (href) => {
    let url = null;
    try { url = new URL(href); } catch (e) { return ""; }
    if (url.protocol !== "https:") return "";
    const host = url.hostname.toLowerCase(), path = url.pathname;
    if (/(^|\.)shopee\.vn$|^shopee\.com\.vn$/.test(host)) {
      const offer = /^\/offer\/product_offer\/(\d+)(?:\/(\d+))?/.exec(path);
      const found = /-i\.\d+\.(\d+)/.exec(path) || /^\/product\/\d+\/(\d+)/.exec(path);
      return found ? "shopee:" + found[1] : offer ? "shopee:" + (offer[2] || offer[1]) : "";
    }
    if (/(^|\.)tiktok\.com$/.test(host)) {
      const found = /\/(?:product|pdp)\/(?:[^?#]*\/)?(\d{6,})/.exec(path) || /^(\d{6,})$/.exec(url.searchParams.get("product_id") || "");
      if (found) return "tiktok_shop:" + found[1];
      // A product page without a readable id is one product by its link (never by its title).
      return /\/(?:product|pdp)\/[^/]/.test(path) ? "tiktok_shop:url:" + host + path : "";
    }
    return "";
  };
  const shown = (el) => {
    if (!el.getClientRects().length) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none";
  };
  const result = { url: location.href, total: 0, start: START, cards: [] };
  try {
    const anchors = [];
    for (const a of document.querySelectorAll("a[href]")) {
      const href = abs(a.getAttribute("href"));
      const key = keyOf(href);
      if (key && shown(a)) anchors.push({ a, href, key });
    }
    // Each element up to 8 levels above a product link learns which products it holds.
    const holds = new Map();
    for (const { a, key } of anchors) {
      let el = a;
      for (let depth = 0; el && el !== document.body && depth < 9; depth++, el = el.parentElement) {
        let keys = holds.get(el);
        if (!keys) holds.set(el, keys = new Set());
        keys.add(key);
      }
    }
    const groups = new Map();
    for (const { a, href, key } of anchors) {
      if (groups.has(key)) continue;
      let card = a;
      for (let el = a.parentElement, depth = 1; el && el !== document.body && depth < 9; depth++, el = el.parentElement) {
        const keys = holds.get(el);
        if (!keys || keys.size > 1) break;
        card = el;
      }
      groups.set(key, { a, href, card });
    }
    const cards = Array.from(groups.values());
    result.total = cards.length;
    for (const { a, href, card } of cards.slice(START, START + BATCH)) {
      const lines = String(card.innerText || card.textContent || "").split("\n").map((line) => flat(line, 160)).filter(Boolean).slice(0, 24);
      let title = "";
      const alts = Array.from(card.querySelectorAll("img[alt]")).map((img) => img.getAttribute("alt"));
      for (const value of [a.getAttribute("title"), a.getAttribute("aria-label"), ...alts]) {
        const named = flat(value, 300);
        if (named.length >= 8 && named.includes(" ")) { title = named; break; }
      }
      let image = "";
      for (const img of card.querySelectorAll("img")) {
        const src = abs(img.currentSrc || img.src || img.getAttribute("data-src"));
        if (src.startsWith("https://")) { image = src; break; }
      }
      if (!image) {
        for (const el of [card, ...card.querySelectorAll("[style*='background-image']")]) {
          const found = /url\(["']?([^"')]+)["']?\)/.exec((el.style && el.style.backgroundImage) || "");
          if (found && abs(found[1]).startsWith("https://")) { image = abs(found[1]); break; }
        }
      }
      const named = card.querySelector("[class*='shop-name' i], [class*='shopname' i], [class*='seller-name' i], [class*='store-name' i], [data-e2e*='shop-name' i]");
      // A shop's badge (Mall, Yêu thích+) or HOA HỒNG XTRA drawn as a picture: the short texts of its pictures and labels.
      const badges = [];
      for (const el of card.querySelectorAll("img[alt], [aria-label], [title]")) {
        for (const value of [el.getAttribute("alt"), el.getAttribute("aria-label"), el.getAttribute("title")]) {
          const label = flat(value, 60);
          if (label && label.length <= 40 && !badges.includes(label) && badges.length < 12) badges.push(label);
        }
        if (badges.length >= 12) break;
      }
      result.cards.push({ href, title, lines, image, shop: flat(named && (named.innerText || named.textContent), 200), badges });
    }
  } catch (error) {
    return JSON.stringify({ error: String(error).slice(0, 200) });
  }
  return JSON.stringify(result);
})()"##;

/// The cards one run of [`LIST_SCRIPT`] reads at most; a page with more is read in several runs.
const LIST_BATCH: usize = 150;
const MIN_LIST_BATCH: usize = 10;
/// A run's answer is at most this large; a larger one is read again in smaller runs.
const MAX_LIST_BYTES: usize = 8 * 1024 * 1024;
/// Runs of one scan at most (300 000 cards at full runs): past it the scan keeps what it read and says how many cards
/// are left.
const MAX_LIST_RUNS: usize = 2000;

#[derive(Deserialize, Default)]
#[serde(default, rename_all = "camelCase")]
struct RawRead {
    url: String,
    canonical: String,
    name: String,
    price: String,
    description: String,
    shop: String,
    commission: String,
    rating: String,
    sold: String,
    est_commission: String,
    images: Vec<String>,
    links: Vec<String>,
    videos: Vec<RawVideo>,
    reviews: Vec<RawReview>,
    buyer_images: Vec<String>,
    error: Option<String>,
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct RawVideo {
    url: String,
    buyer: bool,
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct RawReview {
    stars: u32,
    variant: String,
    text: String,
    media: u32,
}

/// A video the product page holds on Shopee's video servers (#1160).
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct PageVideo {
    pub url: String,
    /// In a buyer's review (else the shop's own video).
    pub buyer: bool,
}

/// A buyer's review the product page shows (#1160), without the buyer's name.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct BuyerReview {
    /// 1–5, or 0 when the page did not show the stars plainly.
    pub stars: u8,
    /// The variant bought ("Phân loại hàng: …"), else "".
    pub variant: String,
    /// What the buyer wrote, one line.
    pub text: String,
    /// The review holds photos or videos.
    pub media: bool,
}

/// What "Lưu sản phẩm vào dự án" read from the page, checked; `missing` names the fields the page did not show.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ProductRead {
    pub platform: &'static str,
    pub product_url: String,
    pub name: String,
    pub price: String,
    pub description: String,
    pub shop_name: String,
    pub commission: String,
    /// The star rating the page shows ("4.9"), else "".
    pub rating: String,
    /// How many were sold ("Đã bán 10k+"), else "".
    pub sold: String,
    /// Shopee Affiliate's "Hoa hồng ước tính" (commission per order, "₫41.905"), else "".
    pub est_commission: String,
    pub affiliate_links: Vec<String>,
    pub images: Vec<String>,
    /// Videos on Shopee's video servers: the shop's product video and buyers' review videos (#1160).
    pub videos: Vec<PageVideo>,
    /// Buyers' reviews the page shows, in its order (#1160).
    pub reviews: Vec<BuyerReview>,
    /// Buyers' photos in those reviews, on the image CDN allowlist and not among `images` (#1160).
    pub buyer_photos: Vec<String>,
    pub missing: Vec<&'static str>,
}

/// Characters that change the direction text is shown in (they can make a link or name read as something else).
pub(crate) fn direction_mark(ch: char) -> bool {
    matches!(ch, '\u{200E}' | '\u{200F}' | '\u{061C}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}' | '\u{FEFF}')
}

/// Text without control or direction characters (line breaks and tabs kept when `lines`, else one line), at most
/// `limit` characters.
pub(crate) fn text(value: &str, limit: usize, lines: bool) -> String {
    let value = value.replace("\r\n", "\n");
    let kept: String = value.chars().filter(|ch| !direction_mark(*ch) && (!ch.is_control() || (lines && (*ch == '\n' || *ch == '\t')))).collect();
    let kept = if lines { kept } else { kept.split_whitespace().collect::<Vec<_>>().join(" ") };
    kept.trim().chars().take(limit).collect::<String>().trim().to_owned()
}

/// Whether `url` (an allowed https link) is a product page: Shopee `…-i.<shop>.<item>`, `/product/…` or Shopee Affiliate's
/// `/offer/product_offer/<item>` ("Chi tiết Hoa hồng Sản phẩm"), TikTok `/product/…` or `/pdp/…`. A home, search or
/// dashboard page is not kept as the product's link.
fn product_page(url: &str) -> bool {
    let rest = &url[8..];
    let host = rest.split(['/', '?', '#']).next().unwrap_or_default().to_ascii_lowercase();
    let path = rest[host.len()..].split(['?', '#']).next().unwrap_or_default();
    if host_allowed(&host, &SHOPEE_HOSTS) {
        let offer = path.strip_prefix("/offer/product_offer/").is_some_and(|rest| rest.bytes().next().is_some_and(|byte| byte.is_ascii_digit()));
        return offer || path.starts_with("/product/") || path.match_indices("-i.").any(|(at, _)| {
            let mut parts = path[at + 3..].splitn(2, '.');
            let shop = parts.next().unwrap_or_default();
            let item = parts.next().unwrap_or_default();
            !shop.is_empty() && shop.bytes().all(|byte| byte.is_ascii_digit()) && item.bytes().next().is_some_and(|byte| byte.is_ascii_digit())
        });
    }
    host_allowed(&host, &TIKTOK_HOSTS) && (path.contains("/product/") || path.contains("/pdp/"))
}

/// The product page's own link: its canonical link, else the address, without `#…`; "" when it is not a product page.
fn product_link(raw: &RawRead) -> String {
    let hosts = [&SHOPEE_HOSTS[..], &TIKTOK_HOSTS[..]].concat();
    for candidate in [&raw.canonical, &raw.url] {
        let link = candidate.split('#').next().unwrap_or_default();
        if let Some(link) = allowed_url(link, &hosts).filter(|link| !link.is_empty() && product_page(link)) {
            return link;
        }
    }
    String::new()
}

/// A photo on the image CDN allowlist. Shopee's thumbnails (`…/file/<id>_tn`, `…/file/<id>@resize_w450_nl.webp`)
/// become the photo itself (`…/file/<id>`).
fn photo_link(value: &str) -> Option<String> {
    let link = allowed_url(value, &MEDIA_HOSTS).filter(|link| !link.is_empty())?;
    let rest = &link[8..];
    let host = rest.split(['/', '?', '#']).next().unwrap_or_default().to_ascii_lowercase();
    if host.ends_with(".susercontent.com") {
        if let Some(name) = rest[host.len()..].split(['?', '#']).next().and_then(|path| path.strip_prefix("/file/")) {
            let name = name.split('@').next().unwrap_or_default();
            let name = name.strip_suffix("_tn").unwrap_or(name);
            if !name.is_empty() && name.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_') {
                return Some(format!("https://{host}/file/{name}"));
            }
        }
    }
    Some(link)
}

/// A short affiliate link, without punctuation that ended the sentence it was in.
fn short_link(value: &str) -> Option<String> {
    let trimmed = value.trim().trim_end_matches(['.', ',', ';', ':', '!', '?', ')', ']', '}', '>', '"', '\'', '”', '’']);
    allowed_url(trimmed, &SHORT_LINK_HOSTS).filter(|link| !link.is_empty())
}

/// The reading of the page at `platform`, checked (see the module notes).
pub fn parse_read(platform: &'static str, json_text: &str) -> Result<ProductRead, String> {
    if json_text.len() > MAX_READ_BYTES {
        return Err(fail("Trang trả về quá nhiều dữ liệu; hãy mở đúng trang sản phẩm rồi thử lại"));
    }
    // eval_with_callback serialises the script's return value, a JSON string, as JSON again.
    let inner: String = serde_json::from_str(json_text).map_err(|_| fail("Trang chưa sẵn sàng; hãy đợi trang tải xong rồi thử lại"))?;
    let raw: RawRead = serde_json::from_str(&inner).map_err(|_| fail("Không đọc được thông tin sản phẩm trên trang"))?;
    if let Some(error) = raw.error.as_deref() {
        return Err(fail(format!("Không đọc được trang: {}", text(error, 160, false))));
    }
    let mut images: Vec<String> = Vec::new();
    for link in raw.images.iter().take(60).filter_map(|value| photo_link(value)) {
        if !images.contains(&link) && images.len() < MAX_PHOTOS {
            images.push(link);
        }
    }
    let mut links: Vec<String> = Vec::new();
    for link in raw.links.iter().take(20).filter_map(|value| short_link(value)) {
        if !links.contains(&link) && links.len() < MAX_LINKS {
            links.push(link);
        }
    }
    let mut videos: Vec<PageVideo> = Vec::new();
    for video in raw.videos.iter().take(30) {
        let Some(url) = allowed_url(&video.url, &SHOPEE_VIDEO_HOSTS).filter(|link| !link.is_empty()) else { continue };
        if !videos.iter().any(|known| known.url == url) && videos.len() < MAX_PAGE_VIDEOS {
            videos.push(PageVideo { url, buyer: video.buyer });
        }
    }
    let mut buyer_photos: Vec<String> = Vec::new();
    for link in raw.buyer_images.iter().take(30).filter_map(|value| photo_link(value)) {
        if !images.contains(&link) && !buyer_photos.contains(&link) && buyer_photos.len() < MAX_BUYER_PHOTOS {
            buyer_photos.push(link);
        }
    }
    let mut reviews: Vec<BuyerReview> = Vec::new();
    for review in raw.reviews.iter().take(30) {
        let said = text(&review.text, REVIEW_LIMIT, false);
        if said.is_empty() || reviews.iter().any(|known| known.text == said) || reviews.len() >= MAX_REVIEWS {
            continue;
        }
        let stars = if (1..=5).contains(&review.stars) { review.stars as u8 } else { 0 };
        reviews.push(BuyerReview { stars, variant: text(&review.variant, VARIANT_LIMIT, false), text: said, media: review.media > 0 });
    }
    let read = ProductRead {
        platform,
        product_url: product_link(&raw),
        name: text(&raw.name, NAME_LIMIT, false),
        price: text(&raw.price, PRICE_LIMIT, false),
        description: text(&raw.description, DESCRIPTION_LIMIT, true),
        shop_name: text(&raw.shop, SHOP_LIMIT, false),
        commission: text(&raw.commission, COMMISSION_LIMIT, false),
        rating: affiliate_candidates::rating_in(&text(&raw.rating, 20, false)).unwrap_or_default(),
        sold: affiliate_candidates::sold_in(&text(&raw.sold, 60, false)).filter(|sold| sold.bytes().any(|byte| byte.is_ascii_digit())).unwrap_or_default(),
        est_commission: affiliate_candidates::money_in(&text(&raw.est_commission, 60, false)).map(|(amount, _)| amount).unwrap_or_default(),
        affiliate_links: links,
        images,
        videos,
        reviews,
        buyer_photos,
        missing: Vec::new(),
    };
    let missing = [
        ("Tên sản phẩm", read.name.is_empty()), ("Giá", read.price.is_empty()), ("Mô tả", read.description.is_empty()),
        ("Tên shop", read.shop_name.is_empty()), ("Hoa hồng", read.commission.is_empty()), ("Ảnh sản phẩm", read.images.is_empty()),
        ("Link sản phẩm", read.product_url.is_empty()), ("Link affiliate", read.affiliate_links.is_empty()),
    ];
    Ok(ProductRead { missing: missing.into_iter().filter(|(_, empty)| *empty).map(|(label, _)| label).collect(), ..read })
}

/// The first https link on the Shopee / TikTok Shop allowlist in the clipboard's text (a shared message often holds
/// the link among other words), without punctuation that ended its sentence.
pub fn clipboard_link(value: &str) -> Option<String> {
    let hosts = [&SHOPEE_HOSTS[..], &TIKTOK_HOSTS[..]].concat();
    let value: String = value.chars().take(MAX_CLIPBOARD_CHARS).collect();
    value.split(|ch: char| ch.is_whitespace() || ch == '"' || ch == '<' || ch == '>' || ch == '(' || ch == '[')
        .filter_map(|word| word.find("https://").map(|at| &word[at..]))
        .map(|word| word.trim_end_matches(['.', ',', ';', ':', '!', '?', ')', ']', '}', '>', '"', '\'', '”', '’']))
        .find_map(|word| allowed_url(word, &hosts).filter(|link| !link.is_empty()))
}

fn page(app: &tauri::AppHandle) -> Result<EmbeddedView, String> {
    EmbeddedView::find(app, EMBED).ok_or_else(|| fail("Hãy mở trang Shopee hoặc TikTok Shop trước"))
}

/// Open the dialog's page at a tab's start page (`site`: shopee, shopee_affiliate, tiktok_shop, tiktok_creator, 1688,
/// taobao), or at `url` when given (a [`hub_page`]), over the box at `x, y, width, height` (CSS pixels of the main
/// window).
#[tauri::command]
pub async fn affiliate_view_open(app: tauri::AppHandle, site: String, x: f64, y: f64, width: f64, height: f64, url: Option<String>) -> Result<String, String> {
    let url = match url.as_deref().map(str::trim).filter(|link| !link.is_empty()) {
        Some(link) => tauri::Url::parse(&hub_page(link).ok_or_else(|| fail(NOT_A_HUB_PAGE))?).map_err(|error| fail(error.to_string()))?,
        None => site_url(&site)?,
    };
    let bounds = ViewBounds::new(x, y, width, height)?;
    open_embedded(&app, EMBED, url.clone(), true, bounds)?;
    Ok(url.to_string())
}

/// Keep the page over the box when the window changes.
#[tauri::command]
pub async fn affiliate_view_bounds(app: tauri::AppHandle, x: f64, y: f64, width: f64, height: f64) -> Result<(), String> {
    let bounds = ViewBounds::new(x, y, width, height)?;
    match EmbeddedView::find(&app, EMBED) {
        Some(view) => view.place(&app, bounds),
        None => Ok(()),
    }
}

/// Show the page again (back from the review of what was read).
#[tauri::command]
pub async fn affiliate_view_show(app: tauri::AppHandle, x: f64, y: f64, width: f64, height: f64) -> Result<(), String> {
    let bounds = ViewBounds::new(x, y, width, height)?;
    let view = page(&app)?;
    view.place(&app, bounds)?;
    view.show(true).map_err(|error| fail(error.to_string()))
}

/// Hide the page while the review of what was read covers its box.
#[tauri::command]
pub async fn affiliate_view_hide(app: tauri::AppHandle) -> Result<(), String> {
    match EmbeddedView::find(&app, EMBED) {
        Some(view) => view.hide().map_err(|error| fail(error.to_string())),
        None => Ok(()),
    }
}

/// The dialog closed: the page closes with it (the login stays in the shared profile).
#[tauri::command]
pub async fn affiliate_view_close(app: tauri::AppHandle) -> Result<(), String> {
    match EmbeddedView::find(&app, EMBED) {
        Some(view) => view.close().map_err(|error| fail(error.to_string())),
        None => Ok(()),
    }
}

/// "Quay lại": the page's previous address, when the user presses it.
#[tauri::command]
pub async fn affiliate_view_back(app: tauri::AppHandle) -> Result<(), String> {
    page(&app)?.webview().eval(crate::discovery::BACK_SCRIPT).map_err(|error| fail(error.to_string()))
}

#[tauri::command]
pub async fn affiliate_view_reload(app: tauri::AppHandle) -> Result<(), String> {
    page(&app)?.webview().reload().map_err(|error| fail(error.to_string()))
}

/// "Lưu sản phẩm vào dự án": read what the open product page shows (see [`READ_SCRIPT`]); only on an https page of the
/// Shopee or TikTok allowlist.
#[tauri::command]
pub async fn affiliate_read(app: tauri::AppHandle) -> Result<ProductRead, String> {
    let view = page(&app)?;
    let url = view.webview().url().map_err(|error| fail(error.to_string()))?;
    let platform = readable(&url).ok_or_else(|| fail(format!(
        "Chỉ đọc được trang https của Shopee hoặc TikTok Shop; trang đang mở là {}.", url.host_str().map_or("(không rõ)", |host| host))))?;
    let (sender, receiver) = std::sync::mpsc::channel::<String>();
    view.webview().eval_with_callback(READ_SCRIPT, move |result| { let _ = sender.send(result); })
        .map_err(|error| fail(error.to_string()))?;
    let result = tauri::async_runtime::spawn_blocking(move || receiver.recv_timeout(std::time::Duration::from_secs(10)))
        .await.map_err(|error| fail(error.to_string()))?
        .map_err(|_| fail("Trang không phản hồi; hãy đợi trang tải xong rồi thử lại"))?;
    parse_read(platform, &result)
}

/// "Lấy từ khóa & video từ trang": read the Chinese titles and intro videos of the open 1688 / Taobao page (see
/// [`SOURCE_SCRIPT`]); only on an https page of 1688, Taobao or Tmall.
#[tauri::command]
pub async fn affiliate_source_read(app: tauri::AppHandle) -> Result<SourceRead, String> {
    let view = page(&app)?;
    let url = view.webview().url().map_err(|error| fail(error.to_string()))?;
    let platform = source_page(&url).ok_or_else(|| fail(format!(
        "Chỉ đọc được trang https của 1688, Taobao hoặc Tmall; trang đang mở là {}.", url.host_str().map_or("(không rõ)", |host| host))))?;
    let (sender, receiver) = std::sync::mpsc::channel::<String>();
    view.webview().eval_with_callback(SOURCE_SCRIPT, move |result| { let _ = sender.send(result); })
        .map_err(|error| fail(error.to_string()))?;
    let result = tauri::async_runtime::spawn_blocking(move || receiver.recv_timeout(std::time::Duration::from_secs(10)))
        .await.map_err(|error| fail(error.to_string()))?
        .map_err(|_| fail("Trang không phản hồi; hãy đợi trang tải xong rồi thử lại"))?;
    parse_source(platform, &result)
}

/// Runs a fixed read-only script on the page and waits for its answer.
async fn run_script(view: &EmbeddedView, script: &str, seconds: u64) -> Result<String, String> {
    let (sender, receiver) = std::sync::mpsc::channel::<String>();
    view.webview().eval_with_callback(script, move |result| { let _ = sender.send(result); })
        .map_err(|error| fail(error.to_string()))?;
    tauri::async_runtime::spawn_blocking(move || receiver.recv_timeout(std::time::Duration::from_secs(seconds)))
        .await.map_err(|error| fail(error.to_string()))?
        .map_err(|_| fail("Trang không phản hồi; hãy đợi trang tải xong rồi thử lại"))
}

/// What "Quét danh sách trên trang" did.
#[derive(Serialize, Debug, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ListScan {
    /// The page scanned (#1303), and its platform (`shopee` or `tiktok_shop`).
    pub url: String,
    pub platform: &'static str,
    /// The keys of the products this scan added, in the page's order (#1303).
    pub new_keys: Vec<String>,
    /// Product cards the page shows.
    pub page_total: usize,
    /// Products added to the store.
    pub added: usize,
    /// Products of the store read again (their price and commission refreshed).
    pub updated: usize,
    /// Products in the store now.
    pub total: usize,
    /// Cards whose link is not a product page of the allowlists (not kept).
    pub dropped: usize,
    /// Cards not read: only when a page holds more than one scan reads (see [`MAX_LIST_RUNS`]).
    pub remaining: usize,
}

/// "Quét danh sách trên trang": read every product card the open page shows (see [`LIST_SCRIPT`]), in runs of
/// [`LIST_BATCH`], and add them to Kho ứng viên; only on an https page of the Shopee or TikTok allowlist, checked
/// again before every run. `agent` (#1303): an agent asked for it through the inbox (MCP `scan_affiliate_page`); the
/// scan is the same, only [`LAST_SCAN`] says who asked.
#[tauri::command]
pub async fn affiliate_list_scan(app: tauri::AppHandle, agent: Option<bool>) -> Result<ListScan, String> {
    let view = page(&app)?;
    let now = affiliate_candidates::now_ms();
    let (mut cards, mut dropped, mut start, mut batch, mut page_total, mut finished) = (Vec::new(), 0, 0, LIST_BATCH, 0, false);
    let (mut scanned, mut platform) = (String::new(), "");
    for _ in 0..MAX_LIST_RUNS {
        let url = view.webview().url().map_err(|error| fail(error.to_string()))?;
        let Some(found) = readable(&url) else {
            return Err(fail(format!(
                "Chỉ quét được trang https của Shopee hoặc TikTok Shop; trang đang mở là {}.", url.host_str().map_or("(không rõ)", |host| host))));
        };
        (scanned, platform) = (url.to_string(), found);
        let script = LIST_SCRIPT.replace("__START__", &start.to_string()).replace("__BATCH__", &batch.to_string());
        let answer = run_script(&view, &script, 20).await?;
        if answer.len() > MAX_LIST_BYTES {
            if batch > MIN_LIST_BATCH {
                batch = (batch / 2).max(MIN_LIST_BATCH);
                continue;
            }
            return Err(fail("Mỗi thẻ sản phẩm trên trang này chứa quá nhiều chữ; hãy mở trang tìm kiếm hoặc danh sách sản phẩm rồi thử lại"));
        }
        let read = affiliate_candidates::parse_batch(&answer, url.as_str(), now)?;
        page_total = read.total;
        dropped += read.dropped;
        cards.extend(read.cards);
        start += read.read;
        if read.read == 0 || start >= read.total {
            finished = true;
            break;
        }
    }
    if page_total == 0 {
        return Err(fail("Không thấy thẻ sản phẩm nào có link trên trang này. Hãy mở trang tìm kiếm hoặc danh sách sản phẩm (cuộn để trang tải thêm thẻ) rồi bấm quét lại."));
    }
    let remaining = if finished { 0 } else { page_total.saturating_sub(start) };
    let merged = tauri::async_runtime::spawn_blocking(move || affiliate_candidates::merge_scan(cards, now))
        .await.map_err(|error| fail(error.to_string()))??;
    let scan = ListScan { url: scanned, platform, new_keys: merged.new_keys, page_total, added: merged.added, updated: merged.updated,
        total: merged.total, dropped, remaining };
    if let Ok(dir) = crate::control_root().and_then(|root| affiliate_candidates::store_dir(&root)) {
        write_last_scan(&dir, &scan, now, agent == Some(true));
    }
    Ok(scan)
}

/// The last scan's record (#1303), beside Kho ứng viên: when, who asked (`user` or `agent`), the page and the counts;
/// MCP `get_affiliate_source_state` reads it. Written beside and renamed over the old one; a failure only leaves the old.
pub const LAST_SCAN: &str = "last-scan.json";

pub(crate) fn write_last_scan(dir: &std::path::Path, scan: &ListScan, at_ms: u64, agent: bool) -> bool {
    let value = serde_json::json!({"schema_version": 1, "at_ms": at_ms, "by": if agent { "agent" } else { "user" },
        "url": scan.url, "platform": scan.platform, "page_total": scan.page_total, "added": scan.added, "updated": scan.updated,
        "dropped": scan.dropped, "remaining": scan.remaining, "total": scan.total});
    let partial = dir.join(format!("{LAST_SCAN}.partial"));
    let _ = std::fs::remove_file(&partial);
    std::fs::write(&partial, value.to_string()).and_then(|()| std::fs::rename(&partial, dir.join(LAST_SCAN))).is_ok()
}

/// What an agent may open in Nguồn sản phẩm (#1303, ADR-0065 amendment): a [`hub_page`] that is also [`readable`], so
/// an https page of the Shopee, Shopee Affiliate, TikTok Shop or TikTok Creator Center allowlist only (never 1688 /
/// Taobao, never a short affiliate link).
pub fn agent_page(value: &str) -> Option<String> {
    let link = hub_page(value)?;
    let url = tauri::Url::parse(&link).ok()?;
    readable(&url).map(|_| link)
}

/// What the page of Nguồn sản phẩm is now (#1303, MCP `get_affiliate_source_state`): whether it is open and shown, its
/// address and platform, and whether a scan may read it. Reads only the webview's address.
#[derive(Serialize, Debug, PartialEq, Eq)]
pub struct ViewState {
    pub open: bool,
    pub url: String,
    pub platform: &'static str,
    pub readable: bool,
}

#[tauri::command]
pub async fn affiliate_view_state(app: tauri::AppHandle) -> Result<ViewState, String> {
    let Some(view) = EmbeddedView::find(&app, EMBED) else {
        return Ok(ViewState { open: false, url: String::new(), platform: "", readable: false });
    };
    let url = view.webview().url().map_err(|error| fail(error.to_string()))?;
    Ok(view_state(&url))
}

pub(crate) fn view_state(url: &tauri::Url) -> ViewState {
    let platform = readable(url).or_else(|| source_page(url)).unwrap_or("");
    let shown = matches!(url.scheme(), "https" | "http");
    ViewState { open: true, url: if shown { url.to_string() } else { String::new() }, platform, readable: readable(url).is_some() }
}

/// Why a pasted link is not opened.
const NOT_A_HUB_PAGE: &str = "Link không mở được ở đây: chỉ trang https của Shopee, Shopee Affiliate, TikTok Shop, 1688 hoặc Taobao. \
    Link rút gọn affiliate (s.shopee.vn, vt.tiktok.com…) không mở ở đây: mở link affiliate của chính bạn sẽ bị tính là một lượt bấm.";

/// A page the dialog opens from a link the user gave (#1160): Kho ứng viên's product link, the address box or Bán
/// hàng's "Mở trang". A product page of the allowlists is kept as Kho ứng viên keeps it (without tracking words); any
/// other https page of the Shopee, TikTok, 1688 or Taobao / Tmall allowlist as it is. Never a short affiliate link:
/// opening the user's own link would count as a click on it.
pub fn hub_page(value: &str) -> Option<String> {
    let hosts = [&SHOPEE_HOSTS[..], &TIKTOK_HOSTS[..], &SOURCE_HOSTS[..]].concat();
    let link = allowed_url(value, &hosts).filter(|link| !link.is_empty())?;
    let host = link[8..].split(['/', '?', '#']).next().unwrap_or_default().to_ascii_lowercase();
    if SHORT_LINK_HOSTS.contains(&host.as_str()) {
        return None;
    }
    Some(affiliate_candidates::candidate_link(&link).unwrap_or(link))
}

/// "Mở trang sản phẩm" in Kho ứng viên, and the address box (#1160): the page goes to a [`hub_page`]; the link opened.
#[tauri::command]
pub async fn affiliate_view_go(app: tauri::AppHandle, url: String) -> Result<String, String> {
    let link = hub_page(&url).ok_or_else(|| fail(NOT_A_HUB_PAGE))?;
    let target = tauri::Url::parse(&link).map_err(|error| fail(error.to_string()))?;
    page(&app)?.webview().navigate(target).map_err(|error| fail(error.to_string()))?;
    Ok(link)
}

/// "Dán link Affiliate từ Clipboard": the first Shopee / TikTok Shop https link in the clipboard's text.
#[tauri::command]
pub fn affiliate_clipboard_link() -> Result<String, String> {
    let text = clipboard_text()?;
    clipboard_link(&text).ok_or_else(|| fail(
        "Clipboard chưa có link affiliate hợp lệ (https của Shopee hoặc TikTok Shop). Hãy bấm “Lấy link” hoặc “Sao chép link” trên trang rồi thử lại, hoặc dán tay vào ô Link affiliate."))
}

#[cfg(windows)]
fn clipboard_text() -> Result<String, String> {
    use windows_sys::Win32::System::DataExchange::{CloseClipboard, GetClipboardData, IsClipboardFormatAvailable, OpenClipboard};
    use windows_sys::Win32::System::Memory::{GlobalLock, GlobalSize, GlobalUnlock};
    const CF_UNICODETEXT: u32 = 13;
    // Another app may hold the clipboard for a moment.
    let mut opened = false;
    for _ in 0..10 {
        if unsafe { OpenClipboard(std::ptr::null_mut()) } != 0 {
            opened = true;
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(30));
    }
    if !opened {
        return Err(fail("Không mở được clipboard; hãy thử lại"));
    }
    let text = if unsafe { IsClipboardFormatAvailable(CF_UNICODETEXT) } == 0 {
        String::new()
    } else {
        let handle = unsafe { GetClipboardData(CF_UNICODETEXT) };
        let data = if handle.is_null() { std::ptr::null_mut() } else { unsafe { GlobalLock(handle) } };
        if data.is_null() {
            String::new()
        } else {
            // At most MAX_CLIPBOARD_CHARS UTF-16 units, up to the terminating zero.
            let units = (unsafe { GlobalSize(handle) } / 2).min(MAX_CLIPBOARD_CHARS);
            let slice = unsafe { std::slice::from_raw_parts(data as *const u16, units) };
            let end = slice.iter().position(|unit| *unit == 0).unwrap_or(units);
            let text = String::from_utf16_lossy(&slice[..end]);
            unsafe { GlobalUnlock(handle) };
            text
        }
    };
    unsafe { CloseClipboard() };
    Ok(text)
}

#[cfg(not(windows))]
fn clipboard_text() -> Result<String, String> {
    Err(fail("Chưa đọc được clipboard trên hệ điều hành này; hãy dán tay vào ô Link affiliate."))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(value: serde_json::Value) -> Result<ProductRead, String> {
        parse_read("shopee", &serde_json::to_string(&value.to_string()).unwrap())
    }

    #[test]
    fn sites_and_readable_pages() {
        assert_eq!(site_url("shopee_affiliate").unwrap().as_str(), "https://affiliate.shopee.vn/");
        assert!(site_url("lazada").is_err());
        let url = |text: &str| tauri::Url::parse(text).unwrap();
        assert_eq!(readable(&url("https://shopee.vn/Noi-i.1.2")), Some("shopee"));
        assert_eq!(readable(&url("https://affiliate.shopee.vn/offer")), Some("shopee"));
        assert_eq!(readable(&url("https://shop.tiktok.com/view/product/1")), Some("tiktok_shop"));
        for refused in ["http://shopee.vn/", "https://shopee.vn.evil.com/", "https://evil.com/?u=shopee.vn", "https://shopee.vn:444/",
                        "https://user@shopee.vn/", "https://accounts.google.com/", "https://lazada.vn/"] {
            assert_eq!(readable(&url(refused)), None, "{refused}");
        }
    }

    #[test]
    fn a_page_reading_is_checked_and_missing_fields_are_named() {
        let found = read(serde_json::json!({
            "url": "https://shopee.vn/Noi-chien-5L-i.123.456?sp_atk=x#reviews",
            "canonical": "https://shopee.vn/Noi-chien-5L-i.123.456",
            "name": "  Nồi chiên\u{0000} không dầu\u{202E} 5L  ", "price": "₫1.290.000",
            "description": "Dung tích 5L\r\n\r\nChống dính\u{0007}", "shop": "", "commission": "12%",
            "images": ["https://down-vn.img.susercontent.com/file/vn-11134207-abc_tn", "https://down-vn.img.susercontent.com/file/vn-11134207-abc",
                       "https://down-vn.img.susercontent.com/file/vn-11134207-def@resize_w450_nl.webp", "https://evil.com/a.jpg",
                       "http://cf.shopee.vn/file/x", "https://p16-oec-va.ibyteimg.com/tos/img~tplv.jpeg"],
            "links": ["https://s.shopee.vn/AbCdEf123.", "https://shopee.vn/Noi-i.1.2", "https://s.shopee.vn\\@evil.com/x", "https://vt.tiktok.com/ZS123/"],
        })).unwrap();
        assert_eq!(found, ProductRead {
            platform: "shopee",
            product_url: "https://shopee.vn/Noi-chien-5L-i.123.456".into(),
            name: "Nồi chiên không dầu 5L".into(),
            price: "₫1.290.000".into(),
            description: "Dung tích 5L\n\nChống dính".into(),
            shop_name: String::new(),
            commission: "12%".into(),
            rating: String::new(),
            sold: String::new(),
            est_commission: String::new(),
            affiliate_links: vec!["https://s.shopee.vn/AbCdEf123".into(), "https://vt.tiktok.com/ZS123/".into()],
            images: vec!["https://down-vn.img.susercontent.com/file/vn-11134207-abc".into(),
                         "https://down-vn.img.susercontent.com/file/vn-11134207-def".into(),
                         "https://p16-oec-va.ibyteimg.com/tos/img~tplv.jpeg".into()],
            videos: Vec::new(),
            reviews: Vec::new(),
            buyer_photos: Vec::new(),
            missing: vec!["Tên shop"],
        });
        let empty = read(serde_json::json!({"url": "https://shopee.vn/search?keyword=noi"})).unwrap();
        assert_eq!(empty.missing, ["Tên sản phẩm", "Giá", "Mô tả", "Tên shop", "Hoa hồng", "Ảnh sản phẩm", "Link sản phẩm", "Link affiliate"]);
        assert!(read(serde_json::json!({"error": "TypeError"})).unwrap_err().contains("TypeError"));
        assert!(parse_read("shopee", "null").is_err());
        assert!(parse_read("shopee", &serde_json::to_string("{\"name\": 5}").unwrap()).is_err(), "a field of another type is refused");
    }

    #[test]
    fn the_commission_detail_page_gives_its_rate_estimate_rating_and_sold_count() {
        // Shopee Affiliate's "Chi tiết Hoa hồng Sản phẩm": the page is the product's link; what the script found is checked.
        let found = read(serde_json::json!({
            "url": "https://affiliate.shopee.vn/offer/product_offer/22334455667?from=list",
            "name": "Máy hút bụi cầm tay", "price": "₫289.000", "commission": "14,5%",
            "rating": " 4,9 ", "sold": "10k+ Đã bán", "estCommission": "₫41.905",
        })).unwrap();
        assert_eq!(found.product_url, "https://affiliate.shopee.vn/offer/product_offer/22334455667?from=list");
        assert_eq!((found.commission.as_str(), found.rating.as_str(), found.sold.as_str(), found.est_commission.as_str()),
                   ("14,5%", "4.9", "10k+ Đã bán", "₫41.905"));
        // Untrusted text that is not what its field says is dropped.
        let odd = read(serde_json::json!({"rating": "9.9", "sold": "Đã bán", "estCommission": "Xem chi tiết\u{202E}"})).unwrap();
        assert_eq!((odd.rating.as_str(), odd.sold.as_str(), odd.est_commission.as_str()), ("", "", ""));
        assert_eq!(odd.missing.len(), 8, "rating, sold count and estimate are extras, never named as missing");
    }

    #[test]
    fn shopee_videos_and_buyers_reviews_are_checked() {
        let found = read(serde_json::json!({
            "url": "https://shopee.vn/May-hut-bui-i.111.22372027456",
            "images": ["https://down-vn.img.susercontent.com/file/vn-11134207-abc"],
            "videos": [
                {"url": "https://down-tx-vn.vod.susercontent.com/api/v4/11110105/mms/vn-shop.16000081.mp4", "buyer": false},
                {"url": "https://cvf.shopee.vn/file/api/v4/11110105/mms/vn-buyer.16000081.mp4", "buyer": true},
                {"url": "https://cvf.shopee.vn/file/api/v4/11110105/mms/vn-buyer.16000081.mp4", "buyer": false},
                {"url": "blob:https://shopee.vn/1234", "buyer": false},
                {"url": "https://evil.com/v.mp4", "buyer": true},
                {"url": "https://down-vn.img.susercontent.com/file/x", "buyer": true},
                {"url": "http://cvf.shopee.vn/file/x.mp4", "buyer": true},
            ],
            "reviews": [
                {"stars": 5, "variant": " Trắng,\u{202E}M ", "text": "Chất lượng sản phẩm: tốt / Hút khỏe,\n pin trâu", "media": 2},
                {"stars": 5, "variant": "", "text": "Chất lượng sản phẩm: tốt / Hút khỏe, pin trâu", "media": 0},
                {"stars": 9, "variant": "", "text": "Giao nhanh", "media": 0},
                {"stars": 3, "variant": "Đen", "text": "   ", "media": 3},
                {"stars": 4, "variant": "x".repeat(200), "text": "y".repeat(2000), "media": 0},
            ],
            "buyerImages": ["https://down-vn.img.susercontent.com/file/vn-11134103-buyer1_tn", "https://down-vn.img.susercontent.com/file/vn-11134207-abc",
                            "https://evil.com/p.jpg", "https://down-vn.img.susercontent.com/file/vn-11134103-buyer1"],
        })).unwrap();
        assert_eq!(found.videos, [
            PageVideo { url: "https://down-tx-vn.vod.susercontent.com/api/v4/11110105/mms/vn-shop.16000081.mp4".into(), buyer: false },
            PageVideo { url: "https://cvf.shopee.vn/file/api/v4/11110105/mms/vn-buyer.16000081.mp4".into(), buyer: true },
        ]);
        assert_eq!(found.reviews.len(), 3, "the same text once, an empty one dropped");
        assert_eq!(found.reviews[0], BuyerReview { stars: 5, variant: "Trắng,M".into(), text: "Chất lượng sản phẩm: tốt / Hút khỏe, pin trâu".into(), media: true });
        assert_eq!((found.reviews[1].stars, found.reviews[1].media), (0, false), "stars that are not 1–5 are unknown");
        assert_eq!((found.reviews[2].variant.chars().count(), found.reviews[2].text.chars().count()), (VARIANT_LIMIT, REVIEW_LIMIT));
        assert_eq!(found.buyer_photos, ["https://down-vn.img.susercontent.com/file/vn-11134103-buyer1"], "a shop photo or a thumbnail twice is kept once");
        assert_eq!(found.missing.len(), 6, "videos and reviews are extras, never named as missing");
        // A TikTok page keeps no Shopee video servers' links of its own: nothing else is a video.
        let tiktok = parse_read("tiktok_shop", &serde_json::to_string(&serde_json::json!({
            "videos": [{"url": "https://v16-webapp.tiktok.com/v.mp4", "buyer": false}]}).to_string()).unwrap()).unwrap();
        assert!(tiktok.videos.is_empty());
        let script = READ_SCRIPT.split("// #1160").nth(1).unwrap();
        assert!(script.contains("STOP.test(line)) break") && script.contains("lines.slice(at + 1)"), "the buyer's name above the date is never kept");
    }

    #[test]
    fn a_pasted_link_opens_a_page_of_the_allowlists_but_never_a_short_affiliate_link() {
        assert_eq!(hub_page("https://affiliate.shopee.vn/offer/product_offer/22372027456").as_deref(),
                   Some("https://affiliate.shopee.vn/offer/product_offer/22372027456"));
        assert_eq!(hub_page(" https://shopee.vn/May-hut-bui-i.111.22372027456?sp_atk=abc ").as_deref(),
                   Some("https://shopee.vn/May-hut-bui-i.111.22372027456"), "a product page without tracking words");
        assert_eq!(hub_page("https://shopee.vn/search?keyword=m%C3%A1y%20h%C3%BAt%20b%E1%BB%A5i").as_deref(),
                   Some("https://shopee.vn/search?keyword=m%C3%A1y%20h%C3%BAt%20b%E1%BB%A5i"));
        assert_eq!(hub_page("https://detail.1688.com/offer/123.html").as_deref(), Some("https://detail.1688.com/offer/123.html"));
        assert_eq!(hub_page("https://www.tiktok.com/shop").as_deref(), Some("https://www.tiktok.com/shop"));
        for refused in ["https://s.shopee.vn/20xYUH0zVy", "https://shope.ee/abc", "https://vt.tiktok.com/ZS123/", "https://vm.tiktok.com/x",
                        "http://shopee.vn/", "https://shopee.vn.evil.com/", "https://evil.com/?u=shopee.vn", "https://shopee.vn:444/",
                        "https://user@shopee.vn/", "https://accounts.google.com/", "javascript:alert(1)", "", "shopee.vn/abc"] {
            assert_eq!(hub_page(refused), None, "{refused}");
        }
    }

    #[test]
    fn the_read_script_reads_the_social_media_rate_and_the_estimate_without_acting() {
        for needle in ["mạng xã hội|social media", r"hoa\s*hồng\s*ước\s*tính", "estCommission", "đã bán|lượt bán|sold"] {
            assert!(READ_SCRIPT.contains(needle), "{needle}");
        }
        for forbidden in [".click(", "scrollBy", "scrollTo", "scrollIntoView", "fetch(", "XMLHttpRequest", "sendBeacon", ".submit(", "dispatchEvent",
                          "WebSocket", "localStorage", "document.cookie", "window.open", "location.assign", "location.href ="] {
            assert!(!READ_SCRIPT.contains(forbidden), "READ_SCRIPT never uses {forbidden}");
        }
    }

    #[test]
    fn source_pages_titles_and_videos_are_checked() {
        let url = |text: &str| tauri::Url::parse(text).unwrap();
        assert_eq!(source_page(&url("https://detail.1688.com/offer/1.html")), Some("1688"));
        assert_eq!(source_page(&url("https://s.taobao.com/search?q=x")), Some("taobao"));
        assert_eq!(source_page(&url("https://detail.tmall.com/item.htm?id=1")), Some("taobao"));
        for refused in ["http://www.1688.com/", "https://shopee.vn/", "https://1688.com.evil.com/", "https://www.1688.com:8443/"] {
            assert_eq!(source_page(&url(refused)), None, "{refused}");
        }
        assert_eq!(site_url("1688").unwrap().as_str(), "https://www.1688.com/");
        let raw = serde_json::json!({
            "url": "https://detail.1688.com/offer/123.html#video", "canonical": "",
            "titles": ["空气炸锅家用5L大容量\u{202E}", "空气炸锅家用5L大容量", "首页", "Air fryer", "锅", "  无油  炸锅  "],
            "videos": ["https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/1.mp4", "blob:https://detail.1688.com/x",
                       "https://down-vn.img.susercontent.com/file/x", "http://cloud.video.taobao.com/2.mp4", "https://img.alicdn.com/v.mp4"],
        });
        let read = parse_source("1688", &serde_json::to_string(&raw.to_string()).unwrap()).unwrap();
        assert_eq!(read, SourceRead {
            platform: "1688",
            page_url: "https://detail.1688.com/offer/123.html".into(),
            keywords: vec!["空气炸锅家用5L大容量".into(), "无油 炸锅".into()],
            videos: vec!["https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/1.mp4".into(), "https://img.alicdn.com/v.mp4".into()],
        });
        assert!(parse_source("taobao", &serde_json::to_string("{\"error\": \"x\"}").unwrap()).is_err());
    }

    #[test]
    fn the_list_script_reads_only_and_runs_in_batches() {
        assert_eq!(LIST_SCRIPT.matches("__START__").count(), 1);
        assert_eq!(LIST_SCRIPT.matches("__BATCH__").count(), 1);
        let script = LIST_SCRIPT.replace("__START__", "150").replace("__BATCH__", "150");
        assert!(script.contains("const START = 150, BATCH = 150;") && script.contains("cards.slice(START, START + BATCH)"));
        // Keys as affiliate_candidates::candidate_key (one shop's listing; a TikTok page without an id by its link), and badges.
        assert!(script.contains("offer[2] || offer[1]") && script.contains("\"tiktok_shop:url:\" + host + path") && script.contains("badges.length < 12"));
        assert!(!script.contains("title.toLowerCase()"), "cards are never grouped by their title");
        for forbidden in [".click(", "scrollBy", "scrollTo", "scrollIntoView", "fetch(", "XMLHttpRequest", "sendBeacon", ".submit(", "dispatchEvent",
                          "setInputFiles", "WebSocket", "localStorage", "document.cookie", ".focus(", "window.open", "location.assign", "location.href ="] {
            assert!(!LIST_SCRIPT.contains(forbidden), "LIST_SCRIPT never uses {forbidden}");
        }
        assert!(MIN_LIST_BATCH <= LIST_BATCH && LIST_BATCH * MAX_LIST_RUNS >= 100_000);
    }

    #[test]
    fn product_pages_only() {
        assert!(product_page("https://shopee.vn/Noi-chien-i.123.456"));
        assert!(product_page("https://shopee.vn/product/123/456"));
        assert!(product_page("https://shop.tiktok.com/view/product/1729?region=VN"));
        assert!(!product_page("https://shopee.vn/"));
        assert!(!product_page("https://shopee.vn/search?keyword=x-i.1.2"));
        assert!(!product_page("https://affiliate.shopee.vn/offer/product_offer"));
        assert!(product_page("https://affiliate.shopee.vn/offer/product_offer/22334455667"), "Chi tiết Hoa hồng Sản phẩm");
        assert!(!product_page("https://affiliate.shopee.vn/offer/product_offer/abc"));
        assert!(!product_page("https://www.tiktok.com/shop"));
    }

    #[test]
    fn clipboard_keeps_the_first_allowed_link_only() {
        assert_eq!(clipboard_link("Mua ngay tại đây: https://s.shopee.vn/AbCdEf123. Cảm ơn!").as_deref(), Some("https://s.shopee.vn/AbCdEf123"));
        assert_eq!(clipboard_link("(https://vt.tiktok.com/ZSabc/)").as_deref(), Some("https://vt.tiktok.com/ZSabc/"));
        assert_eq!(clipboard_link("https://evil.com/x https://shope.ee/9xYz").as_deref(), Some("https://shope.ee/9xYz"));
        for refused in ["", "không có link", "http://s.shopee.vn/x", "https://s.shopee.vn.evil.com/x", "https://s.shopee.vn\\@evil.com/x",
                        "https://shopee.vn:8443/x", "javascript:alert(1)"] {
            assert_eq!(clipboard_link(refused), None, "{refused}");
        }
    }
    #[test]
    fn an_agent_opens_shopee_and_tiktok_pages_only() {
        // #1303: the four store sites of the allowlist, as the address box would open them
        for (link, kept) in [
            ("https://shopee.vn/search?keyword=m%C3%A1y%20h%C3%BAt%20b%E1%BB%A5i", "https://shopee.vn/search?keyword=m%C3%A1y%20h%C3%BAt%20b%E1%BB%A5i"),
            ("https://affiliate.shopee.vn/offer/product_offer/22372027456", "https://affiliate.shopee.vn/offer/product_offer/22372027456"),
            ("https://www.tiktok.com/shop", "https://www.tiktok.com/shop"),
            ("https://affiliate.tiktok.com/", "https://affiliate.tiktok.com/"),
        ] {
            assert_eq!(agent_page(link).as_deref(), Some(kept), "{link}");
        }
        // never 1688 / Taobao (the user's own photo search), a short affiliate link (a click on it), http, a port, a
        // user name, a look-alike host or anything that is not a link
        for refused in ["https://www.1688.com/", "https://s.taobao.com/search?q=x", "https://s.shopee.vn/AbCdEf123", "https://vt.tiktok.com/ZSabc/",
                        "https://shope.ee/9xYz", "http://shopee.vn/", "https://shopee.vn:8443/", "https://user@shopee.vn/",
                        "https://shopee.vn.evil.com/", "https://evil.com/?u=https://shopee.vn/", "https://shopee.vn\\@evil.com/", "javascript:alert(1)", ""] {
            assert_eq!(agent_page(refused), None, "{refused}");
        }
    }

    #[test]
    fn the_view_state_names_a_readable_page() {
        let state = view_state(&tauri::Url::parse("https://shopee.vn/search?keyword=noi").unwrap());
        assert_eq!(state, ViewState { open: true, url: "https://shopee.vn/search?keyword=noi".into(), platform: "shopee", readable: true });
        let source = view_state(&tauri::Url::parse("https://www.1688.com/").unwrap());
        assert_eq!((source.platform, source.readable), ("1688", false), "1688 is shown but never scanned");
        let blank = view_state(&tauri::Url::parse("about:blank").unwrap());
        assert_eq!((blank.url.as_str(), blank.platform, blank.readable), ("", "", false));
    }

    #[test]
    fn the_last_scan_says_who_asked_and_what_it_found() {
        let dir = std::env::temp_dir().join(format!("dubflow-last-scan-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let scan = ListScan { url: "https://shopee.vn/search?keyword=noi".into(), platform: "shopee", new_keys: vec!["shopee:1".into()],
            page_total: 60, added: 1, updated: 59, total: 300, dropped: 2, remaining: 0 };
        assert!(write_last_scan(&dir, &scan, 1_765_000_000_000, true));
        let value: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join(LAST_SCAN)).unwrap()).unwrap();
        assert_eq!(value, serde_json::json!({"schema_version": 1, "at_ms": 1_765_000_000_000u64, "by": "agent",
            "url": "https://shopee.vn/search?keyword=noi", "platform": "shopee", "page_total": 60, "added": 1, "updated": 59,
            "dropped": 2, "remaining": 0, "total": 300}));
        assert!(write_last_scan(&dir, &scan, 1, false));
        let value: serde_json::Value = serde_json::from_slice(&std::fs::read(dir.join(LAST_SCAN)).unwrap()).unwrap();
        assert_eq!(value["by"], "user");
        assert!(!dir.join(format!("{LAST_SCAN}.partial")).exists());
        let _ = std::fs::remove_dir_all(&dir);
    }
}

