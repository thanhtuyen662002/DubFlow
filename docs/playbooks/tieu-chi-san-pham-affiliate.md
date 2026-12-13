# Tiêu chí săn sản phẩm Affiliate (Shopee / TikTok Shop)

Bộ quy tắc chọn sản phẩm để làm video bán hàng bằng DubFlow. Nạp nguyên văn file này vào ghi chú hồ sơ DubFlow để
Claude đọc mỗi phiên:

- `update_profile_note` với `append` = nội dung file này (thêm vào cuối ghi chú), hoặc `note` để thay cả ghi chú.
- `profile`: id `p-…` hoặc tên hồ sơ (từ `list_profiles`); bỏ trống là hồ sơ đang dùng.

Tên công cụ, tham số và giá trị dưới đây là của DubFlow 1.2.19 (75 công cụ MCP). Từ DubFlow 1.2.42 (Issue #1303) có thêm
`open_affiliate_source`, `scan_affiliate_page` và `get_affiliate_source_state` (mục 5, Tầng 1).

## 1. Sáu ngách ưu tiên

1. Gia dụng thông minh & vệ sinh nhà cửa.
2. Phụ kiện ô tô & chăm sóc xe.
3. Đồ công nghệ tiện ích & setup.
4. Dụng cụ sửa chữa/DIY & làm vườn.
5. Mẹ & Bé.
6. Đồ thú cưng & Outdoor.

## 2. Loại thẳng tay (Hard Ban)

Dính một nhóm là loại, dù điểm cao đến đâu:

1. Sản phẩm ăn tiền bằng âm thanh gốc: loa, tai nghe, mic, bàn phím cơ, đồ ăn ASMR.
2. Thực phẩm chức năng, thuốc, mỹ phẩm đặc trị: dễ dính gậy y tế.
3. Hàng vặt giá rẻ: giá < 80.000đ hoặc hoa hồng thực nhận < 15.000đ/đơn.
4. Quần áo thời trang đại trà: dễ lệch form, tỉ lệ hoàn đơn cao.

Ghi `rejected` với `note_vi` nêu lý do, ví dụ "Loại: âm thanh gốc".

## 3. Thang điểm 100

| Tiêu chí | Tối đa | Cách chấm | Trường trong Kho ứng viên |
| --- | --- | --- | --- |
| Hoa hồng thực nhận/đơn | 30 | ≥ 40.000đ: 30 · 25.000–39.999đ: 22 · 15.000–24.999đ: 10 · < 15.000đ: loại | `est_commission_vnd`: số tiền hoa hồng trên thẻ, không có thì `round(giá × % hoa hồng / 100)` |
| Khoảng giá | 15 | 150.000đ–1.500.000đ: 15 · 80.000–149.999đ hoặc trên 1.500.000đ đến 2.500.000đ: 8 · ngoài khoảng: loại | `price_vnd` |
| Uy tín shop & sức bán | 20 | Huy hiệu: Mall +10 · Yêu thích+ +8 · Yêu thích +5 · Thường +0. Lượt bán: ≥ 1.000 +10 · 100–999 +6 · < 100 +2 | `shop_badge` (`mall`, `preferred_plus`, `preferred`, `normal`), `sold_count` ("1k+" → 1000) |
| Hook thị giác 3 giây & nỗi đau thực tế | 20 | Thấy rõ trước–sau hoặc công dụng ngay, không cần tiếng | `title`, `image_url` |
| Footage sạch Trung Quốc | 15 | ≥ 3 clip sạch ≥ 1080p, ít chữ đè: đến 15 (càng sạch càng cao) · < 3 clip: loại | `search_sources` → `quality` |

- **Ngưỡng đậu:** ≥ 70/100 và không dính mục 2.
- **Ở Tầng 1 chưa có điểm footage:** giữ ứng viên đạt ≥ 55/85 ở bốn mục đầu (footage tối đa 15). Chấm footage ở Tầng 2.
- **Số liệu thiếu:** thẻ không hiện giá hay hoa hồng (trang tìm kiếm shopee.vn không có hoa hồng) để trống trường đó.
  Không đoán: ghi "chưa có số liệu", rồi để người dùng quét lại từ Shopee Affiliate hoặc mở trang Chi tiết Hoa hồng.
- **Bộ lọc chỉ khớp giá trị đã biết:** sản phẩm chưa có giá hay hoa hồng không hiện khi lọc theo giá hay hoa hồng. Gọi
  thêm một lần không có bộ lọc đó để thấy chúng.

## 4. Gom cụm & chọn "Shop vô địch"

Kho ứng viên không bao giờ gộp theo tên. Mỗi shop bán một sản phẩm là một `candidate_key` riêng: `shopee:<item id>`,
`tiktok_shop:<product id>`. Mười shop bán một mẫu là mười dòng, nên Claude tự gom:

1. **Gom cụm:** mọi thẻ bán cùng một mẫu (cùng hình dáng, thông số, ảnh; tên có thể khác) vào một cụm.
2. **Loại shop đắt:** shop có giá cao hơn mặt bằng của các shop bán chạy cùng mẫu quá 15–20% bị loại, vì khách sẽ thoát
   link đi mua shop rẻ hơn.
3. **Chọn Shop vô địch:**
   - sức chuyển đổi: `shop_badge` Mall > Yêu thích+ > Yêu thích > Thường, lượt bán ổn định;
   - kết hợp `est_commission_vnd` cao nhất và nhãn HOA HỒNG XTRA (`is_xtra: true`).
4. **Ghi kết quả:** một lệnh `mark_affiliate_candidate` với `updates` (tối đa 200 mục, áp dụng theo thứ tự):
   - **Shop vô địch:** `shortlisted` ở Tầng 1, rồi `project_created` kèm `project_dir` khi đã có dự án SKU.
   - **Shop tốt thứ nhì:** `rejected`, `note_vi` "Dự phòng cho <tên mẫu>". Link của nó ghi vào `extra_notes` của dự án
     (≤ 500 ký tự) làm link dự phòng.
   - **Các shop còn lại:** `rejected`, `note_vi` "Trùng mẫu — chỉ số kém hơn".

```json
{"updates": [
  {"candidate_key": "shopee:22001", "status": "project_created", "project_dir": "<project_dir từ create_product_project>", "note_vi": "82/100"},
  {"candidate_key": "shopee:22007", "status": "rejected", "note_vi": "Dự phòng cho Máy hút bụi mini"},
  {"candidate_key": "shopee:22013", "status": "rejected", "note_vi": "Trùng mẫu — chỉ số kém hơn"}
]}
```

`mark_affiliate_candidate` chỉ ghi trạng thái, ghi chú và thư mục dự án. Nó không thêm, không xóa, không sửa sản phẩm.
Chỉ người dùng bấm "Xóa toàn bộ kho ứng viên" trong app mới xóa được kho.

## 5. Phễu 3 tầng (một cửa sổ DubFlow) + Cách 3 dự phòng

### Tầng 1 — Claude tự động: lọc kho

1. Đưa sản phẩm vào kho. Từ DubFlow 1.2.42 (#1303), Claude nhờ app DubFlow đang mở mở trang và quét, còn người dùng
   cuộn trang:
   1. `get_affiliate_source_state`: cửa sổ Nguồn sản phẩm có đang mở không, đang hiện trang nào, quét được không, lần
      quét gần nhất (lúc nào, ai yêu cầu, bao nhiêu thẻ).
   2. `open_affiliate_source` mở Trang 1. Dùng `url` (trang https của Shopee, Shopee Affiliate, TikTok Shop hoặc TikTok
      Creator Center, ví dụ trang "Hoa hồng Sản phẩm" trên affiliate.shopee.vn), hoặc `site` (`shopee`,
      `shopee_affiliate`, `tiktok_shop`, `tiktok_creator`: trang đầu). Riêng `site: "shopee"` nhận thêm `keyword`
      (trang tìm kiếm của shopee.vn).
      - Không mở link rút gọn affiliate (s.shopee.vn, shope.ee, vt.tiktok.com…): mở link affiliate bị tính là một lượt
        bấm. Không mở 1688 / Taobao.
      - Mỗi lệnh mở một trang. Không mở lặp nhiều từ khóa hay nhiều trang liên tiếp.
   3. Nhắn người dùng: đăng nhập nếu trang đòi, cuộn trang cho tới khi các thẻ sản phẩm cần xem hiện ra, xong thì báo.
      Claude không cuộn, không bấm, không chuyển trang kết quả, không giải captcha.
   4. Khi người dùng báo xong: `scan_affiliate_page`. Công cụ quét đúng những thẻ trang đang hiện, giống hệt nút "Quét
      danh sách trên trang", rồi trả về số thẻ đọc được (`read`), thêm mới (`added`), cập nhật (`updated`), bỏ qua vì
      không phải trang sản phẩm (`skipped_off_allowlist`), còn lại (`remaining`) và `new_candidate_keys`.
   5. Cần thêm thẻ: nhờ người dùng cuộn tiếp rồi quét lại. Thẻ đã có trong kho chỉ được cập nhật giá và hoa hồng, vẫn giữ
      đánh giá cũ.
   - `request_state` `WAITING_FOR_APP`: app chưa nhận yêu cầu. Trường `app` cho biết DubFlow chưa mở, đang treo (khởi
     động lại) hay đã đóng; gọi lại công cụ với `request` để xem kết quả. Yêu cầu quá 10 phút chưa được nhận thì tự hủy
     (`EXPIRED`), không bao giờ chạy muộn.
   - Quét báo lỗi (cửa sổ đóng, bảng xem lại hoặc Kho ứng viên đang che trang, trang không phải Shopee / TikTok Shop):
     làm theo câu tiếng Việt trong `message`.
   - Người dùng vẫn tự mở, tự cuộn và tự bấm "Quét danh sách trên trang" được như trước.
2. Đọc kho:

   ```json
   {"status": "new", "min_est_commission_vnd": 15000, "min_price_vnd": 80000, "max_price_vnd": 2500000,
    "sort_by": "est_commission_desc", "limit": 200}
   ```

   Gọi `list_affiliate_candidates` lặp lại với `offset` tăng dần khi `has_more` còn `true`. Lọc thêm khi cần:
   `shop_badge`, `is_xtra`, `min_commission_pct`, `keyword`. Thứ tự khác: `sort_by` `commission_desc`, `sold_desc`,
   `price_desc`, `scanned_desc`.
3. Chấm điểm (mục 3), gom cụm (mục 4), chọn Top 10–15 món. Ghi `shortlisted` / `rejected` bằng `updates`.
4. **Kho trống hoặc không đủ món đạt chuẩn → Cách 3.**

### Cách 3 — dự phòng khi kho không đủ

1. `get_trends` (`platform`: `bilibili`, `douyin` hoặc `kuaishou`) lấy từ khóa đang hot bên Trung Quốc.
2. `search_sources` tìm sản phẩm thị giác đang hot.
3. Ưu tiên thương hiệu có sẵn kho Shopee VN và hay chạy Xtra: Simplus, Bear, Deerma, Gaabor, Baseus, Ugreen, Goojodoq,
   Anker, Xiaomi Mijia, PerySmith, Kalite, LocknLock.
4. Món từ Cách 3 chưa có giá và hoa hồng trong kho. Claude đưa cho người dùng từ khóa tiếng Việt để tìm trên Trang 1 và
   quét vào kho. Nếu làm tiếp Tầng 2 ngay, ghi rõ trong bảng bàn giao: "giá / hoa hồng: chưa có — kiểm ở Tầng 3". Món
   dính mục 2 (giá < 80.000đ hay hoa hồng < 15.000đ/đơn) bị bỏ ở Tầng 3.

### Tầng 2 — Claude tự động qua MCP: footage, dự án, kịch bản

Với từng món trong Top:

1. Dịch tên sang tiếng Trung chuẩn (tên + công dụng). Gọi `search_sources` với `query` tiếng Trung, `translate: false`
   và `suffixes: ["空镜", "无字幕", "4K 超清"]`.
2. Chấm điểm footage. Dưới 3 clip sạch ≥ 1080p → `rejected`, "Loại: thiếu footage sạch".
3. `download_video` 3–6 clip sạch, mỗi lệnh một `url`. File vào `Videos\DubFlow Sources`; lệnh trả về `width`,
   `height` và chất lượng.
4. Tạo Top 3–5 dự án SKU điểm cao nhất bằng `create_product_project`. Trong `project`:
   - `name`, `source_platform` (`shopee` / `tiktok_shop`), `product_url`, `shop_name`;
   - `price` (từ `price_text`), `commission_rate` (từ `commission_rate_text`, ví dụ "12%");
   - `source_keywords_zh`;
   - `footage_items`: `{"path": <file đã tải>, "origin": "discover", "page_url": <trang video>}`;
   - `scripts`: 3 kịch bản 25–35 giây, mỗi kịch bản một góc mở đầu khác nhau (`{"text": …}`). Từ DubFlow 1.2.22
     (Issue #1153):
     - viết giá, số và đơn vị bằng số (`169K`, `299.000đ`, `1,5 triệu`, `15%`, `3s`, `65W`, `2000mAh`): phụ đề hiện số,
       giọng VieNeu đọc thành chữ;
     - tên thương hiệu khó đọc viết `[chữ hiện|cách đọc]`, ví dụ `[Baseus|Bây sớt]`, dùng được trong `**…**`;
   - `extra_notes`: link shop dự phòng và điểm (≤ 500 ký tự).
5. `mark_affiliate_candidate`: Shop vô địch → `project_created` kèm `project_dir` trả về.
6. Dừng lại, bàn giao bảng tóm tắt: món, shop, giá, hoa hồng/đơn, điểm, thư mục dự án và link Trang 2 (`product_url`
   là trang Chi tiết Hoa hồng khi kho đã thấy trang đó).

> **Lưu ý cho đúng với code.** `clean_footage_mode` (`off` / `cover` / `crop`) và `auto_ducking` là tham số của
> `create_product_video`, không phải trường của dự án: `create_product_project` không nhận chúng. Khi dựng bằng MCP,
> gọi `create_product_video` với `product_project` = thư mục dự án, `clean_footage_mode: "cover"`, `auto_ducking: true`
> (cần `music`). Trong app, bật "Làm sạch hình" và "Tự giảm nhạc khi có giọng đọc" ở trang Bán hàng. Ghi chú của dự án
> là trường `extra_notes`.

### Tầng 3 — người dùng chốt ~25 giây/món

1. Kho ứng viên → "Mở trang" của món: DubFlow tải `product_url` vào khung đang mở (Trang 2, Chi tiết Hoa hồng, khi kho
   đã thấy trang đó; không thì trang sản phẩm) và mở dự án SKU của món. Xem điểm sao (≥ 4.8★), bấm "Lấy link" trên
   trang.
   Có sẵn link ở Bán hàng: bấm "Mở trang" cạnh "Link sản phẩm" (hoặc dán link vào ô trên cùng của Nguồn sản phẩm).
2. Sang Trang 3 (shopee.vn): bấm "Xem sản phẩm" trên trang, hoặc "Mở trang Shopee" (tìm tên sản phẩm, mở đúng món
   của shop). Liếc nhanh đánh giá 1–3★.
3. Trên shopee.vn: bấm phát video của sản phẩm, cuộn tới phần Đánh giá (lọc "Có Hình Ảnh / Video" nếu muốn), bấm phát
   vài video của người mua. Rồi bấm "Lưu sản phẩm vào dự án" rồi "Dán link Affiliate từ Clipboard".
   - Bảng duyệt có thêm video của shop / người mua (tải vào footage, nguồn `shopee`, phải khớp mẫu trước khi dựng),
     ảnh người mua và đánh giá (không có tên người mua). Đánh giá được chọn vào "Mô tả sản phẩm"; "Viết kịch bản" dùng
     làm tư liệu.
   - Lưu từ shopee.vn không xóa hoa hồng, link affiliate, tên shop hay SKU đã có. Chỉ ô người dùng tự xóa tay trong
     bảng duyệt mới bị xóa.
4. Bấm "Kiểm định khớp mẫu" (so với ảnh mẫu đã chọn khi "Lưu sản phẩm vào dự án"). Clip từ ngoài phải `MATCH` hoặc
   `WARNING`, hoặc được người dùng tự xác nhận trong app, mới được dựng; `MISMATCH` bị bỏ chọn.
5. Dựng video và gói đăng bài. Khi dựng qua `create_product_video` với `product_project`, gói đăng bài được ghi khi
   dựng xong; `export_product_post_package` làm lại khi cần.

## 6. Luôn giữ

- Claude chỉ nhờ app đang mở mở một trang Shopee/TikTok trong danh sách cho phép (`open_affiliate_source`) và quét
  những gì trang đang hiện (`scan_affiliate_page`). Claude không bao giờ tự cuộn, bấm, chuyển trang kết quả, lặp từ
  khóa, mở cửa sổ ẩn, gọi API của Shopee/TikTok hay giải captcha: cuộn trang luôn là việc của người dùng.
- Không ghi khóa API, cookie hay token vào dự án, ghi chú hay `note_vi`.
- Số liệu trang không hiện thì nói là thiếu, không đoán.
- Dựng video (từ DubFlow 1.2.24, #1168): sản phẩm từ 500.000đ dùng `price_display: "ending"`; luôn có nhạc nền nhẹ với `auto_ducking: true`; sản phẩm có tiếng động cơ ồn đặt `clip_sfx_volume` tối đa 0,06–0,08.
