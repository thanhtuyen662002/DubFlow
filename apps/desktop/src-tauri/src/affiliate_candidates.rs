//! Kho ứng viên (#1133): the products "Quét danh sách trên trang" found in Nguồn sản phẩm, kept between sessions so
//! the user and an MCP client can filter them, judge each one once, and not judge it again.
//!
//! - **Where.** `<data root>\control\affiliate-candidates\candidates.jsonl`, one product per line. `control` and the
//!   folder must be plain folders and the file a plain file (never a symlink or junction). The file is written whole to
//!   `candidates.jsonl.partial` (made new, never through an existing name) and moved over the old one, under the lock
//!   file `.candidates.lock`, which `engine/dubflow/product/candidates.py` (MCP) takes too. It holds only what the page
//!   showed (text, links on the allowlists) and the user's or the agent's judgement: never a cookie, key or token, and
//!   a page's address keeps only its `keyword` / `q` search words.
//! - **No ceiling.** The store keeps every product it is given. A scan adds the new ones and refreshes the known ones
//!   (same [`candidate_key`]: one shop's listing of one item, never the title, so ten shops selling one model stay ten
//!   products): the newest price and commission win, and a value the new reading lacks never erases a known one.
//! - **Every line is checked** on the way in and out ([`normalize`]; `candidates.py::normalize` does the same, held
//!   together by `tests/product/fixtures/candidates_*`): a line that is not a product page of the allowlists is skipped.
//! - **Reading a card** ([`read_card`]): the list script (`affiliate::LIST_SCRIPT`) returns each product card's link,
//!   text lines, first photo and shop name as untrusted text. The link must be a product page with an id on the Shopee /
//!   TikTok allowlists, the photo on the image CDN allowlist; every text loses control and direction characters, and
//!   the price, commission, sold count and rating are picked from the lines by their labels and currency marks.
//! - **Listing** ([`list`]) filters, sorts and pages the same way as MCP's `list_affiliate_candidates`.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use crate::affiliate::{direction_mark, text};
use crate::fail;
use crate::product_project::{allowed_url, host_allowed, MEDIA_HOSTS, SHOPEE_HOSTS, TIKTOK_HOSTS};

pub(crate) const FOLDER: &str = "affiliate-candidates";
pub(crate) const FILE: &str = "candidates.jsonl";
const LOCK_FILE: &str = ".candidates.lock";
/// A longer line is not one this module wrote: it is skipped.
const MAX_LINE: usize = 64 * 1024;
pub(crate) const STATUSES: [&str; 4] = ["new", "shortlisted", "rejected", "project_created"];
const WRITERS: [&str; 3] = ["", "app", "mcp"];
pub(crate) const SORTS: [&str; 5] = ["est_commission_desc", "commission_desc", "sold_desc", "price_desc", "scanned_desc"];
const PLATFORMS: [&str; 2] = ["shopee", "tiktok_shop"];
/// The shop's label on a card: Shopee Mall, Yêu thích+ (Preferred+), Yêu thích (Preferred), or none.
pub(crate) const BADGES: [&str; 4] = ["mall", "preferred_plus", "preferred", "normal"];
/// The most a sold count may be; a larger number is not one.
const MAX_COUNT: u64 = 1_000_000_000_000;
/// Digits of a shop or item id at most.
const ID_LIMIT: usize = 24;
const TITLE_LIMIT: usize = 300;
const PRICE_LIMIT: usize = 60;
const RATE_LIMIT: usize = 40;
const AMOUNT_LIMIT: usize = 60;
const SOLD_LIMIT: usize = 60;
const RATING_LIMIT: usize = 20;
const SHOP_LIMIT: usize = 120;
const NOTE_LIMIT: usize = 500;
const PATH_LIMIT: usize = 1024;
const KEYWORD_LIMIT: usize = 100;
/// The most a price may be (in đồng); a larger number is not a price.
const MAX_PRICE: u64 = 1_000_000_000_000;
pub(crate) const DEFAULT_LIMIT: usize = 50;
pub(crate) const MAX_LIMIT: usize = 200;
/// The lines of one card that are read (a card shows a dozen or so).
const MAX_CARD_LINES: usize = 40;
const LINE_LIMIT: usize = 200;

/// One product of the store, as a line of `candidates.jsonl` and as listed.
#[derive(Serialize, Clone, Debug, PartialEq, Default)]
pub(crate) struct Candidate {
    /// One shop's listing of one product ([`candidate_key`]): `shopee:<item id>` (an item belongs to one shop, and its
    /// id is unique on Shopee), `tiktok_shop:<product id>`, or the link itself where it has no id. Never the title.
    pub candidate_key: String,
    pub platform: String,
    /// The shop's id where a link showed it (Shopee `…-i.<shop>.<item>`), else "".
    pub shop_id: String,
    /// The item / product id of the link ("" for a link without one).
    pub item_id: String,
    pub title: String,
    pub price_text: String,
    pub price_vnd: Option<u64>,
    pub commission_rate_text: String,
    pub commission_rate_pct: Option<f64>,
    pub commission_amount_text: String,
    /// The commission per order in đồng: the card's amount, else round(price × rate / 100).
    pub est_commission_vnd: Option<u64>,
    /// The card showed "HOA HỒNG XTRA".
    pub is_xtra: bool,
    /// One of [`BADGES`].
    pub shop_badge: String,
    pub sold_text: String,
    /// The sold count the text says, as a number ("10k+" → 10 000).
    pub sold_count: Option<u64>,
    pub rating_text: String,
    pub shop_name: String,
    pub product_url: String,
    pub image_url: String,
    pub source_page_url: String,
    pub scanned_at: u64,
    pub first_seen_at: u64,
    pub status: String,
    pub note_vi: String,
    pub project_dir: String,
    pub status_updated_at: u64,
    pub status_by: String,
}

pub(crate) fn now_ms() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |time| time.as_millis() as u64)
}

fn product_hosts() -> Vec<&'static str> {
    [&SHOPEE_HOSTS[..], &TIKTOK_HOSTS[..]].concat()
}

/// The host (lower case), path and query of an allowed https link (without `#…`).
fn split_url(url: &str) -> (String, &str, &str) {
    let rest = url.get(8..).unwrap_or_default();
    let host = rest.split(['/', '?', '#']).next().unwrap_or_default();
    let after = rest[host.len()..].split('#').next().unwrap_or_default();
    let (path, query) = after.split_once('?').unwrap_or((after, ""));
    (host.to_ascii_lowercase(), path, query)
}

fn leading_digits(text: &str) -> &str {
    &text[..text.bytes().position(|byte| !byte.is_ascii_digit()).unwrap_or(text.len())]
}

/// Shopee's (shop id, item id) in a product page's path: `…-i.<shop>.<item>`, `/product/<shop>/<item>` or Shopee
/// Affiliate's `/offer/product_offer/<item>` (or `…/<shop>/<item>`); the shop is "" where the link does not show it.
fn shopee_ids(path: &str) -> Option<(&str, &str)> {
    let short = |id: &str| !id.is_empty() && id.len() <= ID_LIMIT;
    for (at, _) in path.match_indices("-i.") {
        let rest = &path[at + 3..];
        let shop = leading_digits(rest);
        if short(shop) && rest[shop.len()..].starts_with('.') {
            let item = leading_digits(&rest[shop.len() + 1..]);
            if short(item) {
                return Some((shop, item));
            }
        }
    }
    if let Some(rest) = path.strip_prefix("/product/") {
        let shop = leading_digits(rest);
        let item = rest[shop.len()..].strip_prefix('/').map(leading_digits).unwrap_or_default();
        return (short(shop) && short(item)).then_some((shop, item));
    }
    let rest = path.strip_prefix("/offer/product_offer/")?;
    let first = leading_digits(rest);
    if !short(first) {
        return None;
    }
    match rest[first.len()..].strip_prefix('/').map(leading_digits) {
        Some(item) if short(item) => Some((first, item)),
        _ => Some(("", first)),
    }
}

fn shopee_item(path: &str) -> Option<&str> {
    shopee_ids(path).map(|(_, item)| item)
}

/// The last run of at least six digits in a path (TikTok Shop's product id).
fn last_long_number(path: &str) -> Option<&str> {
    let bytes = path.as_bytes();
    let mut end = bytes.len();
    while end > 0 {
        if !bytes[end - 1].is_ascii_digit() {
            end -= 1;
            continue;
        }
        let mut start = end;
        while start > 0 && bytes[start - 1].is_ascii_digit() {
            start -= 1;
        }
        if end - start >= 6 {
            return Some(&path[start..end]);
        }
        end = start;
    }
    None
}

/// TikTok's product id: the last long number of a `/product/…` or `/pdp/…` path, else a `product_id=` of the query.
fn tiktok_id<'a>(path: &'a str, query: &'a str) -> Option<&'a str> {
    if path.contains("/product/") || path.contains("/pdp/") {
        if let Some(id) = last_long_number(path) {
            return Some(id);
        }
    }
    query.split('&').filter_map(|pair| pair.strip_prefix("product_id="))
        .find(|id| id.len() >= 6 && id.len() <= 32 && id.bytes().all(|byte| byte.is_ascii_digit()))
}

/// A product page of the store: its link on the Shopee / TikTok allowlists with the host in lower case and without
/// `?…` / `#…` (tracking words); a TikTok page whose id is only in its query keeps `?product_id=<id>`. A TikTok
/// `/product/…` or `/pdp/…` page without a readable id is kept by its link alone. None when the link is not a product
/// page.
pub(crate) fn candidate_link(value: &str) -> Option<String> {
    let link = allowed_url(value, &product_hosts()).filter(|link| !link.is_empty())?;
    let (host, path, query) = split_url(&link);
    if host_allowed(&host, &SHOPEE_HOSTS) {
        shopee_item(path)?;
        return Some(format!("https://{host}{path}"));
    }
    if !host_allowed(&host, &TIKTOK_HOSTS) {
        return None;
    }
    if let Some(id) = tiktok_id("", query).filter(|_| last_long_number(path).is_none() || !tiktok_page(path)) {
        return Some(format!("https://{host}{path}?product_id={id}"));
    }
    tiktok_page(path).then(|| format!("https://{host}{path}"))
}

/// A TikTok product page's path: `/product/<something>` or `/pdp/<something>`.
fn tiktok_page(path: &str) -> bool {
    ["/product/", "/pdp/"].iter().any(|mark| path.split_once(mark).is_some_and(|(_, rest)| !rest.trim_matches('/').is_empty()))
}

/// The key of one shop's listing of one product (`link` is a [`candidate_link`]): `shopee:<item id>` (each item belongs
/// to one shop and its id is unique on Shopee, so a Shopee page and the Shopee Affiliate offer of one item meet, and
/// ten shops selling one model stay ten products), `tiktok_shop:<product id>`, else `tiktok_shop:url:<host><path>`.
pub(crate) fn candidate_key(link: &str) -> String {
    let (host, path, query) = split_url(link);
    if host_allowed(&host, &SHOPEE_HOSTS) {
        if let Some(item) = shopee_item(path) {
            return format!("shopee:{item}");
        }
    } else if let Some(id) = tiktok_id(path, query) {
        return format!("tiktok_shop:{id}");
    }
    format!("{}:url:{host}{path}", platform_of(link).unwrap_or("url"))
}

/// The (shop id, item id) a [`candidate_link`] shows: Shopee's from its path, TikTok's product id (its shop is not in
/// the link); "" for what the link does not show.
pub(crate) fn link_ids(link: &str) -> (String, String) {
    let (host, path, query) = split_url(link);
    if host_allowed(&host, &SHOPEE_HOSTS) {
        return shopee_ids(path).map_or_else(Default::default, |(shop, item)| (shop.to_owned(), item.to_owned()));
    }
    (String::new(), tiktok_id(path, query).unwrap_or_default().to_owned())
}

/// A Shopee Affiliate / TikTok Creator Center page: the one with the commission, the "Lấy link" button and the
/// "Xem sản phẩm" link, kept as the product's link once known.
fn affiliate_page(link: &str) -> bool {
    let (host, _, _) = split_url(link);
    host.starts_with("affiliate.") || host.starts_with("affiliate-")
}

/// `shopee` or `tiktok_shop` for a link on those allowlists.
fn platform_of(url: &str) -> Option<&'static str> {
    let (host, _, _) = split_url(url);
    if host_allowed(&host, &SHOPEE_HOSTS) {
        Some("shopee")
    } else if host_allowed(&host, &TIKTOK_HOSTS) {
        Some("tiktok_shop")
    } else {
        None
    }
}

/// The page a product was found on: its link on the Shopee / TikTok allowlists keeping only the `keyword` / `q` search
/// words of the query (nothing else a page may carry there is stored); "" otherwise.
pub(crate) fn source_link(value: &str) -> String {
    let Some(link) = allowed_url(value, &product_hosts()).filter(|link| !link.is_empty()) else { return String::new() };
    let (host, path, query) = split_url(&link);
    let kept: Vec<&str> = query.split('&').filter(|pair| pair.starts_with("keyword=") || pair.starts_with("q=")).take(2).collect();
    if kept.is_empty() { format!("https://{host}{path}") } else { format!("https://{host}{path}?{}", kept.join("&")) }
}

fn choice(value: &str, allowed: &[&str], fallback: &str) -> String {
    if allowed.contains(&value) { value } else { fallback }.to_owned()
}

/// A folder path kept as written, read on the text alone (the same on every system, as `candidates.py`): `X:\…`,
/// `\\server\share\…` or `/…`, without `.` / `..` parts, control or direction characters, or `<>"|?*`; else "".
fn folder_text(value: &str) -> String {
    let text = value.trim();
    let bytes = text.as_bytes();
    let drive = bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' && matches!(bytes[2], b'\\' | b'/');
    let rooted = drive || text.starts_with("\\\\") || text.starts_with('/');
    let body = if drive { &text[2..] } else { text };
    let plain = rooted
        && text.chars().count() <= PATH_LIMIT
        && !text.chars().any(|ch| ch.is_control() || direction_mark(ch) || matches!(ch, '<' | '>' | '"' | '|' | '?' | '*'))
        && !body.contains(':')
        && !body.split(['\\', '/']).any(|part| part == "." || part == "..");
    if plain { text.to_owned() } else { String::new() }
}

/// One stored product, checked; None when it is not a product page of the allowlists.
pub(crate) fn normalize(value: &Value) -> Option<Candidate> {
    let map = value.as_object()?;
    let string = |key: &str| map.get(key).and_then(Value::as_str).unwrap_or_default();
    let line = |key: &str, limit: usize| text(string(key), limit, false);
    let count = |key: &str| map.get(key).and_then(Value::as_u64).unwrap_or(0);
    let product_url = candidate_link(string("product_url"))?;
    let platform = platform_of(&product_url)?;
    let (link_shop, item_id) = link_ids(&product_url);
    // The shop id an earlier link showed is kept when this link (a Shopee Affiliate offer) does not show it.
    let stored_shop = string("shop_id");
    let shop_id = if !link_shop.is_empty() {
        link_shop
    } else if !stored_shop.is_empty() && stored_shop.len() <= ID_LIMIT && stored_shop.bytes().all(|byte| byte.is_ascii_digit()) {
        stored_shop.to_owned()
    } else {
        String::new()
    };
    let price_vnd = map.get("price_vnd").and_then(Value::as_u64).filter(|price| *price <= MAX_PRICE);
    let rate_pct = map.get("commission_rate_pct").and_then(Value::as_f64).filter(|rate| rate.is_finite() && (0.0..=100.0).contains(rate));
    Some(Candidate {
        candidate_key: candidate_key(&product_url),
        platform: platform.to_owned(),
        shop_id,
        item_id,
        title: line("title", TITLE_LIMIT),
        price_text: line("price_text", PRICE_LIMIT),
        price_vnd,
        commission_rate_text: line("commission_rate_text", RATE_LIMIT),
        commission_rate_pct: rate_pct,
        commission_amount_text: line("commission_amount_text", AMOUNT_LIMIT),
        // A line of 1.2.18 has no estimate: price × rate.
        est_commission_vnd: map.get("est_commission_vnd").and_then(Value::as_u64).filter(|amount| *amount <= MAX_PRICE)
            .or_else(|| estimate(None, price_vnd, rate_pct)),
        is_xtra: map.get("is_xtra").and_then(Value::as_bool).unwrap_or(false),
        shop_badge: choice(string("shop_badge"), &BADGES, "normal"),
        sold_text: line("sold_text", SOLD_LIMIT),
        sold_count: map.get("sold_count").and_then(Value::as_u64).filter(|sold| *sold <= MAX_COUNT),
        rating_text: line("rating_text", RATING_LIMIT),
        shop_name: line("shop_name", SHOP_LIMIT),
        product_url,
        image_url: allowed_url(string("image_url"), &MEDIA_HOSTS).unwrap_or_default(),
        source_page_url: source_link(string("source_page_url")),
        scanned_at: count("scanned_at"),
        first_seen_at: count("first_seen_at"),
        status: choice(string("status"), &STATUSES, "new"),
        note_vi: line("note_vi", NOTE_LIMIT),
        project_dir: folder_text(string("project_dir")),
        status_updated_at: count("status_updated_at"),
        status_by: choice(string("status_by"), &WRITERS, ""),
    })
}

/// The products of a store's text, in order; the second line of a key and every line that is not a product are
/// skipped (counted).
pub(crate) fn parse_lines(text: &str) -> (Vec<Candidate>, usize) {
    let mut items = Vec::new();
    let mut keys = HashSet::new();
    let mut skipped = 0;
    for line in text.split('\n') {
        let line = line.strip_suffix('\r').unwrap_or(line).trim();
        if line.is_empty() {
            continue;
        }
        let found = (line.len() <= MAX_LINE).then(|| serde_json::from_str::<Value>(line).ok()).flatten().and_then(|value| normalize(&value));
        match found {
            Some(item) if keys.insert(item.candidate_key.clone()) => items.push(item),
            _ => skipped += 1,
        }
    }
    (items, skipped)
}

// ---------------------------------------------------------------------------------------------------------------
// Reading the cards of a list page.

/// One product card the list script read: untrusted.
#[derive(Deserialize, Default, Debug)]
#[serde(default)]
pub(crate) struct RawCard {
    pub href: String,
    pub title: String,
    pub lines: Vec<String>,
    pub image: String,
    pub shop: String,
    /// Short texts of the card's pictures and labels (`alt`, `aria-label`, `title`): a "Mall" or "Yêu thích+" badge
    /// drawn as a picture.
    pub badges: Vec<String>,
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct RawList {
    total: usize,
    cards: Vec<RawCard>,
    error: Option<String>,
}

/// One batch of the list script: the products read (checked), the cards that were not a product page of the
/// allowlists, how many cards the batch held, and how many product cards the page shows in all.
#[derive(Debug, Default)]
pub(crate) struct Batch {
    pub cards: Vec<Candidate>,
    pub dropped: usize,
    pub read: usize,
    pub total: usize,
}

/// A batch the list script returned (a JSON string, serialised as JSON again by the webview), checked.
pub(crate) fn parse_batch(json_text: &str, page_url: &str, now: u64) -> Result<Batch, String> {
    let inner: String = serde_json::from_str(json_text).map_err(|_| fail("Trang chưa sẵn sàng; hãy đợi trang tải xong rồi thử lại"))?;
    let raw: RawList = serde_json::from_str(&inner).map_err(|_| fail("Không đọc được danh sách sản phẩm trên trang"))?;
    if let Some(error) = raw.error.as_deref() {
        return Err(fail(format!("Không đọc được trang: {}", text(error, 160, false))));
    }
    let source = source_link(page_url);
    let mut batch = Batch { read: raw.cards.len(), total: raw.total, ..Batch::default() };
    for card in &raw.cards {
        match read_card(card, &source, now) {
            Some(item) => batch.cards.push(item),
            None => batch.dropped += 1,
        }
    }
    Ok(batch)
}

/// A number on a card: where it is in its line (bytes), its value, and whether it is a percentage or an amount of
/// money (with its currency mark inside `start..end`).
#[derive(Debug, Clone, Copy)]
struct Token {
    start: usize,
    end: usize,
    value: f64,
    percent: bool,
    money: bool,
}

/// A number as a page writes it: `.` / `,` group thousands by three, a last group of one or two digits is the decimal
/// part ("1.290.000", "129,000", "12,5", "4.9"); None for anything else.
fn number_value(digits: &str) -> Option<f64> {
    let parts: Vec<&str> = digits.split(['.', ',']).collect();
    if parts.iter().any(|part| part.is_empty()) {
        return None;
    }
    let last = parts[parts.len() - 1];
    let value = if parts.len() == 1 {
        last.to_owned()
    } else if parts.len() == 2 && last.len() != 3 {
        format!("{}.{last}", parts[0])
    } else if parts[0].len() > 3 || parts[1..parts.len() - 1].iter().any(|part| part.len() != 3) {
        return None;
    } else if last.len() == 3 {
        parts.concat()
    } else if last.len() <= 2 {
        format!("{}.{last}", parts[..parts.len() - 1].concat())
    } else {
        return None;
    };
    value.parse().ok()
}

/// The length of `word` at the start of `tail` (letters compared without case), when no letter follows it.
fn word_at(tail: &str, word: &str) -> Option<usize> {
    let mut used = 0;
    let mut chars = tail.chars();
    for expected in word.chars() {
        let ch = chars.next()?;
        if !ch.to_lowercase().eq(expected.to_lowercase()) {
            return None;
        }
        used += ch.len_utf8();
    }
    (!tail[used..].chars().next().is_some_and(char::is_alphabetic)).then_some(used)
}

const MONEY_AFTER: [&str; 5] = ["₫", "vnđ", "vnd", "đồng", "đ"];
const MULTIPLIERS: [(&str, f64); 3] = [("triệu", 1e6), ("tr", 1e6), ("k", 1e3)];

/// The numbers of a line, in order (a number inside a word, like "S23", is not one).
fn tokens(line: &str) -> Vec<Token> {
    let bytes = line.as_bytes();
    let mut found = Vec::new();
    let mut at = 0;
    while at < bytes.len() {
        if !bytes[at].is_ascii_digit() {
            at += 1;
            continue;
        }
        let start = at;
        let mut end = at;
        while end < bytes.len() && (bytes[end].is_ascii_digit() || (matches!(bytes[end], b'.' | b',') && bytes.get(end + 1).is_some_and(u8::is_ascii_digit))) {
            end += 1;
        }
        at = end;
        if line[..start].chars().next_back().is_some_and(char::is_alphabetic) {
            continue;
        }
        let Some(mut value) = number_value(&line[start..end]) else { continue };
        let mut close = end;
        let tail = &line[close..];
        let multiplier = MULTIPLIERS.iter().find_map(|(word, times)| {
            word_at(tail, word).map(|used| (used, *times)).or_else(|| match (*word, tail.strip_prefix(' ')) {
                ("k", _) | (_, None) => None,
                (_, Some(spaced)) => word_at(spaced, word).map(|used| (used + 1, *times)),
            })
        });
        if let Some((used, times)) = multiplier {
            value *= times;
            close += used;
        }
        let tail = &line[close..];
        let after = tail.strip_prefix(' ').unwrap_or(tail);
        let gap = tail.len() - after.len();
        let mut token = Token { start, end: close, value, percent: false, money: false };
        if after.starts_with('%') {
            token.percent = true;
            token.end = close + gap + 1;
        } else if let Some(used) = MONEY_AFTER.iter().find_map(|word| word_at(after, word)) {
            token.money = true;
            token.end = close + gap + used;
        }
        let before = line[..start].strip_suffix(' ').unwrap_or(&line[..start]);
        if !token.percent && before.ends_with('₫') {
            token.money = true;
            token.start = before.len() - '₫'.len_utf8();
        }
        at = token.end;
        found.push(token);
    }
    found
}

/// The first amount of money in a line, with a range that follows it ("₫129.000 - ₫159.000"): its text and the value
/// of its first number.
pub(crate) fn money_in(line: &str) -> Option<(String, Option<u64>)> {
    let found = tokens(line);
    let first = found.iter().position(|token| token.money)?;
    let mut end = found[first].end;
    if let Some(next) = found.get(first + 1).filter(|next| !next.percent) {
        if matches!(line[end..next.start].trim(), "-" | "–" | "~") {
            end = next.end;
        }
    }
    let value = found[first].value;
    let price = (value >= 0.0 && value <= MAX_PRICE as f64).then(|| value.round() as u64);
    Some((line[found[first].start..end].to_owned(), price))
}

/// The percentages of a line: the text of the largest (with a range it ends, "5% - 10%") and its value.
fn percent_in(line: &str) -> Option<(String, f64)> {
    let found: Vec<Token> = tokens(line).into_iter().filter(|token| token.percent && token.value <= 100.0).collect();
    let (at, best) = found.iter().enumerate().max_by(|a, b| a.1.value.partial_cmp(&b.1.value).unwrap_or(std::cmp::Ordering::Equal))?;
    let mut start = best.start;
    if at > 0 && matches!(line[found[at - 1].end..best.start].trim(), "-" | "–" | "~") {
        start = found[at - 1].start;
    }
    Some((line[start..best.end].to_owned(), best.value))
}

/// A star rating ("4.9", "★4.9", "4,8 (1.2K)", "4.9/5"): its number, with a dot.
pub(crate) fn rating_in(part: &str) -> Option<String> {
    let stars = |ch: char| matches!(ch, '★' | '⭐' | '☆') || ch.is_whitespace();
    let core = part.trim_matches(stars).split('(').next().unwrap_or_default().trim_matches(stars);
    let core = core.strip_suffix("/5").or_else(|| core.strip_suffix("/ 5")).unwrap_or(core).trim_matches(stars);
    let bytes = core.as_bytes();
    let rating = bytes.len() == 3 && (b'1'..=b'5').contains(&bytes[0]) && matches!(bytes[1], b'.' | b',') && bytes[2].is_ascii_digit()
        && !(bytes[0] == b'5' && bytes[2] != b'0');
    rating.then(|| core.replace(',', "."))
}

/// How many were sold ("Đã bán 1,2k", "2,3K sold", "1,2k lượt bán", "10k+ Đã bán").
pub(crate) fn sold_in(line: &str) -> Option<String> {
    for part in line.split(['|', '·', '•']) {
        let lower = part.to_lowercase();
        let source = if lower.len() == part.len() { part } else { lower.as_str() };
        if let Some(at) = lower.find("đã bán") {
            // The number after the label, else the one before it.
            let after = source[at..].trim();
            return Some(if after.bytes().any(|byte| byte.is_ascii_digit()) { after } else { source.trim() }.to_owned());
        }
        if lower.contains("lượt bán") || lower.contains("sold") {
            return Some(source.trim().to_owned());
        }
    }
    None
}

/// The text after the first of `labels` in a line (separators trimmed) and where the label starts; lower-case text
/// when lowering changed the line's length.
fn after_label<'a>(line: &'a str, lower: &'a str, labels: &[&str]) -> Option<(&'a str, usize)> {
    let source = if lower.len() == line.len() { line } else { lower };
    let (start, end) = labels.iter().filter_map(|label| lower.find(label).map(|at| (at, at + label.len()))).min()?;
    let rest = source[end..].trim_start_matches(|ch: char| ch == ':' || ch == '：' || ch == '-' || ch.is_whitespace());
    Some((rest, start))
}

const COMMISSION_LABELS: [&str; 2] = ["hoa hồng", "commission"];
const EARN_LABELS: [&str; 2] = ["kiếm", "earn"];

/// What a card's lines tell (see the module notes).
#[derive(Debug, Default, PartialEq)]
struct Facts {
    title: String,
    price_text: String,
    price_vnd: Option<u64>,
    rate_text: String,
    rate_pct: Option<f64>,
    amount_text: String,
    amount_vnd: Option<u64>,
    sold_text: String,
    rating_text: String,
}

/// The number a sold text says ("Đã bán 10k+" → 10 000, "1,2k" → 1 200, "Đã bán 1.234" → 1 234).
fn sold_number(sold: &str) -> Option<u64> {
    let token = tokens(sold).into_iter().find(|token| !token.percent)?;
    (token.value >= 0.0 && token.value <= MAX_COUNT as f64).then(|| token.value.round() as u64)
}

/// The commission per order: the card's amount, else round(price × rate / 100).
fn estimate(amount: Option<u64>, price: Option<u64>, rate: Option<f64>) -> Option<u64> {
    amount.or_else(|| match (price, rate) {
        (Some(price), Some(rate)) => Some((price as f64 * rate / 100.0).round() as u64).filter(|value| *value <= MAX_PRICE),
        _ => None,
    })
}

/// A card's text or badge, lower case without spaces at the ends.
fn plain(value: &str) -> String {
    value.trim().to_lowercase()
}

/// "HOA HỒNG XTRA" on the card (a line or a badge).
fn xtra_in(lines: &[String], badges: &[String]) -> bool {
    lines.iter().chain(badges).map(|value| plain(value)).any(|value| {
        value == "xtra" || value.contains("hoa hồng xtra") || value.contains("commission xtra") || value.contains("xtra commission")
    })
}

/// The shop's badge on a card: a line that is the badge alone ("Mall", "Yêu thích+", "Yêu thích"), or starts with
/// "Yêu thích+", or a picture's text naming it.
fn badge_in(lines: &[String], badges: &[String]) -> &'static str {
    let plus = |value: &str| ["yêu thích+", "yêu thích +", "preferred+", "preferred plus", "shop yêu thích+"].iter().any(|word| value.starts_with(word));
    let preferred = |value: &str| matches!(value, "yêu thích" | "preferred" | "shop yêu thích" | "shop preferred");
    let mall = |value: &str| matches!(value, "mall" | "shopee mall" | "lazmall" | "mall chính hãng");
    let lines: Vec<String> = lines.iter().map(|line| plain(line)).collect();
    let badges: Vec<String> = badges.iter().map(|badge| plain(badge)).collect();
    if lines.iter().any(|line| mall(line)) || badges.iter().any(|badge| mall(badge) || badge.contains("shopee mall") || badge == "mall") {
        "mall"
    } else if lines.iter().chain(&badges).any(|value| plus(value)) {
        "preferred_plus"
    } else if lines.iter().chain(&badges).any(|value| preferred(value)) {
        "preferred"
    } else {
        "normal"
    }
}

/// A line that is only a shop's badge or the Xtra label (never the title).
fn badge_line(line: &str) -> bool {
    let value = plain(line);
    badge_in(std::slice::from_ref(&value), &[]) != "normal" || matches!(value.as_str(), "xtra" | "hoa hồng xtra")
}

fn card_facts(raw_lines: &[String]) -> Facts {
    // A currency mark shown apart from its number ("₫" / "299.000" as two blocks) is joined to it.
    let mut lines: Vec<String> = Vec::new();
    for line in raw_lines {
        match lines.last_mut() {
            Some(last) if last == "₫" && line.starts_with(|ch: char| ch.is_ascii_digit()) => last.push_str(line),
            Some(last) if matches!(line.as_str(), "₫" | "đ") && last.ends_with(|ch: char| ch.is_ascii_digit()) => last.push_str(line),
            _ => lines.push(line.clone()),
        }
    }
    let mut facts = Facts::default();
    let mut used = vec![false; lines.len()];
    let mut before_label: Vec<Option<String>> = vec![None; lines.len()];
    let search_word = "tìm kiếm";
    for at in 0..lines.len() {
        if used[at] {
            continue;
        }
        // "Tìm kiếm" (search) is not "kiếm" (earn); spaces of the same length keep places in the line.
        let lower = lines[at].to_lowercase().replace(search_word, &" ".repeat(search_word.len()));
        let commission = after_label(&lines[at], &lower, &COMMISSION_LABELS);
        let Some((rest, start)) = commission.or_else(|| after_label(&lines[at], &lower, &EARN_LABELS)) else { continue };
        // "HOA HỒNG XTRA 10%": the Xtra label is not the value; "HOA HỒNG XTRA" alone is a program's name, and the line
        // after it (the price) is not its value.
        let (rest, xtra) = match rest.get(..4) {
            Some(word) if word.eq_ignore_ascii_case("xtra") => (rest[4..].trim_start_matches(|ch: char| ch == ':' || ch == '-' || ch.is_whitespace()), true),
            _ => (rest, false),
        };
        used[at] = true;
        let source = if lower.len() == lines[at].len() { lines[at].as_str() } else { lower.as_str() };
        before_label[at] = Some(source[..start].to_owned());
        // The value is on the label's line, or alone on the next line when the label is alone.
        let segment = if rest.bytes().any(|byte| byte.is_ascii_digit()) {
            rest.to_owned()
        } else if rest.is_empty() && !xtra && at + 1 < lines.len() && !used[at + 1] {
            used[at + 1] = true;
            lines[at + 1].clone()
        } else {
            continue;
        };
        if commission.is_some() && facts.rate_pct.is_none() {
            if let Some((rate, pct)) = percent_in(&segment) {
                facts.rate_text = text(&rate, RATE_LIMIT, false);
                facts.rate_pct = Some(pct);
            }
        }
        if facts.amount_text.is_empty() {
            if let Some((amount, value)) = money_in(&segment) {
                facts.amount_text = text(&amount, AMOUNT_LIMIT, false);
                facts.amount_vnd = value;
            }
        }
    }
    for at in 0..lines.len() {
        let place = if used[at] { before_label[at].as_deref().unwrap_or_default() } else { lines[at].as_str() };
        if let Some((price, value)) = money_in(place) {
            facts.price_text = text(&price, PRICE_LIMIT, false);
            facts.price_vnd = value;
            break;
        }
    }
    let mut title = "";
    for (at, line) in lines.iter().enumerate().filter(|(at, _)| !used[*at]) {
        let sold = sold_in(line);
        let rating = line.split(['|', '·', '•']).find_map(rating_in);
        if facts.sold_text.is_empty() {
            if let Some(sold) = &sold {
                facts.sold_text = text(sold, SOLD_LIMIT, false);
            }
        }
        if facts.rating_text.is_empty() {
            if let Some(rating) = &rating {
                facts.rating_text = text(rating, RATING_LIMIT, false);
            }
        }
        let plain = sold.is_none() && rating.is_none() && money_in(line).is_none() && line.chars().any(char::is_alphabetic) && !badge_line(line);
        if plain && line.chars().count() >= 4 && line.chars().count() > title.chars().count() {
            title = &lines[at];
        }
    }
    facts.title = text(title, TITLE_LIMIT, false);
    facts
}

/// One card the list script read, checked: None when its link is not a product page with an id on the Shopee /
/// TikTok allowlists.
pub(crate) fn read_card(raw: &RawCard, source_page_url: &str, now: u64) -> Option<Candidate> {
    let product_url = candidate_link(&raw.href)?;
    let platform = platform_of(&product_url)?;
    let lines: Vec<String> = raw.lines.iter().take(MAX_CARD_LINES).map(|line| text(line, LINE_LIMIT, false)).filter(|line| !line.is_empty()).collect();
    let badges: Vec<String> = raw.badges.iter().take(MAX_CARD_LINES).map(|badge| text(badge, LINE_LIMIT, false)).filter(|badge| !badge.is_empty()).collect();
    let facts = card_facts(&lines);
    let named = text(&raw.title, TITLE_LIMIT, false);
    let (shop_id, item_id) = link_ids(&product_url);
    Some(Candidate {
        candidate_key: candidate_key(&product_url),
        platform: platform.to_owned(),
        shop_id,
        item_id,
        title: if named.chars().count() >= 8 && named.contains(' ') && !badge_line(&named) { named } else { facts.title },
        price_text: facts.price_text,
        price_vnd: facts.price_vnd,
        commission_rate_text: facts.rate_text,
        commission_rate_pct: facts.rate_pct,
        commission_amount_text: facts.amount_text,
        est_commission_vnd: estimate(facts.amount_vnd, facts.price_vnd, facts.rate_pct),
        is_xtra: xtra_in(&lines, &badges),
        shop_badge: badge_in(&lines, &badges).to_owned(),
        sold_count: sold_number(&facts.sold_text),
        sold_text: facts.sold_text,
        rating_text: facts.rating_text,
        shop_name: text(&raw.shop, SHOP_LIMIT, false),
        product_url,
        image_url: allowed_url(&raw.image, &MEDIA_HOSTS).unwrap_or_default(),
        source_page_url: source_page_url.to_owned(),
        scanned_at: now,
        first_seen_at: now,
        status: "new".into(),
        ..Candidate::default()
    })
}

// ---------------------------------------------------------------------------------------------------------------
// The store.

/// The store's folder under the data root, made when missing; refused when it or `control` is a link.
pub(crate) fn store_dir(data_root: &Path) -> Result<PathBuf, String> {
    let control = data_root.join("control");
    let dir = control.join(FOLDER);
    fs::create_dir_all(&dir).map_err(|error| fail(format!("Không tạo được thư mục kho ứng viên: {error}")))?;
    if !crate::product::plain_dir(&control) || !crate::product::plain_dir(&dir) {
        return Err(fail("Thư mục kho ứng viên là liên kết (symlink/junction); DubFlow không đọc hay ghi vào đó"));
    }
    Ok(dir)
}

/// The stored products and how many lines were skipped; an empty store when the file is not there yet.
pub(crate) fn read_items(dir: &Path) -> Result<(Vec<Candidate>, usize), String> {
    let path = dir.join(FILE);
    let metadata = match fs::symlink_metadata(&path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok((Vec::new(), 0)),
        Err(error) => return Err(fail(format!("Không đọc được kho ứng viên: {error}"))),
    };
    if !metadata.is_file() || crate::edit::is_link(&metadata) {
        return Err(fail("Kho ứng viên không phải tệp thường (symlink/junction); DubFlow không đọc tệp này"));
    }
    let bytes = fs::read(&path).map_err(|error| fail(format!("Không đọc được kho ứng viên: {error}")))?;
    Ok(parse_lines(&String::from_utf8_lossy(&bytes)))
}

fn write_items(dir: &Path, items: &[Candidate]) -> Result<(), String> {
    let mut bytes = Vec::new();
    for item in items {
        serde_json::to_writer(&mut bytes, item).map_err(|error| fail(error.to_string()))?;
        bytes.push(b'\n');
    }
    let partial = dir.join(format!("{FILE}.partial"));
    // A partial left by a stopped writer, or anything else under that name, goes first (a link itself, not its
    // target); the new one is made fresh, so the bytes never go through a name made by someone else.
    if fs::symlink_metadata(&partial).is_ok() {
        fs::remove_file(&partial).map_err(|error| fail(format!("Không ghi được kho ứng viên: {error}")))?;
    }
    let written = fs::OpenOptions::new().write(true).create_new(true).open(&partial).and_then(|mut file| {
        file.write_all(&bytes)?;
        file.sync_all()
    });
    if let Err(error) = written {
        let _ = fs::remove_file(&partial);
        return Err(fail(format!("Không ghi được kho ứng viên: {error}")));
    }
    crate::engine_run::replace_retrying(&partial, &dir.join(FILE)).map_err(|error| fail(format!("Không ghi được kho ứng viên: {error}")))
}

/// One writer at a time (a scan, a mark from the app, an MCP client): an exclusive lock file in the store's folder,
/// the one `candidates.py` takes. A lock older than 10 s was left by a stopped writer and is removed.
fn locked<T>(dir: &Path, work: impl FnOnce() -> Result<T, String>) -> Result<T, String> {
    use std::time::Duration;
    let lock = dir.join(LOCK_FILE);
    for _ in 0..250 {
        match fs::OpenOptions::new().write(true).create_new(true).open(&lock) {
            Ok(file) => {
                drop(file);
                let result = work();
                let _ = fs::remove_file(&lock);
                return result;
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                let age = fs::symlink_metadata(&lock).and_then(|metadata| metadata.modified()).ok().and_then(|time| time.elapsed().ok());
                if age.is_some_and(|age| age > Duration::from_secs(10)) {
                    let _ = fs::remove_file(&lock);
                } else {
                    std::thread::sleep(Duration::from_millis(20));
                }
            }
            Err(error) => return Err(fail(format!("Không khóa được kho ứng viên để ghi: {error}"))),
        }
    }
    Err(fail("Kho ứng viên đang được ghi ở nơi khác; thử lại sau giây lát"))
}

/// What a reading adds to a known product: the values it found (the newest win), never an empty one. Price, rate,
/// amount and sold count are replaced with their texts; the Xtra label only by a reading that showed a commission (a
/// shopee.vn page shows neither); a badge only by a reading that showed one; a Shopee Affiliate / TikTok Creator
/// Center link is kept over a plain product page's. Status, note and project folder are the user's: never touched.
fn refresh(known: &mut Candidate, card: Candidate, now: u64) {
    let commission_shown = !card.commission_rate_text.is_empty() || !card.commission_amount_text.is_empty();
    for (old, new) in [
        (&mut known.title, card.title), (&mut known.rating_text, card.rating_text), (&mut known.shop_name, card.shop_name),
        (&mut known.image_url, card.image_url), (&mut known.source_page_url, card.source_page_url), (&mut known.shop_id, card.shop_id),
        (&mut known.item_id, card.item_id),
    ] {
        if !new.is_empty() {
            *old = new;
        }
    }
    if !card.price_text.is_empty() {
        known.price_text = card.price_text;
        known.price_vnd = card.price_vnd;
    }
    if !card.commission_rate_text.is_empty() {
        known.commission_rate_text = card.commission_rate_text;
        known.commission_rate_pct = card.commission_rate_pct;
    }
    if !card.commission_amount_text.is_empty() {
        known.commission_amount_text = card.commission_amount_text;
    }
    if !card.sold_text.is_empty() {
        known.sold_text = card.sold_text;
        known.sold_count = card.sold_count;
    }
    if commission_shown {
        known.est_commission_vnd = card.est_commission_vnd;
        known.is_xtra = card.is_xtra;
    } else if known.commission_amount_text.is_empty() {
        known.est_commission_vnd = estimate(None, known.price_vnd, known.commission_rate_pct);
    }
    if card.shop_badge != "normal" {
        known.shop_badge = card.shop_badge;
    }
    if !affiliate_page(&known.product_url) || affiliate_page(&card.product_url) {
        known.product_url = card.product_url;
    }
    known.scanned_at = now;
}

/// Adds a scan's products to `items` (new ones at the end, as `new`) and refreshes the known ones: (added, updated).
/// A product read twice in one scan counts once.
pub(crate) fn merge_into(items: &mut Vec<Candidate>, cards: Vec<Candidate>, now: u64) -> (usize, usize) {
    let mut index: HashMap<String, usize> = items.iter().enumerate().map(|(at, item)| (item.candidate_key.clone(), at)).collect();
    let mut seen = HashSet::new();
    let (mut added, mut updated) = (0, 0);
    for card in cards {
        if !seen.insert(card.candidate_key.clone()) {
            continue;
        }
        match index.get(&card.candidate_key) {
            Some(&at) => {
                refresh(&mut items[at], card, now);
                updated += 1;
            }
            None => {
                index.insert(card.candidate_key.clone(), items.len());
                items.push(Candidate {
                    scanned_at: now, first_seen_at: now, status: "new".into(), note_vi: String::new(), project_dir: String::new(),
                    status_updated_at: 0, status_by: String::new(), ..card
                });
                added += 1;
            }
        }
    }
    (added, updated)
}

/// What [`merge`] did: products added, products refreshed, products in the store now, and the keys of the products
/// added (in the page's order; #1303 hands them to the agent that asked for the scan).
#[derive(Serialize, Debug, PartialEq, Eq)]
pub(crate) struct Merged {
    pub added: usize,
    pub updated: usize,
    pub total: usize,
    pub new_keys: Vec<String>,
}

pub(crate) fn merge(dir: &Path, cards: Vec<Candidate>, now: u64) -> Result<Merged, String> {
    locked(dir, || {
        let (mut items, _) = read_items(dir)?;
        let before = items.len();
        let (added, updated) = merge_into(&mut items, cards, now);
        if added + updated > 0 {
            write_items(dir, &items)?;
        }
        // merge_into only appends: the products past the old end are the new ones
        let new_keys = items[before..].iter().map(|item| item.candidate_key.clone()).collect();
        Ok(Merged { added, updated, total: items.len(), new_keys })
    })
}

/// The filters, order and page of a listing (`list_affiliate_candidates`).
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Query {
    pub platform: String,
    pub status: String,
    pub min_commission_pct: f64,
    pub min_est_commission_vnd: Option<u64>,
    pub min_price_vnd: Option<u64>,
    pub max_price_vnd: Option<u64>,
    pub shop_badge: String,
    pub is_xtra: Option<bool>,
    pub keyword: String,
    pub sort_by: String,
    pub offset: usize,
    pub limit: usize,
}

/// The dialog's query, with MCP's defaults (status `new`, sorted by estimated commission): a value it does not know
/// falls back to the default ("all" for a platform, status or badge; the MCP tool refuses one instead).
pub(crate) fn query_of(value: &Value) -> Query {
    let string = |key: &str| value.get(key).and_then(Value::as_str).unwrap_or_default();
    let known = |key: &str, allowed: &[&str], absent: &str| {
        let found = string(key);
        if allowed.contains(&found) || found == "all" {
            found.to_owned()
        } else if value.get(key).is_none_or(Value::is_null) {
            absent.to_owned()
        } else {
            "all".to_owned()
        }
    };
    Query {
        platform: known("platform", &PLATFORMS, "all"),
        status: known("status", &STATUSES, "new"),
        min_commission_pct: value.get("min_commission_pct").and_then(Value::as_f64).filter(|rate| rate.is_finite()).map_or(0.0, |rate| rate.clamp(0.0, 100.0)),
        min_est_commission_vnd: value.get("min_est_commission_vnd").and_then(Value::as_u64),
        min_price_vnd: value.get("min_price_vnd").and_then(Value::as_u64),
        max_price_vnd: value.get("max_price_vnd").and_then(Value::as_u64),
        shop_badge: known("shop_badge", &BADGES, "all"),
        is_xtra: value.get("is_xtra").and_then(Value::as_bool),
        keyword: text(string("keyword"), KEYWORD_LIMIT, false),
        sort_by: if SORTS.contains(&string("sort_by")) { string("sort_by").to_owned() } else { "est_commission_desc".to_owned() },
        offset: value.get("offset").and_then(Value::as_u64).map_or(0, |offset| usize::try_from(offset).unwrap_or(usize::MAX)),
        limit: value.get("limit").and_then(Value::as_u64).map_or(DEFAULT_LIMIT, |limit| usize::try_from(limit).unwrap_or(MAX_LIMIT).clamp(1, MAX_LIMIT)),
    }
}

/// Whether `item` passes the query's filters (`keyword` in lower case).
fn passes(item: &Candidate, query: &Query, keyword: &str) -> bool {
    (query.platform == "all" || item.platform == query.platform)
        && (query.status == "all" || item.status == query.status)
        && (query.min_commission_pct <= 0.0 || item.commission_rate_pct.is_some_and(|rate| rate >= query.min_commission_pct))
        && query.min_est_commission_vnd.is_none_or(|low| item.est_commission_vnd.is_some_and(|amount| amount >= low))
        && query.min_price_vnd.is_none_or(|low| item.price_vnd.is_some_and(|price| price >= low))
        && query.max_price_vnd.is_none_or(|high| item.price_vnd.is_some_and(|price| price <= high))
        && (query.shop_badge == "all" || item.shop_badge == query.shop_badge)
        && query.is_xtra.is_none_or(|xtra| item.is_xtra == xtra)
        && (keyword.is_empty() || [&item.title, &item.shop_name, &item.note_vi].iter().any(|text| text.to_lowercase().contains(keyword)))
}

/// Known values first, the larger first.
fn larger_first<T: PartialOrd>(a: Option<T>, b: Option<T>) -> std::cmp::Ordering {
    use std::cmp::Ordering;
    match (a, b) {
        (Some(x), Some(y)) => y.partial_cmp(&x).unwrap_or(Ordering::Equal),
        (Some(_), None) => Ordering::Less,
        (None, Some(_)) => Ordering::Greater,
        (None, None) => Ordering::Equal,
    }
}

/// A page of the store: `total_count` (all products), `filtered_count`, `offset`, `limit`, `has_more`, `items`.
/// Sorted by estimated commission, rate, sold count or price (unknown last), else by the last scan; ties by the newest
/// scan, then by key.
pub(crate) fn list(items: &[Candidate], query: &Query) -> Value {
    let keyword = query.keyword.to_lowercase();
    let mut found: Vec<&Candidate> = items.iter().filter(|item| passes(item, query, &keyword)).collect();
    let newest = |a: &Candidate, b: &Candidate| b.scanned_at.cmp(&a.scanned_at).then_with(|| a.candidate_key.cmp(&b.candidate_key));
    found.sort_by(|a, b| match query.sort_by.as_str() {
        "est_commission_desc" => larger_first(a.est_commission_vnd, b.est_commission_vnd).then_with(|| newest(a, b)),
        "commission_desc" => larger_first(a.commission_rate_pct, b.commission_rate_pct).then_with(|| newest(a, b)),
        "sold_desc" => larger_first(a.sold_count, b.sold_count).then_with(|| newest(a, b)),
        "price_desc" => larger_first(a.price_vnd, b.price_vnd).then_with(|| newest(a, b)),
        _ => newest(a, b),
    });
    let filtered = found.len();
    let page: Vec<&Candidate> = found.into_iter().skip(query.offset).take(query.limit).collect();
    let has_more = query.offset.saturating_add(page.len()) < filtered;
    json!({"total_count": items.len(), "filtered_count": filtered, "offset": query.offset, "limit": query.limit, "has_more": has_more, "items": page})
}

/// One judgement: a status for one product, with its note and project folder when given (None keeps them).
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Mark {
    pub candidate_key: String,
    pub status: String,
    pub note: Option<String>,
    pub project_dir: Option<String>,
}

/// Applies the judgements in order (a later one for the same product wins): (indexes changed, keys not in the store).
pub(crate) fn mark_items(items: &mut [Candidate], marks: &[Mark], now: u64, by: &str) -> (Vec<usize>, Vec<String>) {
    let index: HashMap<String, usize> = items.iter().enumerate().map(|(at, item)| (item.candidate_key.clone(), at)).collect();
    let mut changed = Vec::new();
    let mut missing = Vec::new();
    for mark in marks {
        let Some(&at) = index.get(&mark.candidate_key) else {
            if !missing.contains(&mark.candidate_key) {
                missing.push(mark.candidate_key.clone());
            }
            continue;
        };
        if !changed.contains(&at) {
            changed.push(at);
        }
        let item = &mut items[at];
        item.status = choice(&mark.status, &STATUSES, &item.status.clone());
        if let Some(note) = &mark.note {
            item.note_vi = text(note, NOTE_LIMIT, false);
        }
        if let Some(dir) = &mark.project_dir {
            item.project_dir = folder_text(dir);
        }
        item.status_updated_at = now;
        item.status_by = choice(by, &WRITERS, "");
    }
    (changed, missing)
}

fn app_store() -> Result<PathBuf, String> {
    store_dir(&crate::control_root()?)
}

/// Adds a scan's products to the app's store.
pub(crate) fn merge_scan(cards: Vec<Candidate>, now: u64) -> Result<Merged, String> {
    merge(&app_store()?, cards, now)
}

/// The store's page for the dialog's "Kho ứng viên" (`query`: platform, status, min_commission_pct, min_price_vnd,
/// max_price_vnd, keyword, sort_by, offset, limit); `skipped` counts the lines that were not products.
#[tauri::command]
pub async fn affiliate_candidates_list(query: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let (items, skipped) = read_items(&app_store()?)?;
        let mut page = list(&items, &query_of(&query));
        page["skipped"] = json!(skipped);
        Ok(page)
    }).await.map_err(|error| fail(error.to_string()))?
}

/// The user's judgement from the dialog: `status` on these products (their note and project folder stay).
#[tauri::command]
pub async fn affiliate_candidates_mark(keys: Vec<String>, status: String) -> Result<Value, String> {
    if !STATUSES.contains(&status.as_str()) {
        return Err(fail("Trạng thái ứng viên không hợp lệ"));
    }
    if keys.is_empty() || keys.len() > MAX_LIMIT {
        return Err(fail("Chọn từ 1 đến 200 ứng viên"));
    }
    tauri::async_runtime::spawn_blocking(move || {
        let dir = app_store()?;
        locked(&dir, || {
            let (mut items, _) = read_items(&dir)?;
            let marks: Vec<Mark> = keys.iter().map(|key| Mark { candidate_key: key.clone(), status: status.clone(), note: None, project_dir: None }).collect();
            let (changed, missing) = mark_items(&mut items, &marks, now_ms(), "app");
            if !changed.is_empty() {
                write_items(&dir, &items)?;
            }
            Ok(json!({"updated": changed.len(), "missing": missing}))
        })
    }).await.map_err(|error| fail(error.to_string()))?
}

/// "Xóa toàn bộ kho ứng viên": only the user, from the dialog, after confirming; returns how many products were removed.
#[tauri::command]
pub async fn affiliate_candidates_clear() -> Result<usize, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let dir = app_store()?;
        locked(&dir, || {
            let (items, _) = read_items(&dir)?;
            match fs::remove_file(dir.join(FILE)) {
                Ok(()) => Ok(items.len()),
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(0),
                Err(error) => Err(fail(format!("Không xóa được kho ứng viên: {error}"))),
            }
        })
    }).await.map_err(|error| fail(error.to_string()))?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(url: &str) -> Candidate {
        normalize(&json!({"product_url": url, "title": "Sản phẩm"})).unwrap()
    }

    fn card(href: &str, lines: &[&str]) -> RawCard {
        RawCard { href: href.into(), lines: lines.iter().map(|line| line.to_string()).collect(), ..RawCard::default() }
    }

    #[test]
    fn links_and_keys_join_two_readings_of_one_product() {
        let link = |value: &str| candidate_link(value);
        assert_eq!(link("https://shopee.vn/Noi-chien-khong-dau-5L-i.123.4567?sp_atk=abc&xptdk=1#reviews").as_deref(),
                   Some("https://shopee.vn/Noi-chien-khong-dau-5L-i.123.4567"));
        assert_eq!(link("https://Shopee.VN/product/123/4567").as_deref(), Some("https://shopee.vn/product/123/4567"));
        assert_eq!(link("https://affiliate.shopee.vn/offer/product_offer/4567?from=list").as_deref(), Some("https://affiliate.shopee.vn/offer/product_offer/4567"));
        assert_eq!(link("https://www.tiktok.com/shop/pdp/may-xay/1729587769570660011?source=x").as_deref(), Some("https://www.tiktok.com/shop/pdp/may-xay/1729587769570660011"));
        assert_eq!(link("https://affiliate.tiktok.com/connection/product-detail?enter_from=x&product_id=1729587769570660099&token=secret").as_deref(),
                   Some("https://affiliate.tiktok.com/connection/product-detail?product_id=1729587769570660099"), "only the id stays of a query");
        for refused in ["https://shopee.vn/search?keyword=noi", "https://shopee.vn/", "https://www.tiktok.com/shop", "https://www.tiktok.com/shop/pdp/",
                        "https://evil.com/Noi-i.1.2", "http://shopee.vn/Noi-i.1.2", "https://shopee.vn.evil.com/Noi-i.1.2", "https://s.shopee.vn\\@evil.com/Noi-i.1.2",
                        "javascript:alert(1)", "https://shopee.vn:444/Noi-i.1.2", ""] {
            assert_eq!(link(refused), None, "{refused}");
        }
        let key = |value: &str| candidate_key(&candidate_link(value).unwrap());
        assert_eq!(key("https://shopee.vn/Noi-i.123.4567"), "shopee:4567");
        assert_eq!(key("https://shopee.vn/product/123/4567"), "shopee:4567");
        assert_eq!(key("https://affiliate.shopee.vn/offer/product_offer/4567"), "shopee:4567");
        assert_eq!(key("https://shop.tiktok.com/view/product/1729587769570660011?region=VN"), "tiktok_shop:1729587769570660011");
        assert_eq!(key("https://www.tiktok.com/shop/pdp/may-xay/1729587769570660011"), "tiktok_shop:1729587769570660011");
        assert_eq!(key("https://affiliate.tiktok.com/connection/product-detail?product_id=1729587769570660099"), "tiktok_shop:1729587769570660099");
        // A product page without a readable id is kept by its link (host and path), never by its title.
        assert_eq!(link("https://www.tiktok.com/shop/pdp/noi-chien?x=1").as_deref(), Some("https://www.tiktok.com/shop/pdp/noi-chien"));
        assert_eq!(key("https://www.tiktok.com/shop/pdp/noi-chien"), "tiktok_shop:url:www.tiktok.com/shop/pdp/noi-chien");
        // The shop and item ids a link shows are kept beside the key.
        assert_eq!(link_ids("https://shopee.vn/Noi-i.123.4567"), ("123".into(), "4567".into()));
        assert_eq!(link_ids("https://shopee.vn/product/123/4567"), ("123".into(), "4567".into()));
        assert_eq!(link_ids("https://affiliate.shopee.vn/offer/product_offer/4567"), ("".into(), "4567".into()));
        assert_eq!(link_ids("https://affiliate.shopee.vn/offer/product_offer/123/4567"), ("123".into(), "4567".into()));
        assert_eq!(key("https://affiliate.shopee.vn/offer/product_offer/123/4567"), "shopee:4567");
        assert_eq!(link_ids("https://www.tiktok.com/shop/pdp/may-xay/1729587769570660011"), ("".into(), "1729587769570660011".into()));
        assert_eq!(source_link("https://shopee.vn/search?keyword=n%E1%BB%93i&page=2&session_token=x#top"), "https://shopee.vn/search?keyword=n%E1%BB%93i");
        assert_eq!(source_link("https://affiliate.shopee.vn/offer/product_offer?auth=x"), "https://affiliate.shopee.vn/offer/product_offer");
        assert_eq!(source_link("https://evil.com/?q=x"), "");
    }

    #[test]
    fn numbers_on_cards_are_read_as_vietnamese_pages_write_them() {
        for (digits, value) in [("1.290.000", Some(1_290_000.0)), ("129,000", Some(129_000.0)), ("12,5", Some(12.5)), ("4.9", Some(4.9)),
                                ("129.000,50", Some(129_000.5)), ("1290", Some(1290.0)), ("1.2.3", None), ("1234.567", None)] {
            assert_eq!(number_value(digits), value, "{digits}");
        }
        assert_eq!(money_in("₫1.290.000"), Some(("₫1.290.000".into(), Some(1_290_000))));
        assert_eq!(money_in("₫ 99.000 - ₫ 129.000"), Some(("₫ 99.000 - ₫ 129.000".into(), Some(99_000))));
        assert_eq!(money_in("129.000₫ - 159.000₫"), Some(("129.000₫ - 159.000₫".into(), Some(129_000))));
        assert_eq!(money_in("Giá 250.000 VNĐ"), Some(("250.000 VNĐ".into(), Some(250_000))));
        assert_eq!(money_in("₫12,5k"), Some(("₫12,5k".into(), Some(12_500))));
        assert_eq!(money_in("3 triệu đồng"), Some(("3 triệu đồng".into(), Some(3_000_000))));
        assert_eq!(money_in("5 đánh giá"), None, "đ starting a word is not đồng");
        assert_eq!(money_in("Đã bán 1,2k"), None);
        assert_eq!(money_in("Galaxy S23 128GB"), None);
        assert_eq!(percent_in("lên đến 15%"), Some(("15%".into(), 15.0)));
        assert_eq!(percent_in("5% - 10,5%"), Some(("5% - 10,5%".into(), 10.5)));
        assert_eq!(percent_in("150%"), None);
        assert_eq!(rating_in("4.9"), Some("4.9".into()));
        assert_eq!(rating_in(" ★4,8 (1.2K) "), Some("4.8".into()));
        assert_eq!(rating_in("4.9/5"), Some("4.9".into()));
        assert_eq!(rating_in("5.5"), None);
        assert_eq!(rating_in("1.5L"), None);
        assert_eq!(sold_in("₫129.000 Đã bán 2k"), Some("Đã bán 2k".into()));
        assert_eq!(sold_in("★4.9 | 2,3K sold"), Some("2,3K sold".into()));
        assert_eq!(sold_in("10k+ Đã bán"), Some("10k+ Đã bán".into()), "the number before the label");
        assert_eq!(sold_number("10k+ Đã bán"), Some(10_000));
    }

    #[test]
    fn a_shopee_search_card_is_read() {
        let raw = RawCard {
            image: "https://down-vn.img.susercontent.com/file/vn-11134207-abc_tn".into(),
            ..card("https://shopee.vn/Noi-chien-khong-dau-5L-i.123.4567?sp_atk=abc", &[
                "Yêu thích+", "Nồi chiên không dầu 5L\u{202E} chống dính\u{0007} cao cấp", "-20%", "₫1.290.000", "4.9", "Đã bán 1,2k", "TP. Hồ Chí Minh",
            ])
        };
        let found = read_card(&raw, "https://shopee.vn/search?keyword=noi", 1_000).unwrap();
        assert_eq!(found, Candidate {
            candidate_key: "shopee:4567".into(), platform: "shopee".into(), shop_id: "123".into(), item_id: "4567".into(),
            title: "Nồi chiên không dầu 5L chống dính cao cấp".into(), price_text: "₫1.290.000".into(), price_vnd: Some(1_290_000),
            shop_badge: "preferred_plus".into(), sold_text: "Đã bán 1,2k".into(), sold_count: Some(1_200), rating_text: "4.9".into(),
            product_url: "https://shopee.vn/Noi-chien-khong-dau-5L-i.123.4567".into(),
            image_url: "https://down-vn.img.susercontent.com/file/vn-11134207-abc_tn".into(),
            source_page_url: "https://shopee.vn/search?keyword=noi".into(), scanned_at: 1_000, first_seen_at: 1_000, status: "new".into(),
            ..Candidate::default()
        });
    }

    #[test]
    fn a_shopee_affiliate_offer_card_is_read_with_its_commission() {
        let raw = RawCard {
            shop: "Shop Nhà Xanh".into(),
            ..card("https://affiliate.shopee.vn/offer/product_offer/22334455667", &[
                "Bình giữ nhiệt inox 500ml", "₫159.000", "Tỷ lệ hoa hồng", "12%", "Hoa hồng: ₫19.080", "Đã bán 3,4k",
            ])
        };
        let found = read_card(&raw, "", 1).unwrap();
        assert_eq!((found.candidate_key.as_str(), found.title.as_str(), found.price_vnd), ("shopee:22334455667", "Bình giữ nhiệt inox 500ml", Some(159_000)));
        assert_eq!((found.shop_id.as_str(), found.item_id.as_str()), ("", "22334455667"), "an offer link does not show the shop");
        assert_eq!((found.commission_rate_text.as_str(), found.commission_rate_pct, found.commission_amount_text.as_str()), ("12%", Some(12.0), "₫19.080"));
        assert_eq!(found.est_commission_vnd, Some(19_080), "the card's amount, not price × rate");
        assert_eq!((found.sold_text.as_str(), found.sold_count, found.shop_name.as_str()), ("Đã bán 3,4k", Some(3_400), "Shop Nhà Xanh"));
        assert_eq!((found.is_xtra, found.shop_badge.as_str()), (false, "normal"));
        // A program name after the label is not an amount: the price on the next line stays the price.
        let xtra = read_card(&card("https://shopee.vn/Binh-i.1.200", &["Bình nước 1L", "Hoa hồng Xtra", "₫89.000", "Hoa hồng 8% - 10%"]), "", 1).unwrap();
        assert_eq!((xtra.price_text.as_str(), xtra.commission_amount_text.as_str(), xtra.commission_rate_text.as_str(), xtra.commission_rate_pct),
                   ("₫89.000", "", "8% - 10%", Some(10.0)));
        assert_eq!((xtra.is_xtra, xtra.est_commission_vnd), (true, Some(8_900)), "Xtra seen; price × the highest rate");
    }

    #[test]
    fn xtra_badges_sold_counts_and_estimates_are_read_from_an_affiliate_card() {
        let raw = card("https://affiliate.shopee.vn/offer/product_offer/987654321", &[
            "HOA HỒNG XTRA", "Mall", "Máy hút bụi cầm tay không dây", "₫1.290.000", "Tỉ lệ hoa hồng 14,5%", "10k+ lượt bán",
        ]);
        let found = read_card(&raw, "", 1).unwrap();
        assert_eq!((found.title.as_str(), found.price_vnd, found.commission_rate_pct), ("Máy hút bụi cầm tay không dây", Some(1_290_000), Some(14.5)));
        assert_eq!((found.is_xtra, found.shop_badge.as_str(), found.sold_count), (true, "mall", Some(10_000)));
        assert_eq!(found.est_commission_vnd, Some(187_050), "round(1.290.000 × 14,5 / 100)");
        // A badge drawn as a picture is read from its text; the strongest wins.
        let pictured = |badges: &[&str], lines: &[&str]| {
            let raw = RawCard { badges: badges.iter().map(|badge| badge.to_string()).collect(), ..card("https://shopee.vn/A-i.1.2", lines) };
            read_card(&raw, "", 1).unwrap().shop_badge
        };
        assert_eq!(pictured(&["Shopee Mall"], &["Ấm siêu tốc 1,8L"]), "mall");
        assert_eq!(pictured(&["Yêu thích+"], &["Ấm siêu tốc 1,8L"]), "preferred_plus");
        assert_eq!(pictured(&[], &["Yêu thích", "Ấm siêu tốc 1,8L"]), "preferred");
        assert_eq!(pictured(&["Yêu thích"], &["Mall", "Ấm siêu tốc 1,8L"]), "mall");
        assert_eq!(pictured(&["flash sale"], &["Ấm siêu tốc yêu thích nhất"]), "normal", "a title naming a word is not a badge");
        for (sold, count) in [("Đã bán 10k+", Some(10_000)), ("1,2k lượt bán", Some(1_200)), ("Đã bán 1.234", Some(1_234)), ("2,3K sold", Some(2_300)),
                              ("Đã bán 3 triệu", Some(3_000_000)), ("Đã bán", None)] {
            assert_eq!(sold_number(sold), count, "{sold}");
        }
        assert_eq!(estimate(None, Some(199_000), Some(12.5)), Some(24_875));
        assert_eq!(estimate(Some(30_000), Some(199_000), Some(12.5)), Some(30_000));
        assert_eq!(estimate(None, None, Some(12.5)), None);
    }

    #[test]
    fn tiktok_cards_are_read() {
        let shop = RawCard {
            image: "https://p16-oec-va.ibyteimg.com/tos/x.jpeg".into(),
            title: "flag".into(),
            ..card("https://www.tiktok.com/shop/pdp/may-xay-sinh-to/1729587769570660011?source=search", &[
                "Máy xay sinh tố mini cầm tay", "129.000₫ - 159.000₫", "4.8 (1.2K)", "2,3K sold",
            ])
        };
        let found = read_card(&shop, "https://www.tiktok.com/shop/s/may-xay", 2).unwrap();
        assert_eq!((found.candidate_key.as_str(), found.platform.as_str(), found.title.as_str()), ("tiktok_shop:1729587769570660011", "tiktok_shop", "Máy xay sinh tố mini cầm tay"));
        assert_eq!((found.item_id.as_str(), found.sold_count), ("1729587769570660011", Some(2_300)));
        assert_eq!((found.price_text.as_str(), found.price_vnd, found.rating_text.as_str(), found.sold_text.as_str()),
                   ("129.000₫ - 159.000₫", Some(129_000), "4.8", "2,3K sold"));
        let creator = card("https://affiliate.tiktok.com/connection/product-detail?product_id=1729587769570660099&enter_from=x",
                           &["Tai nghe bluetooth chống ồn", "₫", "299.000", "Commission rate 15%", "Earn ₫44.850"]);
        let found = read_card(&creator, "", 3).unwrap();
        assert_eq!(found.product_url, "https://affiliate.tiktok.com/connection/product-detail?product_id=1729587769570660099");
        assert_eq!((found.price_text.as_str(), found.commission_rate_pct, found.commission_amount_text.as_str()), ("₫299.000", Some(15.0), "₫44.850"));
        assert_eq!(found.title, "Tai nghe bluetooth chống ồn");
    }

    #[test]
    fn a_card_off_the_allowlists_is_dropped_and_its_text_is_cleaned() {
        assert!(read_card(&card("https://evil.com/Noi-i.1.2", &["Nồi", "₫1"]), "", 1).is_none());
        assert!(read_card(&card("javascript:alert(1)//-i.1.2", &[]), "", 1).is_none());
        let long = "x".repeat(500);
        let raw = RawCard {
            title: "<img src=x onerror=alert(1)> Nồi\u{2066} chiên".into(), image: "https://evil.com/a.jpg".into(), shop: "\u{202E}Shop\u{0000}".into(),
            ..card("https://shopee.vn/Noi-i.1.2", &[long.as_str()])
        };
        let found = read_card(&raw, "", 1).unwrap();
        assert_eq!(found.title, "<img src=x onerror=alert(1)> Nồi chiên", "kept as text; the dialog shows it with textContent");
        assert_eq!((found.image_url.as_str(), found.shop_name.as_str()), ("", "Shop"));
        let batch = parse_batch(&serde_json::to_string(&json!({"total": 3, "cards": [
            {"href": "https://shopee.vn/A-i.1.111", "lines": ["Áo thun cotton", "₫99.000"]},
            {"href": "https://shopee.vn/cart", "lines": []},
            {"href": "https://shopee.vn/B-i.1.222", "lines": ["Quần jean"]},
        ]}).to_string()).unwrap(), "https://evil.com/", 9).unwrap();
        assert_eq!((batch.cards.len(), batch.dropped, batch.read, batch.total), (2, 1, 3, 3));
        assert_eq!(batch.cards[0].source_page_url, "", "a page off the allowlists is not kept as the source");
        assert!(parse_batch(&serde_json::to_string("{\"error\": \"TypeError\"}").unwrap(), "", 1).unwrap_err().contains("TypeError"));
        assert!(parse_batch("null", "", 1).is_err());
    }

    fn fixture(name: &str) -> &'static str {
        match name {
            "in" => include_str!("../../../../tests/product/fixtures/candidates_in.jsonl"),
            "out" => include_str!("../../../../tests/product/fixtures/candidates_out.jsonl"),
            "queries" => include_str!("../../../../tests/product/fixtures/candidates_queries.json"),
            _ => unreachable!(),
        }
    }

    #[test]
    fn the_shared_fixture_normalizes_and_lists_the_same_as_python() {
        let (items, skipped) = parse_lines(fixture("in"));
        let expected: Vec<Value> = fixture("out").lines().filter(|line| !line.trim().is_empty())
            .map(|line| serde_json::from_str(line).unwrap()).collect();
        let got: Vec<Value> = items.iter().map(|item| serde_json::to_value(item).unwrap()).collect();
        assert_eq!(got, expected);
        let queries: Value = serde_json::from_str(fixture("queries")).unwrap();
        assert_eq!(skipped, queries["skipped"].as_u64().unwrap() as usize);
        for case in queries["cases"].as_array().unwrap() {
            let page = list(&items, &query_of(&case["query"]));
            let keys: Vec<&str> = page["items"].as_array().unwrap().iter().map(|item| item["candidate_key"].as_str().unwrap()).collect();
            let want: Vec<&str> = case["keys"].as_array().unwrap().iter().map(|key| key.as_str().unwrap()).collect();
            assert_eq!(keys, want, "{}", case["query"]);
            for field in ["total_count", "filtered_count", "has_more"] {
                assert_eq!(page[field], case[field], "{field} of {}", case["query"]);
            }
        }
    }

    #[test]
    fn a_scan_adds_new_products_and_refreshes_known_ones_without_erasing() {
        let mut known = item("https://shopee.vn/Noi-i.1.100");
        known.commission_rate_text = "10%".into();
        known.commission_rate_pct = Some(10.0);
        known.price_text = "₫100.000".into();
        known.price_vnd = Some(100_000);
        known.status = "shortlisted".into();
        known.note_vi = "Đẹp".into();
        let mut items = vec![known];
        let mut again = item("https://shopee.vn/Noi-chien-moi-i.1.100");
        again.price_text = "₫90.000".into();
        again.price_vnd = Some(90_000);
        let fresh = item("https://shopee.vn/Binh-i.1.200");
        let (added, updated) = merge_into(&mut items, vec![again.clone(), fresh, again], 5_000);
        assert_eq!((added, updated), (1, 1), "a product read twice in one scan counts once");
        assert_eq!(items.len(), 2);
        assert_eq!(items[0].price_vnd, Some(90_000), "the newest price wins");
        assert_eq!(items[0].commission_rate_pct, Some(10.0), "a reading without commission keeps the known one");
        assert_eq!((items[0].status.as_str(), items[0].note_vi.as_str()), ("shortlisted", "Đẹp"), "the judgement stays");
        assert_eq!(items[0].product_url, "https://shopee.vn/Noi-chien-moi-i.1.100");
        assert_eq!((items[1].status.as_str(), items[1].first_seen_at, items[1].scanned_at), ("new", 5_000, 5_000));
        // No ceiling: thousands of products are all kept.
        let many: Vec<Candidate> = (0..5000).map(|n| item(&format!("https://shopee.vn/X-i.9.{}", 1000 + n))).collect();
        let (added, _) = merge_into(&mut items, many, 6_000);
        assert_eq!((added, items.len()), (5000, 5002));
    }

    #[test]
    fn ten_shops_selling_one_model_stay_ten_products() {
        // Same title, same price: ten listings of ten shops are never folded together by their name.
        let cards: Vec<Candidate> = (0..10).map(|shop| read_card(&card(&format!("https://shopee.vn/Noi-chien-khong-dau-5L-i.{}.{}", 500 + shop, 9000 + shop),
            &["Nồi chiên không dầu 5L", "₫990.000"]), "", 1).unwrap()).collect();
        let mut items = Vec::new();
        assert_eq!(merge_into(&mut items, cards, 1), (10, 0));
        let keys: HashSet<&str> = items.iter().map(|item| item.candidate_key.as_str()).collect();
        assert_eq!(keys.len(), 10);
        assert!(items.iter().all(|item| item.title == "Nồi chiên không dầu 5L"));
        assert_eq!(items[3].shop_id, "503");
        // The same listing read again (another link form of it) is one product.
        let again = read_card(&card("https://shopee.vn/product/503/9003", &["Nồi chiên không dầu 5L", "₫950.000"]), "", 2).unwrap();
        assert_eq!(merge_into(&mut items, vec![again], 2), (0, 1));
        assert_eq!((items.len(), items[3].price_vnd), (10, Some(950_000)));
    }

    #[test]
    fn a_shopee_page_and_the_affiliate_offer_of_one_item_meet_and_keep_what_each_showed() {
        let mut items = Vec::new();
        let shop_page = RawCard {
            badges: vec!["Yêu thích+".into()],
            ..card("https://shopee.vn/May-xay-i.123.4567", &["Máy xay sinh tố cầm tay", "₫299.000", "4.8", "Đã bán 2,1k"])
        };
        merge_into(&mut items, vec![read_card(&shop_page, "https://shopee.vn/search?keyword=may", 1).unwrap()], 1);
        let offer = card("https://affiliate.shopee.vn/offer/product_offer/4567", &["HOA HỒNG XTRA", "Máy xay sinh tố cầm tay", "₫289.000", "Tỉ lệ hoa hồng 14,5%"]);
        assert_eq!(merge_into(&mut items, vec![read_card(&offer, "", 2).unwrap()], 2), (0, 1));
        let item = &items[0];
        assert_eq!((item.shop_id.as_str(), item.item_id.as_str()), ("123", "4567"), "the shop id of the first link stays");
        assert_eq!(item.product_url, "https://affiliate.shopee.vn/offer/product_offer/4567", "the Shopee Affiliate page is the product's link");
        assert_eq!((item.commission_rate_pct, item.est_commission_vnd, item.is_xtra), (Some(14.5), Some(41_905), true));
        assert_eq!((item.shop_badge.as_str(), item.sold_count, item.rating_text.as_str()), ("preferred_plus", Some(2_100), "4.8"), "the offer did not show these");
        mark_items(&mut items, &[Mark { candidate_key: "shopee:4567".into(), status: "shortlisted".into(), note: Some("Đẹp".into()), project_dir: None }], 3, "app");
        // shopee.vn again (no commission there): the commission, the Xtra label, the link and the judgement stay.
        let shop_again = card("https://shopee.vn/May-xay-moi-i.123.4567", &["Máy xay sinh tố cầm tay", "₫279.000", "Đã bán 2,5k"]);
        merge_into(&mut items, vec![read_card(&shop_again, "", 4).unwrap()], 4);
        let item = &items[0];
        assert_eq!((item.price_vnd, item.sold_count), (Some(279_000), Some(2_500)), "the newest price and sold count win");
        assert_eq!((item.commission_rate_pct, item.is_xtra), (Some(14.5), true));
        assert_eq!(item.est_commission_vnd, Some(40_455), "re-estimated from the new price and the known rate");
        assert_eq!(item.product_url, "https://affiliate.shopee.vn/offer/product_offer/4567");
        assert_eq!((item.status.as_str(), item.note_vi.as_str(), item.shop_badge.as_str()), ("shortlisted", "Đẹp", "preferred_plus"));
    }

    #[test]
    fn listing_filters_by_estimate_badge_and_xtra_and_sorts_five_ways() {
        let make = |id: u64, est: Option<u64>, rate: Option<f64>, sold: Option<u64>, price: Option<u64>, badge: &str, xtra: bool, status: &str, scanned: u64| Candidate {
            est_commission_vnd: est, commission_rate_pct: rate, sold_count: sold, price_vnd: price, shop_badge: badge.into(), is_xtra: xtra,
            status: status.into(), scanned_at: scanned, ..item(&format!("https://shopee.vn/X-i.1.{id}"))
        };
        let items = vec![
            make(1, Some(20_000), Some(10.0), Some(50), Some(200_000), "mall", false, "new", 1),
            make(2, Some(45_000), Some(15.0), Some(5_000), Some(300_000), "preferred_plus", true, "new", 2),
            make(3, None, None, Some(900), Some(1_000_000), "normal", false, "new", 3),
            make(4, Some(30_000), Some(20.0), None, Some(150_000), "preferred", true, "shortlisted", 4),
            make(5, Some(60_000), Some(12.0), Some(100), None, "mall", false, "rejected", 5),
        ];
        let keys = |query: Value| -> Vec<String> {
            list(&items, &query_of(&query))["items"].as_array().unwrap().iter().map(|item| item["candidate_key"].as_str().unwrap().replace("shopee:", "")).collect()
        };
        assert_eq!(keys(json!({})), ["2", "1", "3"], "status new by default, the largest estimate first, unknown last");
        assert_eq!(keys(json!({"status": "all"})), ["5", "2", "4", "1", "3"]);
        assert_eq!(keys(json!({"status": "all", "sort_by": "commission_desc"})), ["4", "2", "5", "1", "3"]);
        assert_eq!(keys(json!({"status": "all", "sort_by": "sold_desc"})), ["2", "3", "5", "1", "4"]);
        assert_eq!(keys(json!({"status": "all", "sort_by": "price_desc"})), ["3", "2", "1", "4", "5"]);
        assert_eq!(keys(json!({"status": "all", "sort_by": "scanned_desc"})), ["5", "4", "3", "2", "1"]);
        assert_eq!(keys(json!({"status": "all", "min_est_commission_vnd": 30_000})), ["5", "2", "4"]);
        assert_eq!(keys(json!({"status": "all", "shop_badge": "mall"})), ["5", "1"]);
        assert_eq!(keys(json!({"status": "all", "is_xtra": true})), ["2", "4"]);
        assert_eq!(keys(json!({"status": "all", "is_xtra": false, "shop_badge": "normal"})), ["3"]);
        assert_eq!(keys(json!({"status": "shortlisted"})), ["4"]);
        let query = query_of(&json!({"status": "nope", "shop_badge": "vip", "sort_by": "x", "limit": 999}));
        assert_eq!((query.status.as_str(), query.shop_badge.as_str(), query.sort_by.as_str(), query.limit), ("all", "all", "est_commission_desc", MAX_LIMIT));
    }

    #[test]
    fn marks_set_the_judgement_and_name_unknown_keys() {
        let mut items = vec![item("https://shopee.vn/A-i.1.111"), item("https://shopee.vn/B-i.1.222")];
        let mark = |key: &str, status: &str, note: Option<&str>, dir: Option<&str>| Mark {
            candidate_key: key.into(), status: status.into(), note: note.map(Into::into), project_dir: dir.map(Into::into),
        };
        let marks = [
            mark("shopee:222", "rejected", Some(" Hàng\u{202E} nhái "), Some("D:\\Videos\\DubFlow Output\\Ban hang - B [x]")),
            mark("shopee:999", "rejected", None, None),
            mark("shopee:222", "rejected", None, None),
        ];
        let (changed, missing) = mark_items(&mut items, &marks, 7, "mcp");
        assert_eq!((changed, missing), (vec![1], vec!["shopee:999".to_string()]));
        assert_eq!((items[1].status.as_str(), items[1].note_vi.as_str(), items[1].status_by.as_str()), ("rejected", "Hàng nhái", "mcp"));
        assert_eq!(items[1].project_dir, "D:\\Videos\\DubFlow Output\\Ban hang - B [x]");
        mark_items(&mut items, &[mark("shopee:222", "shortlisted", None, Some("D:\\Videos\\..\\outside"))], 8, "app");
        assert_eq!((items[1].note_vi.as_str(), items[1].project_dir.as_str()), ("Hàng nhái", ""), "a path that is not plain is not kept");
        // Several judgements in one call, each its own status: the cluster rule (one project, a backup, the rest rejected).
        let (changed, _) = mark_items(&mut items, &[
            mark("shopee:111", "project_created", Some("Shop vô địch"), Some("D:\\Videos\\Ban hang - A")),
            mark("shopee:222", "rejected", Some("Dự phòng cho shopee:111"), None),
        ], 9, "mcp");
        assert_eq!(changed, vec![0, 1]);
        assert_eq!((items[0].status.as_str(), items[0].project_dir.as_str()), ("project_created", "D:\\Videos\\Ban hang - A"));
        assert_eq!((items[1].status.as_str(), items[1].note_vi.as_str()), ("rejected", "Dự phòng cho shopee:111"));
        // An unknown status changes nothing of the status.
        mark_items(&mut items, &[mark("shopee:111", "deleted", None, None)], 10, "mcp");
        assert_eq!(items[0].status, "project_created");
        for (path, kept) in [("D:/a/b", true), ("\\\\nas\\share\\x", true), ("/home/u/x", true), ("relative\\x", false), ("D:\\a\\.\\b", false),
                             ("D:\\a:b", false), ("D:\\a\u{202E}b", false), ("D:\\a|b", false)] {
            assert_eq!(!folder_text(path).is_empty(), kept, "{path}");
        }
    }

    #[test]
    fn the_store_round_trips_under_its_lock_and_refuses_links() {
        let root = std::env::temp_dir().join(format!("dubflow-candidates-{}-{}", std::process::id(), now_ms()));
        let dir = store_dir(&root).unwrap();
        assert_eq!(read_items(&dir).unwrap(), (Vec::new(), 0), "no file yet: an empty store");
        let merged = merge(&dir, vec![item("https://shopee.vn/A-i.1.111"), item("https://shopee.vn/B-i.1.222")], 10).unwrap();
        assert_eq!(merged, Merged { added: 2, updated: 0, total: 2, new_keys: vec!["shopee:111".into(), "shopee:222".into()] });
        let merged = merge(&dir, vec![item("https://shopee.vn/B-i.1.222"), item("https://shopee.vn/C-i.1.333")], 20).unwrap();
        assert_eq!(merged, Merged { added: 1, updated: 1, total: 3, new_keys: vec!["shopee:333".into()] }, "only the new product's key");
        let (items, skipped) = read_items(&dir).unwrap();
        assert_eq!((items.len(), skipped), (3, 0));
        assert!(!dir.join(LOCK_FILE).exists() && !dir.join(format!("{FILE}.partial")).exists());
        // A lock left by a stopped writer is taken over once it is stale.
        fs::write(dir.join(LOCK_FILE), b"").unwrap();
        let old = std::time::SystemTime::now() - std::time::Duration::from_secs(60);
        fs::File::options().write(true).open(dir.join(LOCK_FILE)).unwrap().set_modified(old).unwrap();
        assert_eq!(merge(&dir, vec![], 30).unwrap().total, 3);
        // A partial file left behind is replaced, not written through.
        fs::write(dir.join(format!("{FILE}.partial")), b"left").unwrap();
        merge(&dir, vec![item("https://shopee.vn/D-i.1.444")], 40).unwrap();
        assert_eq!(read_items(&dir).unwrap().0.len(), 4);
        #[cfg(windows)]
        {
            // The store file as a link (to a file elsewhere) is refused, never followed.
            let outside = root.join("outside.jsonl");
            fs::write(&outside, fs::read(dir.join(FILE)).unwrap()).unwrap();
            fs::remove_file(dir.join(FILE)).unwrap();
            if std::os::windows::fs::symlink_file(&outside, dir.join(FILE)).is_ok() {
                assert!(read_items(&dir).unwrap_err().contains("không phải tệp thường"));
                assert!(merge(&dir, vec![item("https://shopee.vn/E-i.1.555")], 50).is_err());
                assert_eq!(fs::read(&outside).unwrap().iter().filter(|byte| **byte == b'\n').count(), 4, "the target is untouched");
            }
            // The folder as a junction is refused.
            let elsewhere = root.join("elsewhere");
            fs::create_dir_all(&elsewhere).unwrap();
            let linked_root = root.join("linked");
            fs::create_dir_all(linked_root.join("control")).unwrap();
            let junction = std::process::Command::new("cmd").args(["/C", "mklink", "/J"])
                .arg(linked_root.join("control").join(FOLDER)).arg(&elsewhere).output();
            if junction.is_ok_and(|output| output.status.success()) {
                assert!(store_dir(&linked_root).unwrap_err().contains("liên kết"));
            }
        }
        let _ = fs::remove_dir_all(&root);
    }
}
