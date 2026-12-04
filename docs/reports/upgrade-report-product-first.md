# Báo cáo nâng cấp DubFlow: luồng bán hàng Product-First

Epic #1116, 8 issue lá #1108–#1115; báo cáo này thuộc issue #1126. Tài liệu kỹ thuật gốc: [ADR-0065](../adr/ADR-0065-product-first-sku-projects.md). Mô tả chức năng cho người dùng: `mo-ta-chuc-nang-kham-pha-mcp-ban-hang.md`, nằm ngoài repo, mục B3–B7 và C1–C10.

> **Trạng thái:** toàn bộ 8 PR đã gộp vào `main` (`256f92d7`). **Chưa phát hành** bản nào: theo câu trả lời Q1, chỉ phát hành khi chủ dự án duyệt báo cáo này.
>
> **Cập nhật sau rà soát (#1128):** câu trả lời AI sai mẫu hoặc có `confidence` ngoài 0–100 giờ là ERROR (cổng chặn), không còn là WARNING. Kết quả đọc lại từ cache giữ nguyên thang 0–1000. Sau #1128, `tests/product` có 170 test (thêm 4), tất cả OK. Xem mục 5.4 và 5.5.
>
> **Cách đọc:** mục nào chưa chạy được trên trang thật, tài khoản thật hoặc khóa AI thật đều ghi **CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT**, kèm cách tự kiểm tra. Mọi con số trong báo cáo lấy từ code trên `main`, không phải từ kế hoạch.

---

## 1. Tóm tắt thay đổi & Git Diff Overview

### 1.1. Nhánh, PR và commit trên `main`

Mỗi issue lá là một nhánh, một PR, gộp kiểu squash theo đúng thứ tự PR1 → PR8. Mỗi PR có file claim `.claims/issue-<n>-….md`.

| PR | Issue | Nhánh | PR GitHub | Commit trên `main` | Nội dung |
|---|---|---|---|---|---|
| PR1 | #1108 | `agent/issue-1108-product-first-sku-projects` | #1117 | `a607731e` | Dự án SKU (`product.json`), tự lưu, mở lại; 4 công cụ MCP dự án |
| PR2 | #1109 | `agent/issue-1109-product-first-match-gate` | #1118 | `26cc9166` | Ảnh mẫu SKU, "Kiểm định khớp mẫu" bằng AI Vision, cổng chặn trước khi dựng; `verify_product_match` |
| PR3 | #1110 | `agent/issue-1110-product-first-clean-footage` | #1119 | `0ba7cfc9` | "Làm sạch hình": che chữ & logo, hoặc cắt khung sạch |
| PR4 | #1111 | `agent/issue-1111-product-first-affiliate-hub` | #1120 | `8faca945` | "Nguồn sản phẩm…" (Shopee / TikTok Shop), đọc trang khi bấm, tải ảnh mẫu, "Dán link Affiliate từ Clipboard" |
| PR5 | #1112 | `agent/issue-1112-product-first-source-search` | #1122 | `3d8754ef` | Tab 1688 / Taobao, "Tìm nguồn gốc bằng ảnh", "Lấy từ khóa & video từ trang", "Gắn vào SKU đang mở" |
| PR6 | #1113 | `agent/issue-1113-product-first-sound-look` | #1123 | `4815d11e` | Tự giảm nhạc, tiếng gốc clip, màu Bản tin có kiểm tra tương phản, nhãn CTA, sửa ảnh/clip trong thẻ Mẫu |
| PR7 | #1114 | `agent/issue-1114-product-first-post-package` | #1124 | `5ce56fa5` | "Gói đăng bài" + `pinned_comment.txt` |
| PR8 | #1115 | `agent/issue-1115-product-first-mcp` | #1125 | `256f92d7` | MCP: `create_product_video` mở rộng, `export_product_post_package`, hậu kỳ qua app; tài liệu |

**PR #1121 bị đóng, không gộp.** Đây là bản đầu của PR5. Nó bị tạm dừng theo luật "mỗi coder một PR mở", rồi được thay bằng #1122: cùng nhánh, rebase lên `main` sau khi PR4 gộp.

**Các commit trong nhánh PR8 trước khi squash:**

- `ae658c2a`: MCP product projects, mastering via the app inbox, post package tool
- `8ce7208b`: docs, claim, inbox test fix and the app's cover style for agent renders
- `72a33955`: `mastering_level` accepts `strong` as `dynamic` (Mạnh)
- `d6c275b3`: claim tested on main after PR7
- `df8239d0`: the gate test on Windows paths runs on every lane; the end-to-end one is Windows-only

`df8239d0` sửa một test chỉ chạy đúng trên Windows. Lần chạy đầu của lane `integration` (Linux) báo lỗi vì `product.json` chỉ giữ đường dẫn Windows. Chi tiết ở mục 6.

### 1.2. Thống kê diff

Diff từ `0c1dc4ba` (main trước PR1) tới `256f92d7`: **78 file, +13 541 / −134 dòng**. Có 47 file mới và 31 file sửa.

### 1.3. Danh sách file và vai trò

**Ứng dụng: phần host Rust** (`apps/desktop/src-tauri/src/`)

| File | Loại | Vai trò |
|---|---|---|
| `product_project.rs` | mới | Đọc, ghi và chuẩn hóa `product.json` (schema 1). Kiểm tra thư mục dự án (không symlink/junction). Khóa `.product.lock`, so-sánh-rồi-ghi theo `revision`. Ghi lịch sử dựng. Chứa danh sách tên miền: `SHOPEE_HOSTS`, `TIKTOK_HOSTS`, `SOURCE_HOSTS`, `MEDIA_HOSTS` |
| `product_match.rs` | mới | Ảnh mẫu: thêm/xóa, kiểm tra byte đầu, ≤20 MB, 1–20 000 px. Chạy tiến trình kiểm định với khóa chỉ trong biến môi trường. Cổng `gate` trước khi dựng. Xác nhận thủ công (`product_match_override`) |
| `affiliate.rs` | mới | Cửa sổ "Nguồn sản phẩm…" (webview con, 6 tab). `READ_SCRIPT` / `SOURCE_SCRIPT` chỉ đọc, chạy khi người dùng bấm. `parse_read` / `parse_source` làm sạch dữ liệu. Đọc clipboard |
| `product_footage.rs` | mới | Tải video giới thiệu 1688/Taobao (`VIDEO_HOSTS`), nhập video Khám phá vào `footage\` ("Gắn vào SKU đang mở"), mở thư mục `reference\` |
| `product_post.rs` | mới | Đọc gói đăng bài; tạo bản nhanh hoặc bản AI qua engine |
| `product.rs` | sửa | `product_render` nhận `projectDir`, `matchConfirmed`, `cleanFootage`, `audio`, `look`, `cta`. Kiểm tra lại từng tùy chọn. Tắt thì spec không đổi |
| `inbox.rs` | sửa | Hộp thư nhận thêm `product_match` và `product_render`. `product_render` chỉ cho 18 khóa `RENDER_KEYS` |
| `main.rs` | sửa | Đăng ký module và lệnh mới |
| `Cargo.toml` | sửa | Thêm feature `windows-sys` cho clipboard (`Win32_System_DataExchange`, `Win32_System_Memory`) |

**Ứng dụng: giao diện** (`apps/desktop/src/`, `index.html`, `styles.css`)

| File | Loại | Vai trò |
|---|---|---|
| `features/product/project.ts` | mới | Mô hình dự án phía trang: tự lưu 800 ms, gộp khi agent vừa lưu, chuyển giữa trang và `product.json` |
| `features/product/match.ts` | mới | Nhãn kiểm định, cổng hỏi xác nhận, đọc yêu cầu `product_match` / `product_render` từ hộp thư |
| `features/product/clean.ts` | mới | Lựa chọn "Làm sạch hình" và yêu cầu `cleanFootage` |
| `features/product/sound_look.ts` | mới | Âm thanh, màu Bản tin và độ tương phản WCAG, nhãn CTA, tùy chọn khi dựng lại từ Mẫu |
| `features/product/post.ts`, `post_view.ts` | mới | Khung "Gói đăng bài": đọc, sao chép, "Viết bằng AI" (không gửi link) |
| `features/affiliate/model.ts`, `view.ts` | mới | Hộp "Nguồn sản phẩm…", bảng duyệt dữ liệu đọc được, nút Clipboard |
| `features/product/view.ts` | sửa | Trang Bán hàng: thẻ "Dự án sản phẩm", ảnh mẫu, kiểm định, các tùy chọn mới, agent dựng qua app |
| `features/product/model.ts`, `layout.ts`, `layout.json`, `preview.ts` | sửa | Trường mới, vị trí CTA, xem trước đúng màu và viền |
| `features/discovery/view.ts` | sửa | Nút "Gắn vào SKU đang mở" |
| `features/edit/template_view.ts` | sửa | Thẻ Mẫu: ảnh/clip, hậu kỳ, giảm nhạc, màu, CTA |
| `features/agent/model.ts` | sửa | Chấm hoạt động của agent cho công cụ mới |
| `main.ts` | sửa | Vòng hộp thư xử lý `product_match` / `product_render` |
| `shell/preview_invoke.ts` | sửa | Giả lập host cho bản xem trước trên trình duyệt (chỉ dùng giá trị thử) |
| `index.html`, `styles.css` | sửa | Giao diện mới |
| `package.json` | sửa | Thêm 6 file test JS vào `npm test` |

**Engine Python** (`engine/dubflow/`)

| File | Loại | Vai trò |
|---|---|---|
| `product/project.py` | mới | Bản chuẩn hóa `product.json` phía Python (giống hệt Rust, cùng fixture). Dùng cho MCP và engine. Có `record_render`, `record_package`, `blocked` (cổng khớp mẫu) |
| `product/match.py` | mới | Kiểm định khớp mẫu: trích khung, gọi AI Vision, `verdict`, cache, dừng khi lỗi khóa/hạn mức |
| `product/clean.py` | mới | Dò chữ (PP-OCRv4) và dựng bộ lọc che / cắt khung sạch cho từng đoạn |
| `product/images.py` | mới | Tải ảnh và video từ CDN được phép: không cookie, không referrer, kiểm tra byte đầu, giới hạn dung lượng và thời gian |
| `product/post.py` | mới | Gói đăng bài: bản nhanh offline, kiểm tra bản AI, luật từ cấm / link / CTA Shorts |
| `product/job.py`, `render.py`, `layout.py`, `__main__.py` | sửa | Dựng có làm sạch, âm thanh, màu, CTA. Ghi gói đăng bài trước COMPLETED. Ghi trạng thái cuối vào dự án |
| `docu/clean.py` | sửa | `base_rect` / `crop_pixels` nhận tỉ lệ đích (9:16, 1080×1200). Bộ lọc có tiền tố nhãn. Không truyền gì thì giữ nguyên như cũ |
| `media/adapter.py` | sửa | Hỗ trợ làm sạch hình cho Bán hàng |
| `mcp/studio.py` | sửa | 6 công cụ mới. `create_product_video` thêm 7 tham số. Hậu kỳ đi qua hộp thư |
| `mcp/server.py`, `mcp/activity.py` | sửa | Đăng ký công cụ, lời dặn agent, nhãn hoạt động tiếng Việt |

**Test, CI và tài liệu**

| File | Vai trò |
|---|---|
| `tests/product/test_project.py`, `test_match.py`, `test_clean.py`, `test_images.py`, `test_sound_look.py`, `test_post.py`, `test_product.py` | Test engine Bán hàng |
| `tests/product/fixtures/project_{full,messy}_{in,out}.json` | Fixture dùng chung: Rust, Python và TS phải ra cùng kết quả |
| `tests/product/fixtures/before_1113.json` | Lệnh FFmpeg và ASS ghi từ code trước #1113, để chứng minh "tắt = y như cũ" |
| `tests/product/fixtures/post_package.json` | Gói đăng bài mẫu, dùng cho cả test Python và JS |
| `tests/docu/test_mcp_product_projects.py`, `test_mcp_product_first.py`, `test_mcp.py` | Test MCP. `test_mcp.py` giữ đúng 73 công cụ |
| `apps/desktop/test/product_project`, `product_match`, `product_clean`, `affiliate`, `product_sound_look`, `product_post` `.test.mjs` | Test giao diện |
| `scripts/ci/component_registry.json` | Khai báo đường dẫn mới cho lane CI |
| `docs/adr/ADR-0065-product-first-sku-projects.md` (mới), `ADR-0041-…` (sửa), `README.md` (sửa) | Tài liệu |
| `.claims/issue-1108…1115-*.md` | Claim của từng PR |

---

## 2. Kiến trúc dữ liệu & Luồng hoạt động mới

### 2.1. Schema `product.json` (schema_version 1)

Rust (`product_project.rs::normalize`) và Python (`project.py::normalize`) áp cùng luật và được giữ bằng cùng fixture.

**Luật chung:**

- Chữ bị bỏ ký tự điều khiển (trừ xuống dòng/tab ở chỗ ghi rõ), cắt khoảng trắng hai đầu, cắt theo giới hạn.
- Số bị kẹp vào khoảng cho phép và làm tròn 3 chữ số. Giá trị lạ về mặc định.
- **Trường lạ bị bỏ**, nên khóa, cookie hay token gửi nhầm không bao giờ được lưu.
- Từ chối duy nhất: link ngoài danh sách tên miền.

| Trường | Kiểu / giới hạn |
|---|---|
| `schema_version` | 1. File phiên bản khác bị từ chối ("hãy cập nhật DubFlow") |
| `id` | `sku-` + 12 hex |
| `revision`, `created_at`, `updated_at` | số nguyên do bên ghi đặt (ms) |
| `updated_by` | `app` \| `mcp` |
| `sku_id` | 64 ký tự |
| `source_platform` | `shopee` \| `tiktok_shop` \| `manual` |
| `product_url` | https trên Shopee / TikTok / 1688 / Taobao / Tmall, hoặc "" |
| `affiliate_link` | https trên Shopee / TikTok, hoặc "" |
| `shop_name` / `commission_rate` / `price` / `name` | 120 / 20 / 60 / 120 ký tự |
| `features` | ≤ 8 mục × 200 ký tự |
| `target_audience` / `extra_notes` / `source_text` | 200 / 500 / 12 000 ký tự (2 trường sau giữ xuống dòng) |
| `reference_images[]` | ≤ 10 × `{file: "reference/<tên>.<jpg/jpeg/png/webp/bmp>", sha256, from_url (CDN), w, h ≤ 20000}` |
| `source_keywords_zh[]` | ≤ 10 × 100 ký tự |
| `footage_items[]` | ≤ 200 × `{id "f-"+8 hex, path (tuyệt đối, không . / ..), kind photo\|clip, origin local\|discover\|1688\|taobao\|queue, page_url, use, order, sfx 0–0.3\|null, clean, match{status UNCHECKED\|MATCH\|WARNING\|MISMATCH\|ERROR\|SKIPPED, reason_vi 300, confidence 0–1000, override, checked_at, cache_key}}` |
| `scripts[]` | ≤ 10 × `{text 3000, use}` |
| `voice_id`, `speed` 1.0–1.3, `template` `ban-tin`\|`toan-man-hinh`\|`chi-chu` | |
| `background` (64 hex \| null), `background_focus {x,y}` 0–1 | |
| `music` (đường dẫn tuyệt đối MP3/M4A/AAC/WAV/OGG/FLAC \| null), `music_volume` 0–1 (mặc định 0.15) | |
| `mastering_level` | `off`\|`light`\|`balanced`\|`dynamic` (`strong` đọc thành `dynamic`) |
| `clean_footage_mode` | `off`\|`cover`\|`crop` |
| `audio_options` | `{auto_ducking, clip_sfx_volume 0–0.3}` |
| `look_options` | `{panel_color "#0E7A3B", accent_color "#FFD400"}` |
| `cta_options` | `{enabled, text ≤80, position bottom\|end}` |
| `renders[]` | ≤ 200 × `{run, created_at, variants ≤5, state, post_package}`. Chỉ host/engine ghi |

**Trường chỉ host ghi**, client (trang hay MCP) gửi gì cũng bị bỏ:

- `reference_images`;
- `footage_items[].match`. File mới luôn bắt đầu ở UNCHECKED;
- `renders`.

Ví dụ đầy đủ: `tests/product/fixtures/project_full_out.json`.

### 2.2. Thư mục đầu ra mới

```
<Thư mục kết quả của hồ sơ, hoặc Videos>\DubFlow Output\
└── Ban hang - <tên, 40 ký tự> [<SKU, ≤12 chữ/số; không có thì 8 hex của id>]\
    ├── product.json              dự án (≤ 2 MiB, ghi qua .partial rồi thay)
    ├── .product.lock             chỉ có khi đang ghi (chiếm lại sau 10 s)
    ├── reference\<sha16>.<fmt>   ảnh mẫu SKU (≤10)
    ├── footage\                  video 1688/Taobao (<origin>-<sha16>.mp4|mov|webm) và Khám phá
    ├── .match\                   request.json, status.json, cancel, nhật ký, cache kiểm định
    ├── .clean\                   cache dò chữ theo nội dung file
    ├── .reference-fetch\, .footage-fetch\   thư mục tạm khi tải (xóa sau khi xong)
    ├── run-<12 hex>\             mỗi lần tạo, bố cục như trước (video-N.mp4, script-N.txt, captions-N.srt, .dubflow-work\)
    └── post_package\run-<12 hex>\  tiktok.txt, facebook_reels.txt, youtube_shorts.txt, pinned_comment.txt, post_package.json
```

Lần tạo không thuộc dự án vẫn nằm ở `…\DubFlow Output\Ban hang - <tên>\run-…` như trước.

### 2.3. Luồng dữ liệu

```
[Shopee / Shopee Affiliate / TikTok Shop / TikTok Creator Center]   (trang thật trong DubFlow, người dùng tự đăng nhập)
   │ bấm "Lưu sản phẩm vào dự án" → READ_SCRIPT đọc DOM đang hiện → parse_read (allowlist, làm sạch, cắt độ dài)
   │ bấm "Dán link Affiliate từ Clipboard" → link https Shopee/TikTok đầu tiên
   ▼
[Bảng duyệt] người dùng sửa → "Lưu vào dự án"
   │  → product.json (tên, giá, mô tả, shop, hoa hồng, link)
   │  → images.py tải ≤10 ảnh đã tick từ CDN được phép → reference\
   ▼
[1688 / Taobao]  "Tìm nguồn gốc bằng ảnh": mở 1688 + thư mục reference\; người dùng tự bấm nút máy ảnh của trang
   │ bấm "Lấy từ khóa & video từ trang" → SOURCE_SCRIPT → parse_source
   │  → source_keywords_zh (≤10)  → "Tìm trên Khám phá" (từ khóa + 空镜 / 无字幕 / 4K 超清)
   │  → ≤5 video giới thiệu (alicdn / cloud.video.taobao) → footage\ (origin 1688 / taobao)
   ▼
[Khám phá]  "Gắn vào SKU đang mở" → tải qua Hàng đợi → footage\ (origin discover)
   ▼
[Kiểm định SKU]  "Kiểm định khớp mẫu" → match.py: khung hình + ≤4 ảnh mẫu → AI Vision của người dùng
   │  → MATCH / WARNING / MISMATCH (+ lý do tiếng Việt, độ tin cậy) → footage_items[].match; MISMATCH bị bỏ tick
   ▼
[Dựng video]  "Tạo video" → cổng: clip nguồn ngoài phải MATCH/WARNING hoặc "Tôi đã tự kiểm tra khớp mẫu, vẫn dựng"
   │  → product_render (projectDir) → engine: tối ưu hậu kỳ, làm sạch hình, âm thanh, màu, CTA → run-…\video-N.mp4
   ▼
[Gói đăng bài]  engine ghi post_package\run-…\ trước khi báo COMPLETED; "Viết bằng AI" (không gửi link)
   → TikTok / Facebook Reels / YouTube Shorts + pinned_comment.txt (link affiliate)

MCP (agent): list/get/create/update_product_project, verify_product_match (qua app), create_product_video
(product_project, hậu kỳ qua app), export_product_post_package — cùng product.json, cùng luật.
```

---

## 3. Bảng đối chiếu Tính năng (UI — Engine — MCP — Tài liệu)

Ký hiệu:

- ✅ có và khớp nhau;
- ➖ không áp dụng (lý do ghi bên cạnh);
- ⚠️ làm khác hoặc chưa đủ so với yêu cầu (lý do ghi bên cạnh).

"Docs" gồm ADR-0065, file mô tả chức năng và README.

**Chống lệch.** Các giới hạn dùng chung được test giữ khớp giữa các phía:

- fixture `product.json` dùng chung cho Rust, Python và TS;
- danh sách tên miền, video và CDN;
- `PLATFORM_RULES`;
- `RENDER_KEYS` giữa `inbox.rs` và `match.ts`;
- khóa yêu cầu MCP phải thuộc `inbox.rs`;
- hệ số tương phản và lời cảnh báo màu.

| # | Yêu cầu | UI | Engine / host | MCP | Docs | Ghi chú |
|---|---|---|---|---|---|---|
| **P0** 1.1 | Dự án SKU bền vững, đủ trường yêu cầu, tự lưu, mở lại khi khởi động | ✅ | ✅ | ✅ 4 công cụ | ✅ | `audio_options`, `cta_options`, `look_options`, `clean_footage_mode` có từ schema 1 |
| 1.1 | `renders[]` để làm biến thể A/B | ✅ | ✅ | ✅ (đọc) | ✅ | Chỉ host/engine ghi |
| **P0** 1.2 | Cổng khớp mẫu: khung đại diện + ảnh SKU → AI Vision → MATCH/WARNING/MISMATCH + lý do tiếng Việt | ✅ | ✅ | ✅ `verify_product_match` | ✅ | |
| 1.2 | MISMATCH mặc định bỏ tick, ghi đè thủ công có xác nhận | ✅ | ✅ | ✅ (agent không ghi đè được) | ✅ | |
| 1.2 | Cache theo hash clip + hash ảnh SKU | ➖ | ✅ | ➖ | ✅ | Khóa cache gồm cả prompt, nhà cung cấp, model |
| 1.2 | Điều chỉnh 1: 3 khung (≤15 s) / 5 khung (>15 s) | ➖ | ✅ | ➖ | ✅ | |
| 1.2 | Dùng lại khung của Tối ưu hậu kỳ / khung giữa cảnh | ➖ | ⚠️ | ➖ | ✅ | **Chưa làm.** Luôn dùng tỉ lệ cố định; trang Bán hàng chưa có dữ liệu phân tích cảnh cho footage |
| 1.2 | Điều chỉnh 2: "Tôi đã tự kiểm tra khớp mẫu, vẫn dựng" | ✅ | ✅ (`matchConfirmed`) | ➖ chỉ người dùng | ✅ | |
| **P0** 1.3 | Làm sạch chữ/logo: Tắt / Tự động che chữ & logo / Cắt khung sạch | ✅ | ✅ | ✅ `clean_footage_mode` | ✅ | Ảnh chỉ che khi tick "Che chữ" (MCP: không che ảnh) |
| **P0/P1** 2.1 | Affiliate Hub: Shopee VN, Shopee Affiliate, TikTok Shop, TikTok Creator Center trong trình duyệt nhúng, giữ đăng nhập | ✅ | ✅ | ➖ | ✅ | MCP không đọc trang (đúng luật an toàn). Agent ghi link bằng `create/update_product_project` |
| 2.1 | "Lưu sản phẩm vào dự án": đọc DOM đang hiện khi bấm, tạo SKU, tải ảnh gốc | ✅ | ✅ | ➖ | ✅ | |
| 2.1 | Fallback: báo trường không đọc được, cho sửa tay | ✅ | ✅ (`missing`) | ➖ | ✅ | |
| 2.1 | Điều chỉnh 3: "Dán link Affiliate từ Clipboard" (allowlist) | ✅ | ✅ | ➖ | ✅ | |
| **P0/P1** 2.2 | "Tìm nguồn gốc bằng ảnh" mở 1688/Taobao, hỗ trợ tải ảnh SKU lên | ✅ | ✅ | ➖ | ✅ | Theo Q3, người dùng tự bấm nút máy ảnh. App mở sẵn `reference\` và cho kéo-thả |
| 2.2 | "Lấy từ khóa & video từ trang" → `source_keywords_zh` → tìm footage kèm 空镜 / 无字幕 / 4K 超清 | ✅ | ✅ | ✅ (`source_keywords_zh` sửa được qua `update_product_project`) | ✅ | ⚠️ "Tìm trên Khám phá" chạy ở Khám phá (Tất cả nguồn: Bilibili/YouTube/SkyPixel). Douyin/Kuaishou/Xinpianchang cần chọn tab đó |
| 2.2 | Video giới thiệu gắn vào kho clip của SKU | ✅ | ✅ | ✅ (`footage_items` qua `update_product_project`) | ✅ | |
| 2.2 | Khám phá: "Gắn vào SKU đang mở" | ✅ | ✅ | ➖ | ✅ | Agent dùng `download_video` + `update_product_project` |
| **P1/P2** 3.1 | Auto-ducking + fade-out 1 giây cuối | ✅ | ✅ | ✅ `auto_ducking` | ✅ | Dùng sidechain của Phim tài liệu: nhạc giảm khi có giọng, lên lại ở khoảng nghỉ |
| 3.1 | Tiếng gốc clip 0–30%, mặc định tắt, toàn cục hoặc từng clip | ✅ | ✅ | ✅ `clip_sfx_volume` (chỉ toàn cục) | ✅ | |
| 3.1 | Màu nền / màu chữ nổi của Bản tin | ✅ | ✅ | ⚠️ không có | ✅ | Yêu cầu 3.3 không liệt kê tham số màu cho MCP |
| 3.1 | Điều chỉnh 4: tương phản + xem trước đúng | ✅ | ✅ | ➖ | ✅ | Ngưỡng WCAG 3:1, tự thêm viền |
| 3.1 | Nhãn CTA góc dưới / cuối video, tự nhập | ✅ | ✅ | ✅ `cta_text` (chỉ góc dưới) | ✅ | ⚠️ Không có bật/tắt theo nền tảng (một video dùng chung). Chữ mặc định không có 👇 (font dựng và font xem trước vẽ emoji khác nhau) |
| 3.1 | Thẻ Mẫu: thay/thêm/xóa/sắp xếp ảnh-clip | ✅ | ✅ | ➖ | ✅ | |
| **P1/P2** 3.2 | Gói đăng bài: tiêu đề A/B, mô tả, hashtag cho Reels / Shorts / TikTok | ✅ | ✅ | ✅ `export_product_post_package` | ✅ | |
| 3.2 | `pinned_comment.txt`: đúng link, tên SKU, giá | ✅ | ✅ | ✅ | ✅ | |
| 3.2 | Không từ cấm / giọng AI / công dụng y tế | ✅ | ✅ | ✅ | ✅ | Danh sách hữu hạn (mục 7) |
| 3.2 | Điều chỉnh 5: Reels không có link trong mô tả; Shorts không có CTA "link dưới bình luận" | ✅ | ✅ | ✅ | ✅ | |
| **P1/P2** 3.3 | 6 công cụ MCP mới | ➖ | ✅ | ✅ | ✅ | 67 → 73 |
| 3.3 | `create_product_video` giữ tham số cũ, thêm `product_project`, `mastering_level`, `clean_footage_mode`, `auto_ducking`, `clip_sfx_volume`, `cta_text`, `background_crop` | ✅ (app nhận yêu cầu hậu kỳ) | ✅ | ✅ | ✅ | `mastering_level` nhận `off/light/balanced/dynamic`; `strong` = `dynamic` |
| 3.3 | Nhật ký hoạt động tiếng Việt cho mọi công cụ ghi | ✅ | ➖ | ✅ | ✅ | |

---

## 4. Kiểm toán An toàn & Chống khóa tài khoản

### 4.1. Không có request ẩn hay scraping ngầm tới Shopee / TikTok

- **Trang thật, người dùng tự làm.** "Nguồn sản phẩm…" mở trang thật trong một webview con (`affiliate.rs`), dùng chung hồ sơ trình duyệt của app.
  - Không thêm initialization script.
  - Không có cửa sổ ẩn: trang đóng cùng hộp thoại.
  - Link mở cửa sổ mới được nạp ngay trong trang.
  - DubFlow không gọi API Shopee/TikTok nào và không tự bấm, cuộn hay gửi request.
  - "Quay lại" chỉ chạy `history.back()` khi người dùng bấm.
- **Đọc DOM chỉ khi bấm nút**, bằng hai script cố định:
  - `READ_SCRIPT` khi bấm "Lưu sản phẩm vào dự án";
  - `SOURCE_SCRIPT` khi bấm "Lấy từ khóa & video từ trang".
  - Chỉ chạy khi địa chỉ trang là https trên danh sách cho phép, không cổng, không user/password.
  - Hai script chỉ đọc. Test JS (`affiliate.test.mjs`) kiểm tra cả hai không chứa `.click(`, `scrollBy`, `scrollTo`, `fetch(`, `XMLHttpRequest`, `sendBeacon`, `.submit(`, `dispatchEvent` hay `setInputFiles`.
- **Request mạng duy nhất DubFlow tự gửi** là tải ảnh/video đã tick, sau khi người dùng bấm "Lưu vào dự án" (`images.py`):
  - chỉ tới máy chủ ảnh/video được phép (`MEDIA_HOSTS`, `VIDEO_HOSTS`), không tới trang hay API của Shopee/TikTok;
  - không cookie, không referrer, chỉ https;
  - chuyển hướng chỉ trong danh sách (tối đa 3);
  - tối đa 10 ảnh mỗi lần (20 MB, 20 s mỗi ảnh) hoặc 5 video (300 MB, 120 s mỗi video).
- **Đăng nhập:** người dùng tự đăng nhập bằng mật khẩu hoặc QR ngay trên trang (Q5). DubFlow không đọc ô mật khẩu.

> CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT: hành vi của Shopee/TikTok khi người dùng mở trang trong WebView2 của DubFlow (cảnh báo bảo mật, captcha, đăng xuất). Cách kiểm tra: bước 2–3 ở mục 8.

### 4.2. Allowlist tên miền và làm sạch dữ liệu DOM

**Kiểm tra link** ở cả ba phía (Rust, Python, TS):

- phải là `https://`, rồi tên máy chỉ gồm chữ ASCII, số, dấu chấm, gạch ngang;
- không user/password/cổng, không mã hóa phần trăm, không địa chỉ IP;
- không khoảng trắng, ký tự điều khiển hay `\`;
- tối đa 2048 byte;
- `*.x` là tên miền con của `x`, không phải chính `x`.

**Danh sách** đúng như câu trả lời Q6 (chi tiết ở ADR-0065):

- Shopee: shopee.vn, *.shopee.vn, s.shopee.vn, shope.ee, shp.ee, vn.shp.ee, coll.shopee.vn, affiliate.shopee.vn, shopee.com.vn.
- TikTok: *.tiktok.com, vt/vm.tiktok.com, shop.tiktok.com, seller-vn.tiktok.com, affiliate.tiktok.com, affiliate-vn.tiktok.com.
- CDN ảnh: *.susercontent.com, cf.shopee.vn, *.tiktokcdn.com, *.tiktokcdn-us.com, *.tiktokcdn-eu.com, *.ibyteimg.com, *.ttwstatic.com, *.alicdn.com, cloud.video.taobao.com.
- Video 1688/Taobao: *.alicdn.com, cloud.video.taobao.com.
- Trang nguồn: 1688.com, taobao.com, tmall.com và tên miền con.

**Làm sạch dữ liệu đọc từ trang** (`parse_read`, `parse_source`):

- Trả lời tối đa 1 MB.
- Bỏ ký tự điều khiển và ký tự đảo chiều (bidi).
- Cắt độ dài: tên 120, giá 60, shop 120, hoa hồng 20, mô tả 8000.
- Tiêu đề tiếng Trung phải có ≥3 chữ CJK.
- Ảnh: ≤20, phải thuộc CDN được phép. Video: ≤5. Link affiliate rút gọn: ≤5.

**Chống XSS:** mọi chữ hiển thị bằng `textContent` hoặc giá trị ô nhập, không bao giờ bằng HTML.

**Ghi file:**

- Ảnh tải về được host kiểm tra lại byte đầu, kích thước 1–20 000 px và ≤20 MB.
- Video phải là MP4/MOV (hộp `ftyp`) hoặc WebM (EBML), nên playlist HLS hay trang HTML bị từ chối.

### 4.3. Khóa API không lọt vào `product.json` hay MCP

- **Nơi giữ khóa.** Khóa nằm trong Windows Credential Manager, chỉ host Rust đọc (`ai_keys.rs`).
- **Khi chạy tiến trình kiểm định** (`match.py`) hay dựng có hậu kỳ (`product/__main__.py`):
  - khóa chỉ nằm trong biến môi trường `DUBFLOW_AI_KEY` của tiến trình đó;
  - tiến trình xóa biến này ngay khi khởi động (`os.environ.pop`);
  - khóa không bao giờ được ghi ra file.
- **`product.json`** bỏ mọi trường lạ khi chuẩn hóa. Không có trường nào chứa khóa.
- **Mã MCP** (`engine/dubflow/mcp/`) không có chỗ nào đọc Credential Manager hay `DUBFLOW_AI_KEY`.
  - Hai việc cần AI là kiểm định và dựng có hậu kỳ. Cả hai đi qua hộp thư: app tự thêm nhà cung cấp và khóa.
  - `inbox.rs::parse_render` từ chối `visionAi`, `cpuOnly`, `matchConfirmed`, `look`, `reuseAudioFrom` nếu đến từ agent.
  - Test `test_mastering_goes_through_the_app_inbox_and_never_carries_a_key` đặt một khóa giả vào môi trường rồi kiểm tra file yêu cầu không chứa nó.
- **"Viết bằng AI"** của gói đăng bài gửi tên, giá, điểm nổi bật, đối tượng bằng khóa của người dùng từ app, **không gửi link affiliate**. `product_post_package` trả sản phẩm cho trang mà không kèm link.

### 4.4. Chống symlink / junction trên toàn bộ đường dẫn mới

| Đường dẫn | Kiểm tra |
|---|---|
| Thư mục dự án | Phải tên `Ban hang - …`, nằm ngay trong `DubFlow Output`. Cả hai là thư mục thường, phân giải đúng vị trí đó. Agent chỉ mở được trong thư mục DubFlow Output đã biết |
| `product.json` | File thường ≤2 MiB, ghi qua `.partial` |
| `reference\`, `footage\`, `.match\`, `.clean\`, `post_package\`, `post_package\<run>\` | Phải là thư mục thường; là link thì bị từ chối (`BAD_FOLDER`…). `.partial` có sẵn bị xóa trước khi ghi, không bao giờ ghi xuyên qua |
| Ảnh mẫu / ảnh-clip người dùng chọn | File thật, không lối tắt, không nằm trong thư mục là symlink/junction |
| Thư mục tạm khi tải | Tạo mới dưới `.reference-fetch\` / `.footage-fetch\`, kiểm tra lại từng file, xóa sau khi xong |
| `run` của gói đăng bài | Phải là thư mục `run-<12 hex>` thường của chính dự án |
| Âm nhạc / ảnh nền / thư mục kết quả | Như trước: đường dẫn tuyệt đối, không lối tắt |

---

## 5. Cổng kiểm định khớp SKU & Làm sạch hình

### 5.1. Prompt gửi AI Vision (`match-v1`, `engine/dubflow/product/match.py::SYSTEM`)

> Bạn kiểm tra footage cho video bán hàng. Các ảnh MẪU là đúng sản phẩm (SKU) người bán đang bán. Các KHUNG là ảnh hoặc khung hình lấy từ một clip/ảnh tìm được trên mạng. Hãy so sánh sản phẩm chính trong các KHUNG với ảnh MẪU: kiểu dáng, màu sắc, chi tiết chính (nút bấm, tay cầm, logo, họa tiết, chữ in trên thân), phụ kiện đi kèm.
> - MATCH: rõ ràng là đúng sản phẩm này (cùng kiểu dáng, cùng màu/phiên bản).
> - WARNING: có thể đúng nhưng chưa chắc (góc quay khó, mờ, sản phẩm nhỏ hoặc bị che, khác nhẹ phiên bản/màu), hoặc không thấy rõ sản phẩm.
> - MISMATCH: là sản phẩm khác, hoặc khác rõ kiểu dáng, màu hay phiên bản.
> reason_vi: 1–2 câu tiếng Việt có dấu đầy đủ, nêu điểm giống hoặc khác cụ thể. confidence: số nguyên từ 0 đến 100 (100 = chắc chắn). differences: các điểm khác, mỗi mục {kind, detail}; kind là color (màu), version (phiên bản), angle (góc quay che mất chi tiết), other_product (sản phẩm khác), missing (không thấy sản phẩm) hoặc other. Không đoán: không thấy rõ thì chọn WARNING.

**Dạng trả lời bắt buộc** (JSON schema): `{status: MATCH|WARNING|MISMATCH, reason_vi, confidence (số nguyên), differences: [{kind, detail}]}`.

**AI dùng:** nhà cung cấp đang chọn ở trang Bán hàng. Gói cài đặt có sẵn (preset) không đọc được ảnh thì bị từ chối.

### 5.2. Cách trích khung hình

- **Ảnh:** gửi chính ảnh, cạnh dài ≤768 px.
- **Clip ≤15 giây:** 3 khung ở 20/50/80% độ dài. **Clip >15 giây:** 5 khung ở 10/30/50/70/90%. Mỗi khung là JPEG, cạnh dài ≤512 px, trích bằng FFmpeg.
- **Ảnh mẫu:** tối đa 4 ảnh đầu, cạnh dài ≤768 px.
- **Mỗi mục một câu hỏi.** Chỉ một kiểm định chạy cùng lúc cho mỗi dự án. "Dừng" dừng sau mục đang hỏi; mục đã xong giữ kết quả.
- Khung giữa cảnh (scene analysis) **chưa làm**, xem mục 3.

### 5.3. Ước lượng chi phí token mỗi clip

> **CHƯA ĐO THẬT** (CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT). Các con số dưới đây tính theo công thức tính token ảnh mà các nhà cung cấp công bố, chưa đo bằng khóa thật. Cách đo: chạy "Kiểm định khớp mẫu" với 1 clip rồi xem số token đầu vào/đầu ra trong trang quản lý của nhà cung cấp.

Giả định mỗi lời gọi gồm:

- khoảng 600–800 token chữ (lời dặn, schema, nhãn ảnh);
- khung 512×288 (16:9) hoặc 288×512 (9:16);
- ảnh mẫu tới 768×768.

| Nhà cung cấp (cách tính ảnh) | Clip ≤15 s (3 khung + 4 mẫu) | Clip >15 s (5 khung + 4 mẫu) | Đầu ra |
|---|---|---|---|
| Claude (≈ rộng × cao / 750 token mỗi ảnh) | ≈ 3 × 197 + 4 × 786 + 700 ≈ **4 400** | ≈ 5 × 197 + 4 × 786 + 700 ≈ **4 800** | ≈ 100–300 |
| Gemini (≈ 258 token mỗi ô 768 px) | ≈ 7 × 258 + 700 ≈ **2 500** | ≈ 9 × 258 + 700 ≈ **3 000** | ≈ 100–300 |
| OpenAI chi tiết cao (85 + 170 mỗi ô 512 px) | ≈ 3 × 255 + 4 × 765 + 700 ≈ **4 500** | ≈ 5 × 255 + 4 × 765 + 700 ≈ **5 000** | ≈ 100–300 |

Mỗi clip là một lần gọi. Cache làm lần kiểm định lại tốn 0 token, nếu không đổi file, ảnh mẫu, prompt, nhà cung cấp hay model.

### 5.4. Cơ chế cache

- **Khóa cache** = sha256 của: nội dung file (sha256 các byte), bộ ảnh mẫu (theo nội dung), `match-v1`, nhà cung cấp, model.
- **Lưu tại** `<dự án>\.match\<khóa>.json`. Cùng clip, cùng ảnh mẫu thì không hỏi lại.
- **Thang điểm:** AI trả `confidence` 0–100, lưu ×10 thành 0–1000 (85 thành 850/1000; 0,85 hiểu là 85). Kết quả đọc lại từ cache giữ nguyên giá trị 0–1000. Trước #1128, kết quả từ cache bị nhân 10 lần nữa và hiện 1000/1000.
- Câu trả lời sai mẫu (ERROR) **không được lưu cache**, nên lần kiểm định sau hỏi lại AI.
- File bị thay ở cùng đường dẫn thì có khóa mới và được hỏi lại.
- Thêm hoặc xóa ảnh mẫu đưa mọi mục về UNCHECKED, kèm "Ảnh mẫu SKU đã đổi; hãy kiểm định lại.". Xác nhận thủ công của người dùng (`override`) được giữ.

### 5.5. Khi AI lỗi hoặc không chắc chắn

| Trường hợp | Xử lý |
|---|---|
| Trả lời sai dạng (thiếu trường, sai `status`, lý do rỗng, không có số, hoặc số ngoài 0–100 như 300) | **ERROR** (từ #1128; trước đó là WARNING và lọt qua cổng), độ tin cậy 0: "AI trả lời không đúng mẫu nên chưa kiểm định được; hãy kiểm định lại hoặc tự xác nhận khớp mẫu." Không lưu cache. Cổng chặn như clip chưa kiểm định |
| `confidence` < 500/1000 với MATCH hoặc MISMATCH | Thành WARNING: "AI chưa chắc chắn (N/1000): …". Không bao giờ là MATCH |
| Một mục không đọc được (file hỏng, FFmpeg lỗi) hoặc AI lỗi riêng mục đó | Mục đó là ERROR, kiểm định chạy tiếp |
| Lỗi KEY / BALANCE / QUOTA / MODEL / REFUSED | Dừng cả lượt (`status.json` có `error_code`). KEY thêm "Hãy nhập lại khóa API trong trang Bán hàng." |
| AI lỗi, hết hạn mức, hoặc SKU không có ảnh gốc | Người dùng vẫn dựng được bằng "Tôi đã tự kiểm tra khớp mẫu, vẫn dựng" (ghi `override: true` cho từng mục). File của chính người dùng (`local`) không bị chặn |
| Cổng | Chặn clip nguồn ngoài (`discover`, `1688`, `taobao`, `queue`) chưa MATCH/WARNING khi dự án có ảnh mẫu, kể cả ERROR do trả lời sai mẫu. Agent không xác nhận thay được |

> CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT: chất lượng phân loại của AI thật trên clip Douyin/1688 thật. Test tự động và bản xem trước dùng câu trả lời giả. Cách kiểm tra: bước 6 ở mục 8.

### 5.6. Làm sạch hình

**Dò chữ:**

- Dùng bộ dò chữ của DubFlow (PP-OCRv4, hồ sơ `production-ocr-det-v1`), như khung "clean" của Phim tài liệu.
- Quét mỗi clip được dùng, và mỗi ảnh đã tick "Che chữ": 2 lần/giây ở 960 px.
- Kết quả được cache theo nội dung file trong `.clean\` của dự án.
- Mỗi đoạn chỉ tính chữ xuất hiện trong khoảng nó đọc (±0,5 s), cộng các dấu kiểu logo (chữ có trong ≥12% mẫu).

**Che** ("Tự động che chữ & logo"):

- Hộp chữ được nới 1,2% và gộp, tối đa 48 hình chữ nhật.
- Che suốt đoạn bằng kiểu "Che" của hồ sơ (mặc định kéo giãn viền).

**Cắt khung sạch:**

- Chọn khung ít phóng nhất theo tỉ lệ vùng hình: 1080×1920 (Toàn màn hình) hoặc 1080×1200 (Bản tin).
- Khung phải tránh chữ, logo và viền đen, phóng tối đa 1,3 lần so với cắt giữa.
- Đoạn không có khung như vậy thì được che, và trạng thái video báo số đoạn đó.

**Khi không có bộ dò chữ trong bản cài:** video vẫn được dựng như cũ, kèm cảnh báo.

**Tắt = y như cũ:** lệnh FFmpeg giống từng byte so với trước (`test_clean.py::OffTests`).

> Đã chạy FFmpeg thật trên media tổng hợp: một dải chữ trắng được che đen và bị cắt bỏ. CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT với clip Douyin/Kuaishou thật có giá nhân dân tệ và logo nền tảng. Cách kiểm tra: bước 9 ở mục 8.

---

## 6. Kết quả chạy Test tự động

Chạy trên Windows 11, Python 3.12, Node (`--experimental-strip-types`), cùng commit `df8239d0` (cây thư mục trùng hoàn toàn với `main` `256f92d7` sau khi gộp).

| Lệnh | Kết quả |
|---|---|
| `python -B -X utf8 -m unittest discover -s tests/product -t . -p "test_*.py"` (đúng lệnh CI) | **166 test, OK** |
| `python -B -X utf8 -m unittest discover -s tests/docu -p "test_*.py"` (đúng lệnh CI) | **378 test, OK** (lần chạy cuối). Một lần chạy trước đó trên cùng commit có 1 fail ở `test_tier2.SoundscapeTests.test_real_room_tone_levels`: file tiếng nền FFmpeg dài 13,2 s thay vì 25 s. Chạy riêng 3 lần và chạy lại cả bộ đều qua. Module `soundscape` không bị Product-First đụng tới. Xem mục 7 |
| Trong đó các test MCP: `test_mcp`, `test_mcp_studio`, `test_mcp_product_projects`, `test_mcp_output_folder`, `test_mcp_product_first` | 59 OK. `test_mcp.py` giữ đúng 73 công cụ và các schema cũ. `test_mcp_product_first.py` có 12 test mới |
| Toàn bộ test Python từ thư mục gốc: `PYTHONPATH=. python -B -X utf8 -m unittest discover -s tests -t . -p "test_*.py"` | **2307 test, 817 s: 1 fail, 17 error, 19 skip.** Không cái nào do Product-First (xem chi tiết ngay dưới bảng) |
| `npm test` (`apps/desktop`, 71 file test, 6 file mới của Product-First) | Tất cả qua (mã thoát 0) |
| `npx tsc --noEmit -p apps/desktop` | Không lỗi |
| `cargo check --tests` (host) | Không lỗi. Có 1 cảnh báo `unused_mut` ở `edit_check.rs`, có từ trước, không thuộc thay đổi này |
| `cargo test` (host, lane Windows trên CI) | Lane `desktop-editor-windows`, run 47312263464 trên `df8239d0`: **358 passed, 0 failed, 2 ignored**, thêm các lượt lọc riêng 3 + 1 + 1 passed. Lane `desktop-check-linux`: 51 passed (các test giới hạn đường dẫn kiểu Unix của Export check). `npm test` trên CI: mọi file test in "… tests passed", có 6 file Product-First (`product project`, `product match`, `product clean`, `product sound and look`, `product post package`, `affiliate hub`) |

**Giải thích 1 fail và 17 error khi chạy toàn bộ từ thư mục gốc:**

- **17 error là lỗi import khi gom test (`_FailedTest`), không phải test chạy sai.**
  - Có 17 module: 14 trong `tests/docu`, cùng `tests/audio_mix/test_streaming`, `tests/release/test_installer_progress`, `tests/tts/test_synthesis_cache`. Chúng import file anh em cùng thư mục (`from test_docu import …`, `from test_adapter import …`, `from test_bundle import …`), nên chỉ chạy được khi đứng trong thư mục của chúng, đúng như CI làm.
  - Chạy đúng thư mục thì qua:
    - `tests/docu`: 378 OK;
    - `tests/release/test_installer_progress`: OK;
    - `tests/tts/test_synthesis_cache`: OK.
  - `tests/audio_mix/test_streaming` cần đúng NumPy được ghim (`AUDIO_RUNTIME_VERSION_MISMATCH` với NumPy trên máy này). Lane PR Fast trên CI cài bản ghim (`requirements-ci.txt`) và chạy qua ở cả 8 PR.
- **1 fail: `tests.support.test_report…test_concurrent_link_reports_stay_separate`.**
  - Test chờ nhật ký kết thúc bằng `\n`, máy này ghi ra `\r\n` (xuống dòng kiểu Windows): `'--- error of link-0\r\n' != '--- error of link-0\n'`.
  - Module `support` không bị thay đổi trong 8 PR (`git diff 0c1dc4ba.. -- engine/dubflow/support tests/support` rỗng).
- **19 skip:** đều nằm ngoài các bộ test của Product-First. `tests/product` và `tests/docu` chạy riêng không có skip nào.

**CI trên GitHub:** mỗi PR qua đủ các lane được kích hoạt trên đúng commit đầu PR, với `Tested-Base-SHA` bằng `main` lúc gộp:

- `governance` (PR Fast);
- `integration` (PR Integration);
- `desktop-check-linux` và `desktop-editor-windows` (PR Desktop Editor Windows);
- `documentary-windows` khi PR chạm tới phần Phim tài liệu.

| PR | Bước | `governance` | `integration` | `desktop-check-linux` | `desktop-editor-windows` | `documentary-windows` | Gộp thành |
|---|---|---|---|---|---|---|---|
| #1117 | PR1 | ✅ | ✅ | ✅ | ✅ | ✅ | `a607731e` |
| #1118 | PR2 | ✅ | ✅ | ✅ | ✅ | ✅ | `26cc9166` |
| #1119 | PR3 | ✅ | ✅ | ✅ | ✅ | ✅ | `0ba7cfc9` |
| #1120 | PR4 | ✅ | ✅ | ✅ | ✅ | ✅ | `8faca945` |
| #1122 | PR5 | ✅ | ✅ | ✅ | ✅ | ✅ | `3d8754ef` |
| #1123 | PR6 | ✅ | ✅ | ✅ | ✅ | không kích hoạt | `4815d11e` |
| #1124 | PR7 | ✅ | ✅ | ✅ | ✅ | không kích hoạt | `5ce56fa5` |
| #1125 | PR8 | ✅ | ✅ (lần 2) | ✅ | ✅ | không kích hoạt | `256f92d7` |

Ghi chú CI:

- **#1121** (bản đầu của PR5) bị đóng, thay bằng #1122, không gộp.
- **#1125, lần chạy đầu** (commit `d6c275b3`): `integration` đỏ.
  - Test `test_outside_footage_must_have_passed_the_match_check` chạy trên Linux. `product.json` chỉ giữ đường dẫn Windows tuyệt đối, nên trên Linux danh sách clip ngoài rỗng và cổng không có gì để chặn ("DocuError not raised").
  - Sửa ở `df8239d0`:
    - thêm test thuần trên đường dẫn kiểu Windows cho `blocked()`, chạy trên mọi lane;
    - test đầu-cuối chỉ chạy trên Windows (`skipUnless(os.name == "nt")`).
  - Lần chạy lại xanh cả 4 lane.
- `documentary-windows` chỉ chạy khi PR sửa `apps/desktop/src-tauri/src/docu.rs` hoặc chính file workflow `pr-documentary-windows.yml`. PR6–PR8 không sửa hai file này, nên lane này không được kích hoạt. Phần Phim tài liệu vẫn được kiểm ở hai lane khác:
  - `integration` chạy `tests/docu`;
  - `cargo test` của `desktop-editor-windows` chạy toàn bộ test host, kể cả `docu::tests`.

**Hồi quy cho luồng cũ:**

- **67 công cụ MCP cũ:** `test_mcp.py` và các test MCP sẵn có (`test_mcp_studio`, `test_mcp_dubbing`, `test_mcp_editing`, `test_mcp_cuts`, `test_mcp_sources`, `test_mcp_profiles`, `test_mcp_outputs`, `test_mcp_output_folder`) đều qua. `create_product_video` gọi với đúng tham số cũ vẫn ra spec cũ, không có khóa mới (`test_without_the_new_options_the_spec_is_the_old_one`).
- **Phim tài liệu:** toàn bộ `tests/docu`.
- **Bán hàng cũ:**
  - lệnh FFmpeg và ASS khi tắt mọi tùy chọn giống từng byte với 6 trường hợp ghi từ code trước #1113 (`before_1113.json`);
  - `OffTests` của làm sạch hình;
  - lần tạo không thuộc dự án không có gói đăng bài.
- **Lồng tiếng, Ghép video, Chỉnh sửa, Khám phá:** nằm trong test Python toàn bộ và `npm test` / `cargo test` trên CI.

**Không chạy được trên máy này:** `cargo test` cục bộ gặp lỗi nội bộ trình biên dịch (ICE) đã biết ở `vswhom-sys`. Vì vậy test Rust chỉ chạy trên lane Windows của CI.

---

## 7. Rủi ro, Điểm cần lưu ý & Giới hạn còn tồn tại

1. **Shopee/TikTok đổi cấu trúc DOM.** `READ_SCRIPT` đọc theo kinh nghiệm:
   - tên: `h1`;
   - giá: dòng giá lớn nhất ở 2 màn hình đầu;
   - mô tả: khối sau nhãn "Mô tả sản phẩm";
   - tên shop: "Xem Shop";
   - hoa hồng: chữ sau "Hoa hồng";
   - phần thiếu lấy từ `ld+json` / `og:`.

   Khi trang đổi, trường không đọc được được đánh dấu trong bảng duyệt để sửa tay, app không lỗi. Giá có thể bị đọc nhầm (ví dụ giá gạch ngang lớn hơn giá bán). **Người dùng phải đọc lại bảng duyệt.** CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT.
2. **1688/Taobao đòi đăng nhập hoặc captcha.** Người dùng tự xử lý trên trang; DubFlow không vượt captcha.
   - Nhiều trang phát video bằng `blob:` hoặc HLS, nên không lấy được video. Chỉ nhận MP4/MOV/WebM trên alicdn / cloud.video.taobao.
   - **Không gửi Referer.** Nếu CDN đòi Referer, video đó tải lỗi; lỗi được nêu theo từng link, video khác vẫn giữ. Đây là điểm lệch so với ghi chú "kèm Referer nếu CDN yêu cầu" ở Q6: đã chọn không gửi Referer, để giữ đúng luật "không cookie, không referrer" của Q2.
   - CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT.
3. **Kéo-thả ảnh vào trang 1688/Taobao** phụ thuộc WebView2 và cách trang nhận file. CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT. Nếu không được, dùng nút máy ảnh của trang và thư mục `reference\` đã mở sẵn.
4. **Đăng nhập Google/Facebook bằng popup** chưa hỗ trợ (Q5). Dùng mật khẩu hoặc QR.
5. **Clip dọc/ngang lẫn lộn.** Clip ngang trong khung dọc bị cắt giữa mạnh: Toàn màn hình mất khoảng 2/3 bề ngang. Bản tin (vùng hình 1080×1200) đỡ hơn. "Cắt khung sạch" chọn khung tránh chữ nhưng không thay đổi tỉ lệ.
6. **Video dài / nhiều clip.**
   - Quét chữ chạy 2 lần/giây mỗi clip; có cache, nhưng lần đầu với clip dài sẽ chậm.
   - Kiểm định gọi AI một lần mỗi mục.
   - Dựng quá 1 giờ thì bị dừng ("Render video quá lâu nên đã dừng").
   - Tối đa 30 ảnh/clip mỗi lần tạo và 200 mục trong dự án.
7. **AI kiểm định có thể sai.** WARNING vẫn qua cổng, nên người dùng phải tự xem lý do. Ngưỡng 500/1000 chưa được hiệu chỉnh trên dữ liệu thật.
8. **Chưa dùng khung giữa cảnh** của Tối ưu hậu kỳ cho kiểm định (yêu cầu 1.2, điều chỉnh 1): mỗi lần kiểm định vẫn trích khung riêng.
9. **Mức nhạc khi tự giảm** (sidechain của Phim tài liệu) chưa nghe thử trên footage và nhạc thật. CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT.
10. **Gói đăng bài.**
    - Danh sách từ cấm là hữu hạn (giọng AI, tên công cụ, một số bệnh); công bố y tế viết khác đi vẫn có thể lọt.
    - Luật CTA Shorts có thể chặn nhầm một câu hợp lệ có "bình luận".
    - Chất lượng bản "Viết bằng AI" với AI thật: CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT. Luật vẫn được engine kiểm tra dù AI viết gì.
11. **Nhãn CTA.**
    - Một video dùng chung cho mọi nền tảng, nên không bật/tắt CTA theo nền tảng được.
    - Chữ mặc định không có 👇.
    - MCP chỉ đặt CTA ở góc dưới.
12. **MCP dựng có hậu kỳ cần app đang mở.** Yêu cầu chờ ở WAITING_FOR_APP cho tới khi app nhận.
    - Che chữ qua MCP không chọn được ảnh nào cần che.
    - Không có màu Bản tin hay tiếng riêng từng clip.
    - CHƯA KIỂM CHỨNG TRÊN MÔI TRƯỜNG THẬT: một lần dựng thật do agent gửi qua app đang mở. Đã kiểm tra bằng test, chưa chạy trên bản cài.
13. **Ba bộ chuẩn hóa** (Rust, Python, TS) phải đi cùng nhau. Fixture chung làm test đỏ khi chúng lệch. Thêm trường mới cần nâng `schema_version` hoặc thêm mặc định an toàn.
14. **Ghi song song.** `.product.lock` bị chiếm lại sau 10 s. Một bên ghi bị treo hơn 10 s có thể làm bên kia ghi đè; `revision` vẫn chặn được ghi đè mù.
15. **Bản xem trước trong quá trình phát triển** chạy bằng host giả lập (`preview_invoke.ts`), không phải bản cài thật. Toàn bộ giao diện mới cần chạy thử trên bản cài trước khi dùng thật (mục 8).
16. **Một test Phim tài liệu chập chờn trên máy này** (ngoài phạm vi Product-First). `test_tier2.SoundscapeTests.test_real_room_tone_levels` fail 1 lần: file tiếng nền FFmpeg dài 13,2 s thay vì 25 s.
    - Chạy riêng 3 lần và chạy lại cả bộ `tests/docu` đều qua. Lane `integration` trên CI cũng qua.
    - Product-First không sửa `soundscape` (`git diff 0c1dc4ba..256f92d7 -- engine/dubflow/docu` chỉ có `clean.py`).
    - **Đã sửa ở #1131.** Nguyên nhân: với FFmpeg 9, đồ thị `amix=duration=longest,apad=whole_dur=…` thỉnh thoảng dừng ở âm cuối cùng mà vẫn trả mã 0 (5/30 lần trên máy này). Lỗi này cũng có ở 3 bus của automix (nhạc nền, tiếng nền, hiệu ứng); bus nhạc còn hụt 50 ms và đổi kết quả giữa các lần chạy.
    - Cách sửa: mỗi bus trộn sau một đầu vào im lặng dài đúng bằng phim (`anullsrc`, `amix=duration=first`). Kết quả: 30/30 lần đủ độ dài, giống từng byte với bản cũ khi bản cũ chạy đủ (riêng bus nhạc chỉ lệch ở chỗ đường âm lượng đổi theo từng khung).

---

## 8. Checklist QA thủ công (khoảng 15 phút)

Cần một bản cài có các thay đổi này, tức bản phát hành sau khi duyệt hoặc bản thử. Cần một tài khoản Shopee hoặc TikTok Shop affiliate và một khóa AI đọc được ảnh.

| # | Bước bấm thử | Kết quả kỳ vọng |
|---|---|---|
| 1 | Mở **Bán hàng**, gõ tên "Test SKU" và mã SKU "T001" | Trong vòng 1 giây hiện "Đã lưu lúc …". Có thư mục `…\DubFlow Output\Ban hang - Test SKU [T001]\product.json`. Đóng rồi mở lại app: dự án tự mở lại với đúng tên và mã |
| 2 | Bấm **Nguồn sản phẩm…** → tab Shopee, tự đăng nhập (mật khẩu/QR), mở một trang sản phẩm | Trang hiện trong DubFlow. Không có cửa sổ lạ. Đăng nhập được giữ khi mở lại hộp |
| 3 | Bấm **Lưu sản phẩm vào dự án** | Hiện bảng duyệt có tên, giá, mô tả, shop, ảnh (3 ảnh đầu đã tick). Trường không đọc được được đánh dấu |
| 4 | Tạo link affiliate trên Shopee Affiliate, copy, bấm **Dán link Affiliate từ Clipboard**, rồi **Lưu vào dự án** | Ô "Link affiliate" có link `s.shopee.vn/…`. Trang Bán hàng có đủ thông tin. Có 3 ảnh trong "Ảnh mẫu SKU" và trong `reference\`. Dán một link không phải Shopee/TikTok thì bị từ chối |
| 5 | Bấm **Tìm nguồn gốc bằng ảnh** → trên 1688 bấm nút máy ảnh, chọn ảnh trong thư mục vừa mở, mở một trang sản phẩm, bấm **Lấy từ khóa & video từ trang** → **Lưu vào dự án** | Có từ khóa tiếng Trung (đã tick) và video (nếu trang có MP4). Video vào `footage\1688-….mp4` và hiện trong "Ảnh và clip" |
| 6 | Ở Khám phá tìm từ khóa vừa lấy, chọn 1 video, bấm **Gắn vào SKU đang mở**; về Bán hàng bấm **Kiểm định khớp mẫu** | Video tải xong rồi vào dự án. Mỗi ảnh/clip có nhãn "Khớp mẫu" / "Cần xem lại" / "Không khớp". Rê chuột thấy lý do và "độ tin cậy N/1000". Clip "Không khớp" bị bỏ tick. Ghi lại số token trên trang của nhà cung cấp để đối chiếu mục 5.3 |
| 7 | Tick lại một clip "Không khớp" | App hỏi xác nhận; đồng ý thì nhãn thành "Đã tự xác nhận" |
| 8 | Thêm một clip từ Hàng đợi chưa kiểm định, bấm **Tạo video** | Hộp hỏi với "Tôi đã tự kiểm tra khớp mẫu, vẫn dựng" và "Để tôi kiểm tra". Chọn "Để tôi kiểm tra" thì không dựng |
| 9 | Chọn **Làm sạch hình** = "Tự động che chữ & logo", bật nhạc + "Tự giảm nhạc khi có giọng đọc", "Tiếng gốc của clip" 15%, đổi "Màu nền" sang màu sáng, bật "Nhãn CTA trên video", rồi **Tạo video** | Video có chữ Trung/giá NDT bị che. Nhạc nhỏ khi có lời và tắt dần ở giây cuối. Nghe được tiếng clip nhỏ. Tên có viền (kèm lời cảnh báo tương phản ở trang). Nhãn CTA ở góc dưới. Xem trước khớp màu với video |
| 10 | Dưới kết quả, mở **Gói đăng bài** | Có 3 tab TikTok / Facebook Reels / YouTube Shorts, mỗi tab 2 tiêu đề, mô tả và hashtag. Mô tả Reels **không có link**. Mô tả Shorts **không có** "link ở dưới/bình luận ghim". "Bình luận ghim (pinned_comment.txt)" có đúng tên, giá, link affiliate. "Mở thư mục gói" mở `post_package\run-…` |
| 11 | Bấm **Viết bằng AI** | Gói mới do AI viết, vẫn đúng luật ở bước 10. Link affiliate không bị gửi đi (người dùng không kiểm tra trực tiếp được; xem mục 4.3) |
| 12 | (Tùy chọn, với Claude Desktop/Code đã kết nối MCP, app đang mở) Nhờ agent: "liệt kê dự án sản phẩm, tạo video cho Test SKU với mastering_level balanced rồi xuất gói đăng bài" | Agent gọi `list_product_projects` → `create_product_video` (trả mã `request`), app báo "Agent đã gửi yêu cầu tạo video bán hàng. …". `get_product_video` theo dõi tới COMPLETED. `export_product_post_package` trả 5 file. Khóa AI không xuất hiện trong trả lời của agent |
