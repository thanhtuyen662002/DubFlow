# ADR-0065: Bán hàng SKU projects (Product-First)

Status: Accepted. Epic #1116; this record lands with #1108 (PR1) and each later Product-First change (#1109–#1115)
adds its part under "Later changes". Follows ADR-0041 (product videos).

## Context

Bán hàng kept the product form, scripts, photos and clips, voice, speed, music and mastering only in the page's memory.
They were lost when the app closed. A product sold through Shopee or TikTok Shop affiliate links is worked on over
days: the link, the commission, the reference photos, the footage found for it and its renders belong together. The
owner approved a product-first flow on 2026-12-04:

1. pick the product and its affiliate link;
2. find footage of exactly that product;
3. check each clip against the product;
4. render clean videos;
5. get a post package carrying the link.

UI, engine, MCP and docs must agree on every field and limit (the lesson of #1101).

## Decision

### The project on disk

A SKU project is the folder `<base>\DubFlow Output\Ban hang - <name> [<sku>]`.

- `<name>` is the product name as Windows accepts it (`folder_title`, 40 characters).
- `<sku>` is the SKU's ASCII letters and digits (12 at most), or the first 8 hex digits of the project id when there is
  no SKU. A clash gets ` (2)`, ` (3)`…

It holds:

- `product.json`: the project.
- `reference\`: the SKU's reference photos (filled from #1109/#1111).
- `footage\`: footage downloaded for it (from #1111/#1112).
- `run-<12 hex>\`: the renders, laid out exactly as before, so the run list, Mẫu, the review and Chỉnh sửa keep
  working unchanged.
- `.product.lock`: present only while a writer holds it.

`<base>` is the profile's Thư mục kết quả when set, else Videos. A render started from an open project is made inside
the project's folder (`product_render` takes `projectDir`) and is recorded in its `renders`. Without a project a render
is made as before.

### product.json (schema_version 1)

Every field is always present. `product_project.rs::normalize` and `engine/dubflow/product/project.py::normalize` apply
the same rules and are held to the same fixtures (`tests/product/fixtures/project_{full,messy}_{in,out}.json`):

| Field | Rule |
| --- | --- |
| `schema_version` | 1; a file of another version is refused ("hãy cập nhật DubFlow") |
| `id` | `sku-` + 12 hex, set at creation |
| `revision`, `created_at`, `updated_at` | integers set by the writer (ms since 1970) |
| `updated_by` | `app` or `mcp` |
| `sku_id` | text, 64 characters |
| `source_platform` | `shopee`, `tiktok_shop` or `manual` |
| `product_url` | https on the Shopee, TikTok or 1688/Taobao/Tmall list, or "" |
| `affiliate_link` | https on the Shopee or TikTok list, or "" |
| `shop_name` | 120 characters |
| `commission_rate` | 20 characters |
| `price` | 60 characters |
| `name` | 120 characters |
| `features` | up to 8, 200 characters each, empty ones dropped |
| `target_audience` | 200 characters |
| `extra_notes` | 500 characters, line breaks kept |
| `source_text` | 12000 characters, line breaks kept |
| `reference_images` | up to 10 of `{file: "reference/<name>.<jpg/jpeg/png/webp/bmp>", sha256, from_url (CDN list), w, h ≤ 20000}` |
| `source_keywords_zh` | up to 10, 100 characters each |
| `footage_items` | up to 200 photos and clips (see below) |
| `scripts` | up to 10 of `{text (3000), use}` |
| `voice_id` | letters, digits, `.`, `_`, `-` (96) |
| `speed` | 1.0–1.3 |
| `template` | `ban-tin`, `toan-man-hinh` or `chi-chu` |
| `background` | a library background id (64 hex) or null |
| `background_focus` | `{x, y}`, 0–1 |
| `music` | a plain absolute path to MP3/M4A/AAC/WAV/OGG/FLAC, or null |
| `music_volume` | 0–1, default 0.15 |
| `mastering_level` | `off`, `light`, `balanced` or `dynamic` (`strong` is read as `dynamic`) |
| `clean_footage_mode` | `off`, `cover` or `crop` (used from #1110) |
| `audio_options` | `{auto_ducking, clip_sfx_volume 0–0.3}` (used from #1113) |
| `look_options` | `{panel_color "#0E7A3B", accent_color "#FFD400"}`, `#RRGGBB` (used from #1113); `price_display always/ending/hidden`, `safe_area` (#1168) |
| `cta_options` | `{enabled, text (80), position bottom/end}` (used from #1113) |
| `renders` | up to 200 of `{run, created_at, variants ≤ 5, state, post_package}` |

Text loses control characters (line breaks and tabs stay where noted) and surrounding whitespace, then is cut to its
limit. Numbers are clamped and rounded to 3 decimals. An unknown value falls back to its default. Unknown fields are
dropped, so a key, cookie or token sent by mistake is never stored. The only refusal is a link off the allowlist.

**Footage items.** Each item is:

- `id`: `f-` + 8 hex, from the path's FNV-1a so a file keeps its id.
- `path`: a plain absolute Windows path, no `.` or `..` part.
- `kind`: `photo` or `clip`.
- `origin`: `local`, `discover`, `1688`, `taobao` or `queue`.
- `page_url`: an allowlisted page, or "".
- `use`.
- `order`: renumbered from 0.
- `sfx`: 0–0.3 or null.
- `match`: `{status UNCHECKED/MATCH/WARNING/MISMATCH/ERROR/SKIPPED, reason_vi (300), confidence 0–1000, override,
  checked_at, cache_key (64 hex)}`.

Paths repeated without regard to case are dropped.

**Links.** A link is read on its text, the same way on all three sides (Rust, Python, TypeScript):

- `https://`, then a host of ASCII letters, digits, dots and hyphens, then `/`, `?`, `#` or the end;
- so no user, password, port, percent-encoding or IP literal;
- no whitespace, control character or backslash anywhere;
- at most 2048 bytes.

The owner's lists (`*.x` is a subdomain of `x`, never `x` itself):

- Shopee: shopee.vn, *.shopee.vn, s.shopee.vn, shope.ee, shp.ee, vn.shp.ee, coll.shopee.vn, affiliate.shopee.vn,
  shopee.com.vn.
- TikTok: *.tiktok.com, vt.tiktok.com, vm.tiktok.com, shop.tiktok.com, seller-vn.tiktok.com, affiliate.tiktok.com,
  affiliate-vn.tiktok.com.
- Product sources: 1688.com, *.1688.com, taobao.com, *.taobao.com, tmall.com, *.tmall.com.
- Media CDNs (for `from_url`): *.susercontent.com, cf.shopee.vn, *.tiktokcdn.com, *.tiktokcdn-us.com, *.tiktokcdn-eu.com,
  *.ibyteimg.com, *.ttwstatic.com, *.alicdn.com, cloud.video.taobao.com.
- Footage pages (for `page_url`): douyin, bilibili, kuaishou, xinpianchang, youtube (+ youtu.be) and skypixel, each with
  its subdomains.

### Writing

- **Folder checks.** A project folder must be named `Ban hang - …`, sit directly in a folder named `DubFlow Output`, and
  both must be plain folders (never a symlink or junction) that resolve to that place. `product.json` must be a regular
  file of at most 2 MiB. It is written to `product.json.partial`, then replaced (retried while a reader holds it).
- **Compare and swap.** A save names the revision it was based on. When the project has moved on, nothing is written
  and the current project is returned (`saved: false`). A save that changes nothing but the bookkeeping keeps the
  revision.
- **One writer at a time.** Each read-compare-write holds `.product.lock`: created exclusively, removed after, and
  taken over when older than 10 s (a stopped writer). The page's autosave, the host recording a render and an MCP
  client never interleave.
- **Render history is the host's own.** `renders` is written only by `record_render` (RUNNING when a run starts, its
  final state when the engine exits) and by "Tạo dự án từ lần tạo này". What the page or a client sends for it is
  ignored.

### The page

- A **Dự án sản phẩm** card heads the page: a list of the projects found below the saving folders (last changed
  first), the save state, and "Mở thư mục".
- **Chi tiết sản phẩm** adds Mã SKU, Nguồn, Link sản phẩm, Link affiliate, Tên shop and Hoa hồng.
- A link off the allowlist is named under the fields and is not saved (the saved one stays).
- **Creation.** Nothing is created until the page holds a name, SKU, link, description, photo/clip or non-empty
  script. Then the project is made, and every change is saved 800 ms after the last edit. Hiding or closing the app
  saves at once.
- **Reopening.** The open project is remembered (`dubflow.product.openProject.v1`) and reopens when the app starts.
- **Thêm mới** saves and closes the project and blanks the form; voice, template and music stay.
- **Saved elsewhere.** When an MCP client saved in between, the page's own changes win field by field, the rest is
  taken from the newer project and shown, and the page saves again. Coming back to the page shows a change made
  elsewhere when nothing is waiting to be saved.
- **Old runs.** A run made before projects lists and opens as before. Its results offer "Tạo dự án từ lần tạo này",
  which writes `product.json` into its `Ban hang - …` folder from the run's request. A run inside a project offers
  "Mở dự án của video này".

### MCP

Four tools: `list_product_projects`, `get_product_project`, `create_product_project` and `update_product_project`
(base_revision, compare and swap). Total 71 tools.

**Allowed folders.** A project is opened only in a DubFlow Output folder the server knows: the profile's results
folder, Videos, or one passed as `root` or just created.

**What a client may set** (`EDITABLE`): the product and link fields, features, audience, notes, source text, Chinese
keywords, footage (path, origin, page, use), scripts, voice, speed, template, background, focus, music, volume and
mastering level.

**What a client never sets:**

- reference photos, which come from the app's download or picker;
- match checks and overrides: a file already in the project keeps its check, and a new one is UNCHECKED;
- clean, audio, look and CTA options;
- renders.

Each later change adds its field to `EDITABLE` when the render uses it.

## Owner's answers (2026-12-04)

- **Q1.** One epic and eight leaf issues (#1108–#1115) on `agent/issue-<n>-product-first-*` branches. Each passes the
  four CI lanes and merges in order. No release until the owner approves `docs/reports/upgrade-report-product-first.md`.
- **Q2.** Reference photos are the images the page shows, downloaded from the CDN allowlist only: no cookies, magic
  bytes checked, size capped.
- **Q3.** For 1688/Taobao image search the user clicks the camera button and picks the photo. The app opens the
  project's `reference\` folder, and drag-drop into the embedded page where WebView2 supports it reliably.
- **Q4.** The match gate is required only for external clips (`discover`, `1688`, `taobao`, `queue`) when the project
  has reference photos. Local files can be checked by hand.
- **Q5.** Shopee/TikTok login by password or QR on the page first; Google/Facebook pop-ups later.
- **Q6.** The domain lists above.

Adjustments:

1. Keyframes: 3 (20/50/80%) for a clip of 15 s or less, 5 (10/30/50/70/90%) above, or mid-shot frames when a scene
   analysis exists.
2. An explicit override "Tôi đã tự kiểm tra khớp mẫu, vẫn dựng".
3. "Dán link Affiliate từ Clipboard", allowlist-checked, beside "Lưu sản phẩm vào dự án".
4. Bản tin colours with a contrast check and an exact preview.
5. Facebook Reels puts no affiliate link in the description, only in `pinned_comment.txt`. YouTube Shorts gets no
   "link below" call to action.

Standing rules for every Product-First change:

- No hidden API calls, background scraping or automatic clicks on Shopee/TikTok. The page is read only when the user
  presses a button.
- Keys stay in Windows Credential Manager, never in `product.json` or MCP.
- Every path is checked against symlinks and junctions.
- The 71 MCP tools and every existing flow keep working.

## Consequences

- **Projects vs. plain runs.** A product's work survives restarts and is shared with MCP clients without either
  overwriting the other. Renders started from the page now land in the project's folder under the results folder
  (or Videos), no longer next to the first photo. Renders made without a project (MCP `create_product_video`, which
  gains `product_project` in #1115) are unchanged.
- **Schema changes.** `product.json` is a durable schema: a new field needs a schema_version bump or a default that
  older readers drop safely. A file of a newer version is refused rather than rewritten.
- **Three normalisers.** They must stay in step. The shared fixtures fail the Rust and Python tests when they differ,
  and the TypeScript link check has its own copy of the cases.

## Later changes

(Each Product-First change adds its part here.)

### #1109 — SKU match gate

**Reference photos.** "Thêm ảnh mẫu…" under the photos on the Bán hàng page (`product_reference_add`) takes 1–10
photos at a time, at most 10 per project. Each must be a plain file (no link or junction) of at most 20 MB whose first
bytes are a JPEG, PNG, WebP or BMP image of 1–20000 px a side (`product_match.rs::image_info`; never the name alone).
It is copied into `reference\<sha256 first 16 hex>.<format>` (written to a partial file, then renamed), so the same
photo twice is one entry. "×" on a photo (`product_reference_remove`) takes it out and deletes the app's own copy.
Adding or removing a photo sends every photo and clip back to UNCHECKED with "Ảnh mẫu SKU đã đổi; hãy kiểm định lại."
(the user's `override` is kept).

**The check.** "Kiểm định khớp mẫu" (`product_match_check`, with the page's AI provider; a preset without vision is
refused) starts `python -B -m engine.dubflow.product.match` with the key only in that process's environment
(`DUBFLOW_AI_KEY`, read from Windows Credential Manager and removed from the environment at start). One check runs at
a time per project; "Dừng" stops it after the current item, and finished items keep their results.

- Frames: a photo is sent once at most 768 px a side; a clip of 15 s or less as 3 frames (20/50/80% of its length),
  a longer one as 5 frames (10/30/50/70/90%), each at most 512 px, JPEG. At most 4 reference photos are sent (768 px).
  **Not done:** mid-shot frames from a scene analysis. The fixed fractions are always used; no scene analysis exists
  for footage on the Bán hàng page today.
- The model answers `{status, reason_vi, confidence 0–100, differences[{kind, detail}]}` (prompt `match-v1`). The
  confidence is stored ×10 (0–1000): 85 is MATCH 850/1000; a 0–1 fraction is read as such (0.85 is 850). Below 500
  the answer becomes WARNING with "AI chưa chắc chắn (N/1000): …". An answer off that shape (no known status, an
  empty reason, no number, or a number off 0–100 such as 300) is ERROR with confidence 0 and "AI trả lời không đúng
  mẫu nên chưa kiểm định được; hãy kiểm định lại hoặc tự xác nhận khớp mẫu." (#1128; it was WARNING before, which
  passed the gate). Such an answer is not cached, so checking again asks the AI again. A cached answer is read back
  on its 0–1000 scale as it is. A MISMATCH without the user's override is unticked
  (`use: false`). One item that cannot be read or answered is ERROR; the check goes on. An AI error with code KEY,
  BALANCE, QUOTA, MODEL or REFUSED stops the check (`status.json` `error_code`; KEY adds "Hãy nhập lại khóa API trong
  trang Bán hàng.").
- `<project>\.match\` (plain folder, refused when it is a link) holds `request.json`, `status.json`
  (`state` RUNNING/COMPLETED/FAILED/CANCELLED, `done`, `total`, `message`, `counts`, `request_id`), `cancel`, the
  engine log and one cache file per answer. The cache key is sha256 of the file's content, the reference photos'
  digest, `match-v1`, the provider and the model. The same clip against the same photos is not asked twice.
- Results go into `product.json` under the project lock as each item's `match`
  (`status`, `reason_vi`, `confidence`, `override`, `cache_key`, `checked_at`), by `updated_by: "app"`.

**Host fields.** `reference_images` and each footage item's `match` join `renders` as fields only the host writes. On
a page save (`product_project.rs::keep_host_fields`, `project.py::keep_host_fields`) and an MCP update
(`project.py::client_footage`), they are taken from the stored project. A path the project did not have starts
UNCHECKED. A client can neither mark a clip as matching nor override a mismatch.

**The gate.** A render from a project with reference photos (`product.rs` → `product_match::gate`) refuses the
photos and clips it would use that came from outside the user's folders (`origin` discover, 1688, taobao or queue) and
are not MATCH or WARNING, unless the user confirmed. The page shows the dialog first, with "Tôi đã tự kiểm tra khớp
mẫu, vẫn dựng" and "Để tôi kiểm tra" (focused). Confirming sends `matchConfirmed`; the host records `override: true` on
those items. Footage with `origin: local` is never stopped: the user checks their own files. Ticking a MISMATCH clip
again asks "Tôi đã tự kiểm tra khớp mẫu, vẫn dùng" (`product_match_override`).

**Labels.** Each photo and clip on the page shows Khớp mẫu, Cần xem lại, Không khớp, Lỗi kiểm định, Chưa kiểm định
(only when the project has reference photos) or Đã tự xác nhận. The tooltip shows the AI's reason and "độ tin cậy
N/1000".

**MCP.** `verify_product_match(project_dir, footage_ids?)` (72 tools) asks the app to run the check. It writes an
inbox request of kind `product_match` (`inbox.rs::MatchRequest`), and the open app starts it with the Bán hàng
page's AI, answering STARTED or REJECTED. The MCP server never sees a key. `get_product_project` returns
`match_check` (the project's `status.json`), and with `match_request: <id>` that request's state (WAITING_FOR_APP,
STARTED, REJECTED, FAILED, IN_APP).

### #1110 — Làm sạch hình (clean footage)

**The option.** "Làm sạch hình" under "Tối ưu hậu kỳ tự động" in step 6 of the Bán hàng page: **Tắt** (default),
**Tự động che chữ & logo** or **Cắt khung sạch**. It is stored as `clean_footage_mode` (`off|cover|crop`, already in
schema 1). Each photo gets a "Che chữ" tick while the option is on, stored as the footage item's `clean` (default
false). A photo is covered only with that tick, in either mode. The render request carries
`cleanFootage {mode, coverStyle, photos}`: `photos` are indexes among the visuals sent, and `coverStyle` is the
profile's cover style (`dubflow.coverStyle.v1`, set in Chỉnh sửa → Che; edge stretch unless changed). `product.rs`
checks it again (mode, cover style, photo indexes). The spec gets `clean_footage {mode, cover_style, photos}` only
when the mode is not off and the template shows footage.

**Off is the old render.** Without `clean_footage` nothing is scanned. The FFmpeg command is byte-identical to the one
before (`tests/product/test_clean.py::OffTests`).

**Finding text** (`engine/dubflow/product/clean.py`). DubFlow's text detector (PP-OCRv4, the profile
`models/manifests/production-ocr-det-v1.json`, as the documentary's clean framing uses it) scans each clip used,
and each ticked photo, once: twice a second at 960 px (`docu/clean.py::scan`), with each sample's picture box. The
scan is cached by the file's content (`<sha256 first 32 hex>.json`). The cache is the project's `.clean\` folder for
a run inside a SKU project, else the run's `.dubflow-work\clean\`. Only text seen on the part of the clip a segment
reads (its offset to its end + 0.2 s, ± 0.5 s; wrapping to the start when the clip loops) counts for that segment,
plus the clip's logo-like marks (text present in at least 12% of its samples, `docu/clean.py::persistent`). Without
the detector in the install, the video is made as it is, with a warning.

**Cover.** The segment's text boxes, grown by 1.2% and joined where they touch (at most 48 rectangles), are covered
for the whole segment with `cover_filtergraph` in the profile's style, before the photo or clip is fitted to the
frame. Each segment's fragment has its pad labels prefixed (`s<n>…`, the new `prefix` of
`blur_filtergraph`/`cover_filtergraph`; an empty prefix gives the same graph as before).

**Crop.** Each clip segment shows the least zoomed window of the media area's shape (1080×1920 for Toàn màn hình,
1080×1200 for Bản tin; `docu/clean.py::base_rect` and `crop_pixels` gain a `target` ratio, 16:9 by default) clear of
that text, the logo-like marks and the clip's black bars. It is at most 1.3× closer than the usual centre crop, and
the most centred among equals. The window replaces the centre crop and the planner's focus. A segment no such window
fits is covered instead, and the video's status says how many.

**Report.** Each finished video's status gains
`clean {mode, covered, cropped, clean, fallback, warnings?}`.

### #1111 — Nguồn sản phẩm (Affiliate Hub)

**Entry.** "Nguồn sản phẩm…" in the Bán hàng page's "Dự án sản phẩm" card opens a dialog with four tabs: Shopee
(`https://shopee.vn/`), Shopee Affiliate (`https://affiliate.shopee.vn/`), TikTok Shop (`https://www.tiktok.com/shop`)
and TikTok Creator Center (`https://affiliate.tiktok.com/`), plus "Quay lại", "Tải lại",
"Dán link Affiliate từ Clipboard" and "Lưu sản phẩm vào dự án". #1112 adds the 1688 and Taobao tabs (below).

**The page.** A child webview of its own (`affiliate`, or the frameless window `affiliate-window` where child webviews
cannot be made) over the dialog's box, sharing the app's browser profile so a login is kept. No initialization script
is added. New-window links load in the page itself. The page closes with the dialog: no hidden window stays behind.
DubFlow makes no API call and no automatic click, scroll or request on Shopee or TikTok. "Quay lại" runs
`history.back()` only when pressed.

**Reading** (`affiliate_read`). Only on press, and only when the page's address is https on the Shopee or TikTok
allowlist (no port, user or password). A fixed script (`affiliate.rs::READ_SCRIPT`) reads the following:

- the shown `h1`;
- the largest price text in the top two screens;
- the block after a "Mô tả sản phẩm" / "Chi tiết sản phẩm" label;
- the shop name (a shop-name element, or the box with "Xem Shop");
- a commission percentage after "Hoa hồng" / "Commission";
- the shown photos in the top two screens;
- short affiliate links (`s.shopee.vn`, `shope.ee`, `shp.ee`, `vn.shp.ee`, `vt.tiktok.com`, `vm.tiktok.com`) shown as
  text, in a link, or in a visible non-password input.

Where the visible page does not show something plainly, the page's own schema.org `Product` (`ld+json`) and `og:` tags
fill the gap. The script never clicks, scrolls, fetches, or reads a password field.

`parse_read` treats every value as untrusted:

- The reply is at most 1 MB.
- Text loses control and direction (bidi) characters. Lengths are capped at the project's limits: name 120, price 60,
  shop 120, commission 20, description 8000 (with line breaks).
- The product link is the canonical link or the address without `#…`, on the Shopee/TikTok allowlist, and only when it
  is a product page: Shopee `…-i.<shop>.<item>` or `/product/…`, TikTok `/product/…` or `/pdp/…`.
- Photos must be on `MEDIA_HOSTS`, at most 20. Shopee `_tn` and `@resize…` thumbnails become the full photo.
- At most 5 short affiliate links are kept.
- `missing` names each field not found: Tên sản phẩm, Giá, Mô tả, Tên shop, Hoa hồng, Ảnh sản phẩm, Link sản phẩm,
  Link affiliate.

**Review.** The page is hidden and a form takes its place, with every field editable. A field the page did not show,
and that is still empty, is marked. Fields the reading did not find keep the Bán hàng page's value. The first 3 photos
are ticked, as many as the project still has room for (at most 10 reference photos).

"Lưu vào dự án" does three things:

1. It puts the fields on the Bán hàng page. The description joins "Mô tả sản phẩm" once, at most 12 000 characters.
   An empty field never clears the page's value.
2. It saves the project, creating one from the name if none is open.
3. It calls `product_reference_fetch` for the ticked photos.

Links off the allowlists are named and not saved. All text is shown with `textContent` or input values, never HTML.

**Clipboard** (`affiliate_clipboard_link`). Reads the clipboard's Unicode text (Win32, at most 64 K characters) and
keeps the first https link on the Shopee / TikTok Shop allowlist, with any trailing punctuation removed. During a
review the link fills the review's field. Otherwise it goes straight to the page's "Link affiliate" field and is saved.

**Photos** (`product_reference_fetch(dir, urls)`). Accepts 1–10 links, each https on `MEDIA_HOSTS`. Steps:

1. `python -m engine.dubflow.product.images` downloads them into a fresh folder under `<project>\.reference-fetch\`:
   - no cookie jar, no referrer;
   - https only, through an opener without file, ftp, data or plain-http handlers;
   - redirects only to `MEDIA_HOSTS`, at most 3;
   - `Accept` without AVIF;
   - at most 20 MB, checked by `Content-Length` first and then the bytes read;
   - 20 s per photo, 240 s in all;
   - JPEG/PNG/WebP/BMP by the first bytes.
2. The host checks each `NN.img` again exactly like "Thêm ảnh mẫu…": a plain file, at most 20 MB, format and 1–20 000 px
   by its bytes, kept as `reference\<sha16>.<fmt>` with `from_url`.
3. The fresh folder is removed.

The reply is `{dir, project, added, failed: [{url, error}]}`. A photo that fails is named and the others are kept. The
reference set changing sends the checks back to UNCHECKED, as #1109 does.

### #1112 — Tìm nguồn gốc bằng ảnh (1688 / Taobao) and "Gắn vào SKU đang mở"

**Tabs.** Nguồn sản phẩm gains two tabs after the four of #1111: 1688 (`https://www.1688.com/`) and Taobao
(`https://www.taobao.com/`). On these two, "Dán link Affiliate từ Clipboard" and "Lưu sản phẩm vào dự án" give way to
"Mở thư mục ảnh mẫu" and "Lấy từ khóa & video từ trang". "Tìm nguồn gốc bằng ảnh", next to "Thêm ảnh mẫu…" on the
Bán hàng page, opens the dialog on 1688 together with the project's photos.

**Search by image is the user's.** DubFlow never puts a file into the page (no file-input filling, no DevTools). The
user presses the page's own camera button and picks a photo. "Mở thư mục ảnh mẫu" (`product_reference_folder(dir)`)
opens `<project>\reference\` in Explorer for that: the project folder is checked (`project_dir`) and `reference\` is
made when missing and refused when it is a junction or symlink. The affiliate page also accepts files dragged from
Explorer: its webview is built with `disable_drag_drop_handler()` (`Embed::drops`), so the drop reaches the page instead
of the app. The Douyin, Khám phá and Bilibili pages keep the app's handler.

**Reading** (`affiliate_source_read`). Only on press, and only when the page's address is https on `SOURCE_HOSTS`
(1688, Taobao, Tmall; no port, user or password); `*.1688.com` is `1688`, the others `taobao`. A fixed read-only script
(`affiliate.rs::SOURCE_SCRIPT`) collects:

- titles with Chinese characters: the shown `h1`, shown `[class*=title]` / `[title]` elements in the top three
  screens, `og:title` and the document title (store suffixes such as "-淘宝网" removed), at most 30;
- intro video addresses: each `video`'s `currentSrc` / `src`, its `source[src]`, `og:video` and `og:video:url`, at most
  20.

It never clicks, scrolls, fetches or submits. `parse_source` checks the reply (at most 1 MB): titles lose control and
bidi characters, are cut to 100 characters, must hold at least three CJK characters (so a menu label such as 首页 is not one), and at most 10 distinct ones are
kept; videos must be https on `VIDEO_HOSTS` (`*.alicdn.com`, `cloud.video.taobao.com`), at most 5; the page link is the
canonical link or the address without `#…`, on `SOURCE_HOSTS`. The reply is `{platform, pageUrl, keywords, videos}`.

**Review.** The page is hidden and a form takes its place. Each keyword has a tick and an editable field (all ticked).
"Hậu tố tìm clip sạch" offers 空镜, 无字幕 and 4K 超清 (all three are Khám phá suffixes). The videos are listed as text
(host and file name, never played), the first ones ticked, at most 5 and only as many as the Bán hàng page still takes
(30 photos/clips). Three buttons:

- "Quay lại trang" shows the page again.
- "Tìm trên Khám phá" closes the dialog, opens Khám phá and searches the first ticked keyword (its first 30 characters)
  followed by the suffix, at most 100 characters.
- "Lưu vào dự án" saves the page first (a project is made when the page holds something worth keeping; otherwise the
  user is told to type a name or SKU). Then `product_project_keywords(dir, keywords)` keeps the ticked keywords in
  `source_keywords_zh` (1–10; newest first, each once, at most 10, each checked by `product.json`'s own rules), and
  `product_footage_fetch(dir, urls, origin, pageUrl)` fetches the ticked videos.

**Intro videos** (`product_footage_fetch`). `origin` must be `1688` or `taobao`; 1–5 links, each https on
`VIDEO_HOSTS`. Steps:

1. `python -m engine.dubflow.product.images --kind video` downloads them into a fresh folder under
   `<project>\.footage-fetch\`, with the photo rules of #1111 applied to videos: no cookie jar or referrer, redirects
   only to `VIDEO_HOSTS` (at most 3), at most 300 MB each (`Content-Length` first, then the bytes read), 120 s each,
   630 s in all, and only MP4/MOV (an ISO `ftyp` box) or WebM (EBML) by the first bytes, so an HLS playlist or an HTML
   page is refused.
2. The host checks each `NN.vid` again: a plain file (not a link), at most 300 MB, the container by its first bytes. It
   is moved to `footage\<origin>-<sha256 16 hex>.<mp4|mov|webm>`; the same video downloaded again is kept once.
3. The fresh folder is removed. Each kept video joins `footage_items` with `origin` 1688 / taobao, `page_url` and
   `use: true` (at most 200 items).

The reply is `{dir, project, added: [paths], failed: [{url, error}]}`.

**"Gắn vào SKU đang mở"** (Khám phá). Next to "Thêm vào Hàng đợi" in the result bar and next to "Tải về ngay" in the
large player. It is enabled while a project is open on the Bán hàng page; the button names that project. The video
downloads through Hàng đợi exactly as "Thêm vào Hàng đợi" does (a retry keeps the target). Once it has finished,
`product_footage_import(dir, path, "discover", pageUrl)` puts it in that project's `footage\`: the file keeps its name
(stem at most 120 characters; " (2)", " (3)"… when another file has it, reused when the same size is already there),
through a hard link where the volume allows, else a copy, so the queue keeps its own file. It joins `footage_items` with
origin `discover` and the Khám phá page as `page_url` (kept only when it is an https page of Douyin, Bilibili, Kuaishou,
Xinpianchang, YouTube, SkyPixel, 1688, Taobao or Tmall; empty otherwise). The reply is `{dir, project, path}`. When that project is open, the item appears on the Bán hàng page
without being saved again as an edit; a page that already shows 30 photos/clips refuses the import.

**Match gate.** Items from `discover`, `1688` and `taobao` are external: when the project has reference photos they
must pass "Kiểm định khớp mẫu" (or the user's own confirmation) before a render, as #1109 decided.

### #1113 — Âm thanh, màu Bản tin, nhãn CTA and Mẫu

**Off is the old render.** Each option is off by default. Off means the request carries nothing new, the spec gets
no `audio`, `look` or `cta`, and the FFmpeg command and the ASS subtitles are byte-identical to the ones before. That
is checked against six cases recorded from the code before #1113 (`tests/product/fixtures/before_1113.json`,
`tests/product/test_sound_look.py::BeforeTests`).

**Âm thanh** (step 6 of the Bán hàng page).
- "Tự giảm nhạc khi có giọng đọc" (`audio_options.auto_ducking`; shown only with music). The music is lowered under
  the narration with the documentary's sidechain (`render.DUCKING` = `docu/automix.py::SIDECHAIN`). The narration is
  the key. The music fades out over the last second (`afade`, `FADE_OUT_MS` 1000).
- "Tiếng gốc của clip" 0–30 % (`audio_options.clip_sfx_volume`) is the page's level for every clip. Each clip's
  "Tiếng" choice on its thumbnail (`footage_items[].sfx`, 0–0.3 or null for the page's level) overrides it. Photos
  have no sound. A clip with no sound track (ffprobe, `job.probe_has_sound`) stays silent. Each segment's sound is cut
  to exactly its frames (`apad` + `atrim` in samples at 48 kHz), silence (`anullsrc`) for photos and silent clips.
  The segments are joined in order (`[snd<n>]`, `concat`) and mixed under the voice and the music (`amix`,
  `normalize=0`).
- Request: `audio {ducking, clipVolumes}`, one level per visual sent. `product.rs` checks the levels (0–0.3, one per
  visual) and drops the key when ducking is off and no clip is heard (and for "Chỉ chữ"). Spec:
  `audio {ducking, clip_volumes}`.

**Màu mẫu Bản tin** (step 5, Bản tin only). "Màu nền" and "Màu chữ nổi" (`look_options.panel_color` /
`accent_color`, `#RRGGBB`) colour the panel, the strip and the product name. "Màu mặc định" restores `#0E7A3B` /
`#FFD400`, which send nothing. Contrast is the WCAG ratio, with `MIN_CONTRAST` 3.0:
- Name vs panel below 3: the name takes its outlined form, the outline black or white, whichever reads better on the
  accent.
- White captions vs panel below 3: the captions take their outlined form.

The page says so under the colours ("Màu chữ nổi và màu nền tương phản thấp (r:1): tên sản phẩm được thêm viền." /
"Phụ đề trắng trên màu nền tương phản thấp (r:1): phụ đề được thêm viền."), and the live preview draws the same
colours and outlines (`sound_look.ts::banTinPlaces` = `layout.ban_tin_places`). Request `look {panelColor,
accentColor}`; spec `look {panel_color, accent_color}`. The panel colour is the FFmpeg `color` source (`panel_color`
of `ffmpeg_argv`).

**Nhãn CTA** (step 5). "Nhãn CTA trên video" with its text (80 characters; turned on, it starts as "Link mua ở bình
luận") and its place:
- "Góc dưới khung hình, suốt video" (`bottom`): ASS layer 4, 44 px. It sits at the bottom right of the picture:
  (1040, 1160) in Bản tin, just above the panel, and (1040, 1400) in Toàn màn hình, above the captions. In Chỉ chữ it
  is centred at the bottom, at (540, 1840).
- "Giữa khung hình, 3 giây cuối" (`end`): 64 px, centred at (540, 600) in Bản tin (the middle of the picture),
  (540, 960) in Toàn màn hình and (540, 1440) in Chỉ chữ. It shows over the last 3 s (all along in a shorter video),
  fades in over 300 ms and grows from 80 % to 100 %.

The box is the Bản tin accent (gold otherwise) with black or white ink. The default text has no emoji, so the
render's font and the preview's draw the same thing. Stored as `cta_options {enabled, text, position}`. Request:
`cta {text, position}`, sent only when it is on and has text. `product.rs` collapses spaces and refuses an empty
text, more than 80 characters, a control character or another position. Spec: `cta {text, position}`.

**Mẫu** (Chỉnh sửa → Mẫu).
- "Ảnh và clip" lists the run's photos and clips. × removes one, ‹ › moves it, "Thêm ảnh/clip…" adds one (at most
  30).
- "Tối ưu hậu kỳ tự động" starts at the run's level, and the AI that looked at the footage is kept.
- "Tự giảm nhạc khi có giọng đọc", the Bản tin colours and the CTA label start as the run had them.

"Áp dụng mẫu" sends them again. Each clip keeps its sound, and each photo its "Che chữ", at its new place
(`sound_look.ts::rerenderOptions`). An added photo or clip is silent and not covered. A run made before #1113 is made
again exactly as it was.

### #1114 — Gói đăng bài (post package)

**Where.** A project's run gets `<project>\post_package\<run>\`, beside the run it is for. The folder holds:
- `tiktok.txt`, `facebook_reels.txt` and `youtube_shorts.txt`: "Tiêu đề A", "Tiêu đề B", "Mô tả" and "Hashtag";
- `pinned_comment.txt`: the SKU name, "Giá: <price>" and "Link mua: <affiliate_link>", exactly as `product.json`
  has them (a line is left out when its value is empty);
- `post_package.json`: the same for the app and MCP (`schema_version` 1, `run`, `created_at`, `source` `offline` or
  `ai`, `name`, `price`, `affiliate_link`, `platforms.{tiktok,facebook,youtube}.{label, file, titles[2], description,
  hashtags}`, `pinned_comment`, `warnings`).

`product.json` records it as `renders[].post_package` = `post_package/<run>`. The text files are UTF-8 with CRLF line
ends.

**When.** `engine/dubflow/product/post.py` writes it as the job's last step when the run made videos, before the
status says COMPLETED (`job.run(after=…)`), so the page always finds it. A package already there is kept, so a
re-render of one video keeps the user's AI version. A package that cannot be made (a banned word in the name) never
fails the run; the job's last stdout line carries `post_package {ok:false, code, message}`. On the page, under a
project run's results, "Gói đăng bài" shows the package with "Sao chép" per field, "Chép cả bài (tiêu đề A/B)",
"Bình luận ghim (pinned_comment.txt)", "Mở thư mục gói", "Tạo lại bản nhanh" and "Viết bằng AI". A run outside a
project shows none.

**Offline** (`post.offline`, nothing sent anywhere), from the project's name, price, features (at most 5) and
`target_audience`:
- Titles: "<name>: <first feature>" and "<name> giá <price> có đáng mua không?", cut to 80 (TikTok), 120 (Facebook
  Reels) or 70 (YouTube Shorts) characters.
- Descriptions:
  - TikTok: the first feature, the name and price, two more features and "Link mua ở bình luận ghim.".
  - Facebook Reels: name and price, ✔ features, "Phù hợp cho: …", "Link mua ở bình luận ghim." and a question.
  - YouTube Shorts: the same without the link line, ending "Theo dõi kênh để xem thêm sản phẩm hay mỗi ngày.".
- Hashtags: what the product is (the name up to its brand, size or model), its first two words and the whole name,
  then the platform's own: TikTok `#review #reviewsanpham #muasamonline #xuhuong` (4–8), Facebook Reels `#review
  #reviewsanpham #reels` (3–5), YouTube Shorts `#shorts #review #reviewsanpham` (3–5).
- The limits are `seo/platforms.ts::PLATFORM_RULES` (a test reads both).

**AI** ("Viết bằng AI", `post.ts::writePostDraft`):
- The page sends the run's project name, price, features and audience to the chosen provider with the user's own key.
  It never sends the affiliate link. `product_post_package` returns the product without the link.
- The draft goes to `product_post_package_make`, then to `python -m engine.dubflow.product.post --draft-stdin` (64 KB
  at most).
- The engine keeps two titles per platform and cuts to the limits. It drops hashtag-only lines from descriptions. A
  platform without two titles or a description is refused.
- The pinned comment is always the one the engine makes from `product.json`.

**Rules every package keeps** (`post.check`; refused with a code and the reason in Vietnamese):
- `LINK_IN_TEXT`: no web address in a title, description or hashtag. The link is only in the pinned comment, so
  Facebook Reels' description never has it.
- `SHORTS_CTA`: YouTube Shorts has no call to "the link below". Refused phrases:
  - "bấm/nhấn/ấn/click/chạm (vào) link/liên kết";
  - "link/liên kết xanh/ở dưới/bên dưới/phía dưới/dưới/trong/ở/tại";
  - "bình luận ghim", "dưới bình luận", "ở/trong/phần bình luận", "comment/cmt ghim", "link (in) bio".

  Links in Shorts descriptions and comments cannot be clicked. "liên kết Bluetooth" is fine.
- `BANNED_WORD`, whole words, lower case (`post.BANNED`):
  - an AI voice ("giọng AI", "lồng tiếng AI", "AI voice", "TTS", …);
  - a tool's name ("DubFlow", "ElevenLabs", "VieNeu", "CapCut", "ChatGPT", …);
  - a medical claim ("chữa bệnh", "điều trị", "đặc trị", "khỏi bệnh", "thay thế thuốc", "ung thư", "tiểu đường", …).

  Offline, a feature with one is left out with a warning. A name or price with one refuses the package.

A project without an affiliate link still gets its package. Its pinned comment has no link, and the warning says so.

**Disk.** `post_package` and `<run>` are plain folders, never a symlink or junction (`BAD_FOLDER`). A `.partial`
file left there is removed before writing, never written through. The run must be the project's plain `run-<12 hex>`
folder. On demand it must have finished with at least one video (`RUN_NOT_FINISHED`). The engine records the package
under the project lock.

### #1115 — MCP: renders into a project, mastering through the app, post package

**`create_product_video`** keeps every argument it had and gains seven optional ones. Each one left out (or off)
renders exactly as before:

| Argument | Rule |
| --- | --- |
| `product_project` | a `project_dir` from `list_product_projects` / `create_product_project`, opened only in an allowed DubFlow Output folder like the other project tools |
| `mastering_level` | `off` (default), `light`, `balanced` or `dynamic`; `strong` (the brief's name) is read as `dynamic`, as `product.json` does; nothing for `chi-chu` |
| `clean_footage_mode` | `off` (default), `cover` or `crop`; photos are not covered (`photos: []`); nothing for `chi-chu` |
| `auto_ducking` | boolean, default false; used only with `music` |
| `clip_sfx_volume` | 0–0.3, default 0; one level for every clip, photos stay silent |
| `cta_text` | at most 80 characters after spaces are collapsed, no control character; shown at the bottom (`bottom`) |
| `background_crop` | `{x, y}`, each 0–1; the centre when absent (before #1115 it was always the centre) |

**Into a project.** With `product_project`:

- The run is made in the project's folder; `output_root` is not used.
- It is recorded in `renders` as RUNNING by `mcp` when it starts. When the engine exits, `__main__._record_render`
  writes its final state (`project.py::record_render`, the same rules as the host's). The engine writes the post
  package (#1114) before the final status.
- **The match gate applies.** `project.py::blocked` mirrors `product_match::gate`: when the project has reference
  photos, a visual whose footage item came from `discover`, `1688`, `taobao` or `queue` must be MATCH or WARNING, or
  carry the user's override. Otherwise the call is refused before anything is written. The refusal names up to three
  such items and points to `verify_product_match`. A client can never confirm; only the user can, in the app.

**Mastering goes through the app.** The mastering planner may send keyframes to the user's vision AI, and the key
never leaves the app. So a level other than off renders nothing in the MCP process:

1. MCP writes an inbox request of kind `product_render`. It holds the page's request in the host's camelCase keys,
   limited to `inbox.rs::RENDER_KEYS` (18 keys: name, price, voiceId, variants, visuals, music, musicVolume,
   background, template, features, focus, speed, outputRoot, mastering, projectDir, cleanFootage, audio, cta). It
   returns `{request, state: WAITING_FOR_APP}`.
2. `inbox.rs::parse_render` accepts only those keys, at the top level only `schema_version`, `kind`, `id`,
   `created_at` and `request`, and a mastering of `light`, `balanced` or `dynamic`. So `cpuOnly`, `visionAi`,
   `matchConfirmed`, `look` and `reuseAudioFrom` can never come from a client.
3. The open app's inbox loop (`main.ts` → `productStudio.agentRender`) adds the app's own choices:
   - CPU only;
   - the Bán hàng page's AI provider;
   - for `cleanFootage`, the profile's cover style (Che).

   It then calls `product_render`, which checks the request exactly as it checks the page's, the match gate included.
4. The app answers STARTED with the run, or REJECTED with the host's message. On STARTED it shows "Agent đã gửi yêu
   cầu tạo video bán hàng. DubFlow đang tạo video bán hàng có tối ưu hậu kỳ (AI xem cảnh: <AI>)." and the run joins
   the page's list.
5. `get_product_video(request: <id>)` reports `request_state`: WAITING_FOR_APP, IN_APP, STARTED (merged with the run's
   progress), REJECTED or FAILED.

Without the app, `clean_footage_mode: cover` uses DubFlow's default cover style (edge stretch).

**`export_product_post_package(project_dir, run, draft?, remake?)`.**

- `run` is `run-<12 hex>`, or its absolute folder inside that project. Anything else is refused.
- **Plain call.** Without `draft` or `remake`, it returns the package written when the run finished. When there is
  none, it writes the offline one.
- **`remake`** writes DubFlow's offline package again.
- **`draft`** writes the client's own text, held to every rule of #1114. A refusal comes back as `CODE: reason`.
  - Shape: `{tiktok, facebook, youtube}`, each `{titles[2], description, hashtags ≤ 8}`.
  - The pinned comment is always DubFlow's, made from `product.json`.
- `draft` and `remake` together are refused.
- The run must have finished with at least one video.
- **Answer:** `{project_dir, run, folder, files (the five files), package}`. The project records it with
  `updated_by: "mcp"`.

**Activity labels.**

- "Xuất gói đăng bài của dự án sản phẩm <folder>".
- `create_product_video` adds " trong dự án <folder>" and " (hậu kỳ, qua app)".

**Count.** 73 tools:

- 67 before Product-First;
- four project tools (#1108);
- `verify_product_match` (#1109);
- `export_product_post_package`.

### #1133 — Quét danh sách trên trang and Kho ứng viên

**Entry.** Two buttons follow "Lưu sản phẩm vào dự án" on the Shopee, Shopee Affiliate, TikTok Shop and TikTok Creator
Center tabs:

- "Quét danh sách trên trang" reads every product card the open page shows into Kho ứng viên.
- "Kho ứng viên" hides the page and shows the store in its place.

The user searches, filters and scrolls the page themselves. DubFlow never does.

**Anti-ban rules, unchanged.**

- No initialization script, no hidden window, no Shopee/TikTok API call, no automatic click, scroll or request.
- `affiliate.rs::LIST_SCRIPT` is a fixed read-only script. It runs only from `affiliate_list_scan`, the button's
  command, and only when the page's address passes `readable()`: https, no port, user or password, on the Shopee or
  TikTok allowlist. The address is checked again before every run.
- The script contains none of `.click(`, `scrollBy`, `scrollTo`, `fetch(`, `XMLHttpRequest`, `sendBeacon`,
  `.submit(`, `dispatchEvent`, `setInputFiles`, `scrollIntoView`, `WebSocket`, `localStorage`, `document.cookie`,
  `.focus(`, `window.open`. Both `affiliate.test.mjs` and the Rust test check this.

**What the script reads.**

- **Links.** Every shown `a[href]` whose https link is a product page with an id:
  - Shopee: `…-i.<shop>.<item>`, `/product/<shop>/<item>`, or Shopee Affiliate's `/offer/product_offer/<item>`;
  - TikTok: a `/product/` or `/pdp/` path ending in a ≥ 6-digit id, or `product_id=` in the query.
- **The card.** For each product, the largest element up to 8 levels above its first link that holds no other
  product.
- **What it returns per card:**
  - the link;
  - a title from the link's `title` / `aria-label` or an `img alt` (at least 8 characters with a space);
  - the card's text lines (at most 24, 160 characters each);
  - its first https photo (`img`, else a `background-image`);
  - a shop-name element's text.

**Batches, so no card is dropped silently.**

- Each run reads cards `START..START+BATCH` and the page's total. The command runs again until every card is read.
- `BATCH` starts at 150 (`LIST_BATCH`). An answer over 8 MB (`MAX_LIST_BYTES`) is read again with half the batch,
  down to 10.
- A scan stops after 2000 runs (`MAX_LIST_RUNS`, 300 000 cards at full runs). Past that it keeps what it read, and
  `remaining` says how many cards are left.
- Cards whose link is not a product page of the allowlists are counted in `dropped`, not kept.

**Checking a card** (`affiliate_candidates.rs::read_card`, untrusted input).

- `product_url`: the link via `candidate_link`:
  - https on the Shopee / TikTok allowlist, host lower-cased;
  - query and fragment removed;
  - a TikTok link with its id only in the query keeps `?product_id=<id>` alone.
- `key`: `shopee:<item id>` (the three Shopee link forms of one item share it) or `tiktok_shop:<product id>`.
- `image_url`: only on `MEDIA_HOSTS` (the image CDN allowlist).
- Text: every line loses control and direction (bidi) characters, and white space is collapsed. Limits:

  | Field | Characters |
  | --- | --- |
  | title | 300 |
  | price | 60 |
  | rate | 40 |
  | amount | 60 |
  | sold | 60 |
  | rating | 20 |
  | shop | 120 |
  | line | 200, at most 40 lines |

  The app shows every value with `textContent` or input values, never HTML.
- Facts picked from the lines. A `₫` shown alone is joined to its number first.

  | Field | Rule |
  | --- | --- |
  | `commission_rate_text` / `commission_rate_pct` | The largest percentage, at most 100, in the value of a "Hoa hồng" / "Commission" label: on the label's line, or the next line when the label stands alone. "5% - 10%" keeps the range. |
  | `commission_amount_text` | The first money in the value of a commission or "Kiếm" / "Earn" label. "Tìm kiếm" is not "Kiếm". |
  | `price_text` / `price_vnd` | The first money on a line that is not a label's value, or before a label. Money is a number with `₫` before it, or `₫`, `đ`, `vnđ`, `vnd` or `đồng` after it. `.`/`,` group thousands by three, and a last group of one or two digits is the decimal part. `k`, `tr` and `triệu` multiply. A following range ("₫129.000 - ₫159.000") stays in the text; the value is its first number. A value above 10¹² đồng leaves `price_vnd` empty. |
  | `sold_text` | The part with "đã bán", "lượt bán" or "sold". |
  | `rating_text` | A rating 1.0–5.0 with one decimal ("4.9", "★4,8 (1.2K)", "4.9/5"), written with a dot. |
  | `title` | The link's title when it has at least 8 characters and a space, else the longest line with letters that is no price, sold count or rating. |

- Also stored:
  - `source_page_url`: the scanned page's address, with only its `keyword=` / `q=` query kept;
  - `scanned_at` / `first_seen_at`, in ms.

**The store.**

- **Location.** `<data root>\control\affiliate-candidates\candidates.jsonl`, one compact JSON object per line. The
  fields, in order:
  - `key`, `platform`, `title`;
  - `price_text`, `price_vnd`;
  - `commission_rate_text`, `commission_rate_pct`, `commission_amount_text`;
  - `sold_text`, `rating_text`, `shop_name`;
  - `product_url`, `image_url`, `source_page_url`;
  - `scanned_at`, `first_seen_at`;
  - `status`, `note_vi`, `project_dir`, `status_updated_at`, `status_by`.
- **No ceiling.** A scan appends the new products as `new`. Known keys are updated:
  - non-empty new values win;
  - price and commission rate are replaced as pairs;
  - a value the new reading lacks never erases a known one;
  - status, note and project folder stay.

  The status line reads "Đã quét thêm +X sản phẩm mới (cập nhật Y) · Tổng Z sản phẩm trong kho".
- **Writes.**
  - One writer at a time, under the exclusive lock file `.candidates.lock`. Created with `create_new`; a lock older
    than 10 s is stale; 250 tries 20 ms apart. The app and MCP both take it.
  - The whole file goes to a fresh `candidates.jsonl.partial`, created new after any old one is removed. It is
    synced, then moved over the old file.
- **Links.**
  - `control` and the folder must be plain folders, and the file a plain file. A symlink or junction is refused.
  - Reading checks every line again (`normalize`). A line that is not a product of the allowlists, longer than 64 KB,
    or not JSON is skipped and counted.
- **Never stored:** cookies, keys or tokens. A line's other fields (a pasted `cookie`, `api_key`, …) are dropped.
- **Parity.**
  - Rust `affiliate_candidates.rs` and Python `engine/dubflow/product/candidates.py` normalise, filter, sort and page
    alike.
  - The shared fixtures `tests/product/fixtures/candidates_in.jsonl`, `candidates_out.jsonl` and
    `candidates_queries.json` fail either side when they differ.

**The panel.**

- **Count line.** "N sản phẩm · đang hiện M", or "F/N sản phẩm khớp bộ lọc".
- **Filters:**
  - Nền tảng: Tất cả / Shopee / TikTok Shop;
  - Trạng thái: Tất cả / Mới / Đã chọn / Loại / Đã tạo dự án;
  - Hoa hồng từ (%);
  - Từ khóa: title, shop or note;
  - Sắp xếp: Mới quét trước / Hoa hồng cao trước / Giá cao trước.
- **Paging.** Pages of 50, with "Xem thêm".
- **Each row:**
  - the photo (no referrer, lazy), the title and one line of facts;
  - a status select (`affiliate_candidates_mark`, `status_by: "app"`);
  - "Mở trang sản phẩm": `affiliate_view_go` checks the link with `candidate_link` and moves the page there;
  - "Sao chép link".
- **"Xóa toàn bộ kho ứng viên".** Only that button in the app clears the store (`affiliate_candidates_clear`), after a
  confirmation. MCP has no tool that removes products.

**MCP: 75 tools.** Two tools are added. Their data root is `install.model_root.parent`, the app's data root.

- `list_affiliate_candidates` (read only).
  - **Filters:**
    - `platform` (all | shopee | tiktok_shop);
    - `status` (all | new | shortlisted | rejected | project_created);
    - `min_commission_pct` (0–100; known rates only);
    - `min_price_vnd` and `max_price_vnd` (known prices only);
    - `keyword` (≤ 100; title, shop or note).
  - **Order and page:**
    - `sort_by`: commission_desc | price_desc | scanned_desc. The default is scanned_desc. An unknown value sorts
      last. Ties go to the newest scan, then by key.
    - `offset` (default 0) and `limit` (default 50, 1–200).
  - **Returns:** `total_count`, `filtered_count`, `offset`, `limit`, `has_more`, `items[]` and `skipped`, plus a
    `next` hint when the store is empty.
  - **Unknown values.** Unlike the app's lenient query, an unknown value is refused, as is
    `min_price_vnd > max_price_vnd`.
- `mark_affiliate_candidate`. It writes a judgement and never deletes or adds a product.
  - **Arguments:**
    - `keys`: 1–200 keys;
    - `status`;
    - `note_vi`: optional, ≤ 500; `""` clears it;
    - `project_dir`: optional; `""` clears it. A folder must be a SKU project folder in an allowed DubFlow Output
      folder, checked like the project tools.
  - **Refusals.** An empty store, or no matching key, is refused.
  - **Returns:** `{updated, missing, items}`, with `status_by: "mcp"`.
- **Activity labels.**
  - "Xem kho ứng viên sản phẩm", with " (từ khóa “…”)";
  - "Đánh dấu N ứng viên là “Mới / Đã chọn / Loại / Đã tạo dự án”".

**Not verified on live pages.** Shopee and TikTok change their markup often, and the cards cannot be fetched in CI. The
card reading is tested on synthetic cards shaped like the four sites' lists:

- the Shopee search grid;
- Shopee Affiliate's offer list with commission;
- TikTok Shop and TikTok Creator Center product cards.

The live sites were not checked. A page whose cards keep the price or commission outside the link's card leaves those
fields empty. They are never guessed.

### #1137 — Kho ứng viên v2: one product per shop listing, Xtra, shop badges, the commission kept

**Keys, never the title.** `key` is renamed `candidate_key` (`affiliate_candidates.rs::candidate_key`):

- **Shopee:** `shopee:<item id>`. An item belongs to one shop and its id is unique on Shopee. So the shopee.vn page and
  the Shopee Affiliate offer of one item meet, and ten shops selling one model stay ten products.
  - `shop_id` and `item_id` are stored beside it (`link_ids`). `…-i.<shop>.<item>` and `/product/<shop>/<item>` show
    both.
  - `/offer/product_offer/<item>` shows the item only. A shop id an earlier link showed is kept.
- **TikTok Shop:** `tiktok_shop:<product id>`. `item_id` is the product id; `shop_id` is "" (the link does not show it).
- **No id:** a TikTok `/product/<…>` or `/pdp/<…>` page without a readable id gets `tiktok_shop:url:<host><path>`.
- **Grouping.** Products are never merged or de-duplicated by `title`. Grouping look-alikes is the playbook's cluster
  rule, applied by the client.

**Fields.** Each line now holds, in order:

- `candidate_key`, `platform`, `shop_id`, `item_id`, `title`;
- `price_text`, `price_vnd`;
- `commission_rate_text`, `commission_rate_pct`, `commission_amount_text`, `est_commission_vnd`, `is_xtra`;
- `shop_badge`, `sold_text`, `sold_count`, `rating_text`, `shop_name`;
- `product_url`, `image_url`, `source_page_url`;
- `scanned_at`, `first_seen_at`;
- `status`, `note_vi`, `project_dir`, `status_updated_at`, `status_by`.

The new ones:

| Field | Rule |
| --- | --- |
| `est_commission_vnd` | The card's commission amount, else `round(price_vnd × commission_rate_pct / 100)`, half away from zero on both sides. A line of 1.2.18 has none: it is computed when read. |
| `is_xtra` | A line or a picture's text says "HOA HỒNG XTRA" or "Xtra" (`xtra_in`). |
| `shop_badge` | `mall`, `preferred_plus` (Yêu thích+), `preferred` (Yêu thích) or `normal`. It comes from a line that is the badge alone, a line starting "Yêu thích+", or a picture's text. `LIST_SCRIPT` returns up to 12 `img[alt]` / `aria-label` / `title` texts of ≤ 40 characters per card as `badges`. A badge or Xtra line is never the title. |
| `sold_count` | The number `sold_text` says: "10k+" → 10 000, "1,2k" → 1 200. |

**Refreshing a known product** (`refresh`), on top of #1133's rules:

- A card that shows a commission (rate or amount) replaces `est_commission_vnd` and `is_xtra`. Otherwise the estimate is
  computed again from the known price and rate, unless the store holds an amount.
- `shop_badge` changes only to a badge the card shows; `normal` never erases one.
- `sold_count` follows `sold_text`.
- `product_url` keeps a Shopee Affiliate / TikTok Creator Center page once seen (`affiliate_page`). A later shopee.vn
  scan does not replace it.
- Status, note and project folder stay.
- A line of 1.2.18 has no `sold_count`, Xtra or badge until its product is scanned again.

**The panel.**

- **Filters added:**
  - "Loại shop": Tất cả / Shopee Mall / Yêu thích+ / Yêu thích / Shop thường;
  - "Chỉ HOA HỒNG XTRA".
- **Sắp xếp:** Hoa hồng/đơn cao trước (the default) / % hoa hồng cao trước / Bán chạy trước / Giá cao trước / Mới quét
  trước.
- **A row's facts**, for example "₫189.000 · Hoa hồng 12% (~₫22.680/đơn) · XTRA · Shopee Mall · Đã bán 1,2k · ★ 4.9 ·
  <shop> · Shopee".
- **"Mở trang"** (was "Mở trang sản phẩm") loads `product_url` in the current frame: the commission detail page once
  seen. When the row has a `project_dir`, its SKU project then opens in Bán hàng.

**Saving keeps what is known.** A shopee.vn page shows no commission. "Lưu sản phẩm vào dự án" now sets only what the
review holds:

- `model.ts::hubValues(page, fields, cleared)` writes each non-empty value of `HUB_PAGE_KEYS` (name, price, shop,
  commission, product link, affiliate link). It writes "" only for a field in `cleared`.
- `clearedFields(shown, now)` lists the fields the user emptied by hand in the review: shown non-empty, sent empty.
- So the commission rate, the affiliate link and the shop name are never overwritten with "" by a page that does not
  show them. The SKU code is not a field of the review and is never touched.
- Before the review the page reloads its project from disk (`refresh`), so a value MCP wrote is seen.

**READ_SCRIPT** (the product page read for the review) also returns:

- `rating` (1.0–5.0);
- `sold` (a text with a number, or the number on the line before "Đã bán");
- `estCommission`: the money within 2 lines after "Hoa hồng ước tính" / "Estimated commission".

The commission rate prefers the "Mạng xã hội" / "Social media" channel's % within 3 lines of that label, else the first
rate as before. The review note adds "Trang hiện: Hoa hồng X · ước tính Y/đơn · ★ R · <sold>.". `product_page` accepts
`/offer/product_offer/<id>`, the commission detail page.

**MCP: still 75 tools.**

- **`list_affiliate_candidates`:**
  - new filters `min_est_commission_vnd`, `shop_badge` (all | mall | preferred_plus | preferred | normal) and
    `is_xtra` (true or false; omitted for both);
  - `status` defaults to `new` (was all);
  - `sort_by` adds `est_commission_desc` (the default) and `sold_desc`. Unknown values sort last; ties go to the newest
    scan, then by key;
  - items carry the new fields.
- **`mark_affiliate_candidate`:**
  - `keys` is replaced by either `candidate_key` (one product, with `status` and optional `note_vi` / `project_dir`) or
    `updates`: 1–200 `{candidate_key, status, note_vi?, project_dir?}`. They apply in order, and a later one for the
    same product wins. Giving both is refused.
  - It still never adds, removes or changes a product.
- **Activity labels:** "Đánh dấu 1 ứng viên là “…”", or "Đánh dấu N ứng viên: 1 “Đã tạo dự án”, 2 “Loại”".
- **Instructions:** `server.py` says one item is one shop's listing, never merged by title.

**Playbook.** `docs/playbooks/tieu-chi-san-pham-affiliate.md` (Vietnamese) is meant to be loaded into a profile's note
with `update_profile_note`. It holds:

- the six niches and four hard bans;
- the 100-point score, mapped to the store's fields;
- the cluster rule with its `updates` call;
- the three-tier funnel with "Cách 3".

It notes that `clean_footage_mode` and `auto_ducking` are `create_product_video` arguments, not project fields, and that
the project's note field is `extra_notes`.

**Parity.** The shared fixtures were made again: 13 products, 7 skipped lines, 25 queries.

**Not verified on live pages.** As in #1133, Xtra and badge reading are tested on synthetic cards; live Shopee markup was
not checked. A badge shown only as a picture without text reads as `normal`.

### #1141 — Hiệu ứng phụ đề (kinetic subtitles)

**Classic is the old render.** `subtitle_options.style` defaults to `classic`. With every option at its default and no
`**mark**` in the script, the request carries no `subtitles`, the spec gets none, and the FFmpeg command and
`captions.ass` are byte-identical to before. `tests/product/test_subtitles.py` checks this against the six cases of
`tests/product/fixtures/before_1113.json`, both with no options and with `Options()` passed explicitly. No new model:
everything is ASS override tags timed from the narration.

**`**từ khóa**` marks.** A phrase between two `**` is highlighted on screen in every style. The marks are stripped
(`subtitles.unmarked`) before VieNeu reads the script and before `captions-N.srt`, `script-N.txt`, the narration
sidecar and the narration reuse key. So a script that only gains or loses marks, or another style, colour, place or
size, reuses the narration (`model.ts::keepsVoice` compares unmarked text). A last `**` left open is not a mark. A run
of marked words stays in one chunk (up to `MAX_MARKED_RUN` 3 words).

**The five styles** (`subtitles.py::LOOKS`; sizes are the ASS font size at `font_scale` 1, Arial Bold):

| Style | Page label | Words a line | Size | Outline / shadow | Animation |
| --- | --- | --- | --- | --- | --- |
| `classic` | Cổ điển | as before (up to 2 lines) | as before | as before | none |
| `karaoke_pop` | Nảy sáng từng chữ | 3–5 | 84 | 6 / 3 | the spoken word turns `highlight_color` over 40 ms and grows to 112 % over 60 ms, back to 100 % by 130 ms; every word has its own fixed `\pos`, so nothing shifts |
| `word_box` | Khung nổi từng chữ | 3–5 | 80 | 5 / 2 | a rounded box in `highlight_color` (1.15 × size high, 0.20 em padding) under the spoken word; it moves and resizes from the word before over 90 ms; the word on it turns black or white, whichever reads better on the box (`layout.ink`), and drops its outline |
| `pop_chunk` | Bật nảy từng cụm | 3–5 | 86 | 6 / 4 | each chunk: `\fscx85\fscy85\t(0,90,\fscx108\fscy108)\t(90,160,\fscx100\fscy100)` |
| `slide_fade` | Trượt mượt | 4–6 | 72 | 3 / 2 | each chunk slides up 22 px over 200 ms (`\move`) with `\fad(90,40)` |

The outline is black or white against `text_color` (`layout.ink`), and the shadow is black at alpha `&H50&`.

**Timing.** VieNeu gives no word timestamps, so:
- `voiced_spans` measures each sentence on the narration WAV (10 ms RMS frames; a frame is voiced at ≥ max(10 % of
  the sentence's loudest, 60)). It cuts the silence at the sentence's ends, keeping 20 ms before and 40 ms after. A
  sentence that cannot be measured keeps its whole span.
- Each word's share of its sentence is its syllables plus the pause after its punctuation (`PAUSES`, e.g. "," 0.55,
  "." 0.8). Numbers count as read in Vietnamese ("189" = "một trăm tám mươi chín", 7; "50%" = 4), and other words by
  their vowel groups.
- A chunk shows from its first word until 400 ms after its last word (`HOLD_MS`), or until the next chunk starts if
  that is sooner.

**Chunks** (`chunks`, the cheapest split by `chunk_cost`):
- **Limits.** A chunk has at most the style's word count, and is at most one line of `SAFE_WIDTH` 880 px at its size.
  Widths come from Arial Bold advance widths (`ADVANCE`, horned ơ ư measured with libass).
- **Kept together.** A number is never apart from its unit (`UNITS`: "5 lít", "189 nghìn", "50 phần trăm"…).
- **Cost.** The fewest chunks, as even as the style's middle count, preferring breaks after a clause's end (`, ; : — …`).
  A single word alone in a chunk is the costliest. On a tie the last chunk is the shorter.

**Keywords** (`emphasize_keywords`, default on). In each chunk, numbers with their units are coloured in
`highlight_color`, at most 40 % of the chunk's words (floor). A number whose unit would go over is coloured alone. Marked
words are coloured whatever this says.

**Place** (`kinetic_y`, the line's middle; side margins 100 px):
- **Bản tin:** in the panel between the name and the price, y 1530.
- **Toàn màn hình**, by `position`: `auto` / `lower` 1600 (above the price box), `center` 1180, `upper` 430.
- **Chỉ chữ:** under the price box, y 1590.

Classic captions keep their place; on Toàn màn hình `center` and `upper` centre them on 1180 / 430. Classic captions
take `text_color`, `font_scale` and the marks' `highlight_color` too. On Bản tin a text colour below 3:1 against the
panel takes the outlined caption, its outline black or white against the text. Under the controls the page warns
(`subtitleNotes`, Bản tin only):
- "Màu chữ phụ đề và màu nền Bản tin tương phản thấp (r:1): …" when `text_color` is below 3:1 against the panel;
- "Màu tô sáng và màu nền Bản tin tương phản thấp (r:1): từ được tô sáng sẽ khó thấy." when `highlight_color` is,
  and something is highlighted (a dynamic style or `emphasize_keywords`).

**Diacritics.** `RenderTests` renders the four dynamic styles with FFmpeg + libass at the largest size (1.3). The text
is "Đệ nhất sự lựa chọn, dẫn đầu ổn định. Ưu đãi Ở ĐÂY: giảm 150 nghìn!" on Toàn màn hình `lower`. The test reads
back a frame of each chunk and checks that:
- the ink is there;
- the marks above and below are not cut;
- the line stays within the 100 px margins (40 px allowed for the outline and a pop).

**Schema.** `product.json` gets `subtitle_options {style, text_color, highlight_color, position, font_scale,
emphasize_keywords}`, read by `project.py::normalize`, `product_project.rs::subtitle_options` and
`subtitles.ts::normalizeSubtitleOptions`. The three agree on the shared fixtures `tests/product/fixtures/
subtitle_options.json` and `project_{full,messy}_{in,out}.json`.
- Defaults: `classic`, `#FFFFFF`, `#FFD400`, `auto`, 1.0, true.
- An unknown style or position, or a colour that is not `#RRGGBB`, falls back to its default.
- A scale is clamped to 0.85–1.3 and rounded to 2 decimals.
- An old product.json without the key reads as the defaults.
- `update_in` merges it key by key.

Chunking and keyword parity (Python and TS) is held by `subtitle_chunks.json`.

**Request and spec.**
- Request: `subtitles {style, textColor, highlightColor, position, fontScale, emphasizeKeywords}`.
- `product.rs::subtitle_options` refuses an unknown value ("Tùy chọn phụ đề không hợp lệ"), rounds the scale, and
  sends nothing for the classic default.
- Spec: `subtitles {style, text_color, highlight_color, position, font_scale, emphasize_keywords}`. `job.py` reads it
  strictly (`subtitles.from_spec`).
- `inbox.rs` and `match.ts` add `subtitles` to `RENDER_KEYS`.

**The page.** Bán hàng step 5 (Mẫu video) has "Hiệu ứng phụ đề":
- the five styles as cards, each with a sample and its Vietnamese description;
- "Màu chữ", "Màu tô sáng", "Vị trí" (Toàn màn hình only) and "Cỡ chữ" (85 / 100 / 115 / 130 %), and "Mặc định";
- "Tự động tô màu con số & từ khóa";
- the `**giảm 50%**` note.

It autosaves with the page (800 ms). The live preview plays the style on the selected script:
- `subtitles.ts::kineticFrame` is the same chunks, times, places and colours as the engine;
- CSS keyframes play the engine's animation times;
- `prefers-reduced-motion` turns the animation off.

Chỉnh sửa → Mẫu has the same controls (`template_view.ts`). "Áp dụng mẫu" sends them with `reuseAudioFrom`, so
changing only the subtitles never reads the script again.

**MCP: still 75 tools.**
- `create_product_video` gains `subtitle_style`, `subtitle_text_color`, `subtitle_highlight_color`,
  `subtitle_position`, `subtitle_font_scale` (0.85–1.3) and `emphasize_keywords`.
  - Each one left out takes the `product_project`'s `subtitle_options`, else its default.
  - A wrong value starts nothing.
  - With `mastering_level` the request to the app carries them in the camelCase form above.
- `update_product_project` / `create_product_project` accept `subtitle_options`, key by key.

### #1168 — Selling polish: price at the end, 9:16 safe area, captions on white, smoother clip sound

**Old renders stay the same.** Every new option is off by default:
- `price_display: "always"`, no `safe_area`, no `subtitle_options.backdrop`.
- With them off, the ASS and the FFmpeg commands are byte for byte the ones of before. `before_1113.json` and the
  #1141 cases still pass unchanged.
- A project or spec written before #1168 reads as off.

New projects start with `look_options.safe_area` and `subtitle_options.backdrop` on:
- the page's new form;
- `project.py::create_in` (MCP `create_product_project`), unless the caller sets them.

**Hiển thị giá** (`look_options.price_display`, spec `price_display`, request `priceDisplay`):
- `always`: the price box all along, as before.
- `ending`: the price box over the last 6 s, or the last quarter when the video is under 24 s (`layout.price_start`).
  It fades in over 150 ms. Chỉ chữ keeps its own pop-in.
- `hidden`: no price box.

The page's hint: choose "Chỉ cuối video" for products from 500K, so the price does not put viewers off in the first
seconds.

**Vùng an toàn 9:16** (Toàn màn hình only; `look_options.safe_area`, spec `safe_area`, request `safeArea`).
`layout.safe_places(price, cta_bottom)` stacks the bottom group:
- The lowest box ends 400 px above the bottom (`SAFE_BOTTOM`), clear of the platforms' name, description and cart bar.
- The order is the classic captions on top, the price under them, then the bottom CTA label, 16 px apart with no
  overlap. What the video does not show leaves no gap.
- Every box is centred at x 520 and wraps at 850 px, so it stays more than 110 px clear of the right-hand like,
  comment and share column.
- The CTA over the end moves into the same column, at (520, 960).
- The dynamic styles' lower third sits in a band just above the classic caption's box (`kinetic_bottom`).
- The upper and centre positions are unchanged.

The preview draws the same stacks (`layout.json` → `safe.stacks`). Its "Vùng che TikTok/Reels/Shorts" switch shades
the covered parts: the bottom 400 px, the right 120 px from y 560 to 1520, and the top 130 px. The switch is a view
aid only and is not saved.

**Captions on white** (`subtitle_options.backdrop`, MCP `subtitle_backdrop`, request `subtitles.backdrop`):
- "Nền tối mờ sau chữ" draws a rounded black box at 56 % (ASS alpha `&H70&`) behind each dynamic chunk, on layer 0
  under the words (`subtitles.backdrop_box`). The classic captions ignore it; Toàn màn hình's classic caption already
  has its box.
- On the page and in Mẫu, picking a dynamic style on Toàn màn hình turns it on; it can be turned off.
- In the safe area the dynamic styles also get an outline and a shadow 2 px thicker, with a darker shadow.
- With the safe area or the backdrop, the tails are tight:
  - slide_fade's fade-out is at most 30 ms;
  - a sentence's last chunk ends at the next cut of the picture (`render.cuts`) instead of lingering into the next
    shot.

**Clip sound** (any slice with `clip_sfx_volume` > 0):
- Each heard slice fades in and out over 80 ms, or a third of a shorter slice (`afade` by samples).
- The heard clips together are ducked under the narration (`sidechaincompress`, keyed by the voice) and then limited
  (`alimiter` at 0.25).
- With no heard clip, none of this is in the graph, so the command is the one of before.

**No flash slices** (`render.tidy`, run before the cleaner):
- A slice shorter than 0.8 s joins the slice before it (the first one joins the next one).
- A clip whose slice runs past its end starts earlier when it is long enough.
- Otherwise, when its last loop would be under 0.8 s, the clip is slowed to fill the slice: `setpts`, with `atempo` for
  its sound.
- Plans that need none of this are unchanged. Old specs whose plan had such a slice now render the tidied timeline.

**Sync.**
- `product_project.rs`, `project.py` and `project.ts` read and write `look_options.{price_display, safe_area}` and
  `subtitle_options.backdrop`, held to `tests/product/fixtures/project_{full,messy}_{in,out}.json` and
  `subtitle_options.json`.
- `update_product_project` merges `look_options` key by key.
- `product.rs` adds `priceDisplay`, `safeArea` and `subtitles.backdrop`, each sent on to the spec only away from its
  old default.
- `inbox.rs` and `match.ts` add `priceDisplay` and `safeArea` to `RENDER_KEYS`.
- Mẫu (`template_view.ts`) edits all three and keeps `reuseAudioFrom`, so changing them never reads the script again.
- MCP `create_product_video` gains `price_display`, `safe_area` and `subtitle_backdrop`. Each one left out takes the
  `product_project`'s value, else the old default. With `mastering_level` the request to the app carries them.
- The tool count stays the same.

Tests: `tests/product/test_polish.py` covers each part, including a real FFmpeg + libass render over a white frame. In
that render the price is absent early and present at the end, the bottom 380 px and the right 110 px stay white, and
the backdrop darkens the caption band.

### #1303 — An agent opens and scans Nguồn sản phẩm through the open app (amendment)

**What changed.** Until #1303 only the user filled Kho ứng viên: they opened a page, scrolled it and pressed "Quét danh
sách trên trang". The owner approved a limited upgrade on 2026-12-13: an agent may ask the open app to open a page and to
scan what is already on screen. Scrolling stays with the user. The anti-ban rules of #1111 and #1133 are otherwise
unchanged.

**An agent may (MCP, through the app's inbox, the narrate / credits pattern):**

- `open_affiliate_source`: open Bán hàng → Nguồn sản phẩm if it is closed and load one page there, shown and once, as if
  the user had pasted the link into the address box. The page is either:
  - `url`: an https page on the Shopee / Shopee Affiliate / TikTok Shop / TikTok Creator Center allowlist (`hub_page`
    and `readable` together, `affiliate.rs::agent_page`, `affiliate_source.py::agent_page`). A product page loses its
    tracking words, as in the address box. Never a short affiliate link (opening the user's own link would count as a
    click on it). Never 1688 / Taobao, whose photo search stays the user's.
  - `site` (`shopee`, `shopee_affiliate`, `tiktok_shop`, `tiktok_creator`): that tab's start page, or with `keyword`
    Shopee's own public search page `https://shopee.vn/search?keyword=…`. The other sites have no fixed public search
    address, so a keyword there is refused; the user searches on the page.
- `scan_affiliate_page`: run the button's own command (`affiliate_list_scan`, with `agent: true`) on the page shown.
  - It is the same fixed read-only `LIST_SCRIPT`, checked against `readable()` before every run.
  - It writes Kho ứng viên exactly as the button does (writer "app").
  - It returns the page URL, the platform, the counts (read, added, updated, skipped off the allowlist, remaining, store
    total) and the keys added. At most 200 keys; the rest are counted, so the answer stays under 16 KiB.
  - The app refuses the request in Vietnamese when the dialog is closed, a review or Kho ứng viên covers the page, or the
    tab is 1688 / Taobao. The message tells the user to open the page and scroll.
- `get_affiliate_source_state` (read only): whether the dialog is open, whether the page is shown, its address and
  platform, whether a scan may read it, and the last scan.
  - The last scan is `control\affiliate-candidates\last-scan.json`, written by `affiliate_list_scan` for the button and
    for agents: time, `by` (`user` / `agent`), page, counts.
  - The MCP server reads it even while the app is closed. When `app.json` says the app is not looking at its inbox, no
    question is left there; one the app does not answer within 10 s is taken back.

**An agent may not, and the code offers no way to:**

- scroll, page through results, click, type, submit or focus anything on a Shopee / TikTok page;
- run a loop of keywords or pages, or reopen a page on a timer (each open is one request, for one page);
- open a hidden or off-screen window or webview, or add a script to the page;
- call a Shopee or TikTok API, fetch a page, or read cookies, storage or a password field;
- touch a captcha or a login (the user logs in on the page);
- open a short affiliate link, 1688 / Taobao, or any page off the allowlist;
- clear Kho ứng viên (only the user, from the dialog, after confirming).

**How it holds together.**

- **Inbox.** `inbox.rs` takes `affiliate_open` (`url`), `affiliate_scan` and `affiliate_state` (no other field).
  - Each carries `expires_at_s`. The MCP server sets 10 minutes; the app accepts at most 15 minutes ahead.
  - A request taken after its deadline is refused (`expired`). A late one is never run, so a page is never opened or
    scanned long after the agent asked.
  - `parse_affiliate` checks the URL with `agent_page` again; the frontend checks it a third time (`agentPageSite`).
- **Who answers.** The frontend answers through `inbox_report` (`ANSWERED`, `REJECTED` or `FAILED`).
  - An open shows Bán hàng first, unless a video is being edited.
  - The dialog's status line and the app's notice say that the agent opened or scanned the page.
- **Waiting.** A request the app does not take answers `WAITING_FOR_APP` with `appseen`'s open / stuck / closed reading.
  The agent asks again with `request`. A request still waiting past its deadline is withdrawn (`EXPIRED`).
- **The flow** (playbook `tieu-chi-san-pham-affiliate.md`):
  1. The agent opens a page.
  2. The user scrolls it (and logs in when needed).
  3. The agent scans, then scores with `list_affiliate_candidates` / `mark_affiliate_candidate`.

Tests:
- `tests/docu/test_mcp_affiliate_source.py`: schemas, the allowlist, the request shape, WAITING_FOR_APP / stuck /
  closed, answers, refusals, expiry and the state.
- `inbox.rs`: request parsing, the allowlist and the deadline.
- `affiliate.rs`: `agent_page`, `view_state` and the last-scan record.
- `affiliate_candidates.rs`: the new keys.
- `affiliate.test.mjs`: the frontend's parsing and answer, and that the agent's path uses the button's scan and never
  scrolls, clicks or fetches.
