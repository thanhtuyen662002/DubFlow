# DubFlow Local

Local-first, one-click video localization pipeline focused on Douyin and Bilibili.

## Hướng dẫn sử dụng

DubFlow chuyển video tiếng Trung/Anh thành video tiếng Việt **ngay trên máy bạn**: nhận dạng lời thoại, dịch, tạo phụ đề và (tùy chọn) lồng tiếng Việt. Không cần GPU, không gửi video lên dịch vụ đám mây.

### Cài đặt (Windows 10/11 x64)
1. Vào [Releases](https://github.com/thanhtuyen662002/DubFlow/releases), tải `DubFlow-<phiên bản>-windows-x64-setup.exe`.
2. Chạy file cài đặt (không cần quyền quản trị, không cần cài Python hay Node):
   - chọn **thư mục cài đặt** (mặc định `%LOCALAPPDATA%\DubFlow`; có thể chọn ổ khác, ví dụ `D:\Apps\DubFlow`) và có tạo lối tắt trên Desktop hay không;
   - bấm **Cài đặt** và chờ thanh tiến trình chạy hết (thường 1–3 phút);
   - bấm **Hoàn tất** để mở DubFlow.
3. Sau này mở DubFlow từ menu Start hoặc lối tắt trên Desktop (file `DubFlow.exe` nằm ngay trong thư mục cài đặt). Gỡ cài đặt trong **Settings > Apps > Installed apps > DubFlow**; video kết quả của bạn không bị xóa.
4. Lần xử lý đầu tiên sẽ tải model nhận dạng/dịch/giọng đọc (khoảng 1 GB, lưu trong thư mục cài đặt); các lần sau chạy ngoại tuyến.

Khi app báo có bản mới, bấm **Cập nhật**: bản mới được cài vào đúng thư mục đang dùng và app tự mở lại. Cài bằng dòng lệnh: `DubFlow-<phiên bản>-windows-x64-setup.exe --silent [--install-root <thư mục>] [--no-launch]`.

### Xử lý một video
1. **Thêm video**: kéo thả file hoặc cả thư mục vào cửa sổ, bấm **Thêm video**, hoặc dán link vào ô đầu **Hàng đợi** (nhiều link thì mỗi link một dòng, tối đa 50 link mỗi lần) rồi bấm **Tải về**.
2. Chọn video trong danh sách và chọn tùy chọn ở bảng bên phải:
   - **Lồng tiếng Việt**: bật để có giọng đọc (chọn giọng bên dưới); tắt để chỉ tạo phụ đề và giữ audio gốc. Khi bật có thêm hai tùy chọn thử nghiệm:
     - *Giữ nhạc nền, bỏ giọng gốc*: tách giọng nói gốc khỏi nhạc nền/hiệu ứng rồi lồng tiếng Việt lên nhạc nền (lần đầu tải thêm khoảng 80 MB). Có thể còn sót chút giọng gốc hoặc méo nhẹ ở đoạn nhạc phức tạp.
     - *Nhiều giọng theo người nói*: nhận diện từng người nói và gán giọng Việt riêng cho mỗi người (lần đầu tải thêm khoảng 28 MB). Có thể nhận nhầm khi giọng giống nhau hoặc câu quá ngắn — đổi lại trong **Xem & sửa bản dịch**.
   - **Ngôn ngữ gốc**: để *Tự động*, hoặc chọn *Tiếng Trung* / *Tiếng Anh* nếu nhận diện sai (video nhiều nhạc).
   - **Bộ dịch tiếng Trung**: mặc định *Argos*. *HachimiMT-60 (thử nghiệm)* dịch tiếng Trung thường tự nhiên hơn (tải thêm khoảng 58 MB ở lần dùng đầu), nhưng có thể dùng văn phong kiểu truyện (ta/ngươi). **Giấy phép chưa được xác minh cho mục đích thương mại** (model huấn luyện có dữ liệu chưng cất từ Gemini và một bộ dữ liệu GPL-3.0), nên chỉ dùng cá nhân/thử nghiệm; xem [docs/licenses/hachimi-mt-60.md](docs/licenses/hachimi-mt-60.md). Video tiếng Anh luôn dịch bằng Argos.
   - **Gắn phụ đề vào video**: tắt nếu chỉ muốn file phụ đề SRT/ASS rời.
   - **Làm mờ phụ đề gốc** (che chữ Trung in sẵn trong video, phụ đề tiếng Việt vẽ đè lên trên):
     - *Tự động*: app dò dòng phụ đề ở nửa dưới khung hình và làm mờ đúng lúc nó xuất hiện cùng lời thoại; logo/watermark đứng yên được giữ nguyên. Lần đầu tải thêm model dò chữ khoảng 5 MB.
     - *Thủ công*: bấm **Chọn vùng…**, kéo khung (hoặc kéo từng mép, ví dụ hai mép trái/phải vào giữa) cho phủ kín chữ gốc; vùng này được làm mờ suốt video. Kéo thanh **Vị trí** để kiểm tra ở nhiều cảnh. **Áp dụng cho mọi video đang chờ** dùng cùng một vùng cho cả lô.

   Tùy chọn bạn chọn gần nhất sẽ tự áp dụng cho các video thêm sau.
3. Bấm **Bắt đầu xử lý**, hoặc **Xử lý tất cả** để chạy lần lượt mọi video đang chờ. Bảng bên phải hiện từng bước, thời gian đã chạy và ước tính còn lại. Có thể **Hủy xử lý**, hoặc đóng ứng dụng giữa chừng — lần sau sẽ tiếp tục từ checkpoint.
4. Khi xong, bấm **Mở video** hoặc **Mở thư mục**. Kết quả gồm `final_vi.mp4`, phụ đề `captions_vi.srt` / `captions_vi.ass` và gói chỉnh sửa trong thư mục `editable`.

**Lưu kết quả vào** (thanh bên trái): mặc định lưu vào thư mục `DubFlow Output` cạnh video gốc (video tải từ link: `Videos\DubFlow Output`); bấm **Chọn thư mục…** để gom mọi kết quả về một nơi.

### Sửa bản dịch
Bấm **Xem & sửa bản dịch** ở video đã xong. Mỗi dòng hiện câu gốc và câu tiếng Việt, với nút **▶ Gốc** / **▶ Lồng tiếng** để nghe thử; câu lồng tiếng lỗi hoặc đọc quá nhanh được đánh dấu. Sửa câu (ngắn gọn, tự nhiên hơn) rồi bấm **Lưu & xử lý lại** — DubFlow chỉ chạy lại phần cần thiết và chỉ lồng tiếng lại các câu đã sửa. Bản sửa được lưu vào một thư mục mới bên cạnh (tên kết thúc bằng “(sửa 1)”, “(sửa 2)”…); video và phụ đề cũ được giữ nguyên.

Với lời thoại nhanh, DubFlow tự gộp các câu liền nhau thành cụm để đọc cho vừa, tự rút gọn từ đệm và đọc nhanh hơn một chút khi cần (tối đa 1,5 lần). Nếu một câu vẫn quá dài so với thời lượng, câu đó giữ tiếng gốc và thẻ kết quả sẽ cảnh báo — hãy rút gọn nó ở đây.

Bấm **Hoàn tác** (hoặc Ctrl+Z khi không gõ trong ô) để bỏ lần sửa gần nhất. Với video lồng *nhiều giọng*, mỗi câu có nhãn người nói (S1, S2…) và mục **Giọng theo người nói** để đổi giọng cho từng người; bấm **Lưu & xử lý lại** để lồng tiếng lại.

### Thêm mở đầu, kết thúc và nhạc của bạn

Ở video đã hoàn tất, mở **Đóng gói video** bên dưới **Nguồn & quyền**. Nhập mở đầu và/hoặc kết thúc (mỗi phần tối đa 600 ký tự), chọn tốc độ đọc rồi bấm **Tạo video đóng gói**. App dùng giọng đã lồng tiếng để đọc, trên nền khung hình làm mờ và tối cùng phụ đề ở giữa.

Bạn có thể chọn nhạc riêng, chỉnh âm lượng và chọn giữ âm thanh gốc, thay nhạc nền hoặc giữ nền gốc ở mức 25% cùng nhạc mới. Hai cách thay nhạc cần bản giọng Việt riêng; giữ nền gốc nhỏ cần thêm bản nền đã tách. Kết quả là `final_vi_packaged.mp4` cạnh `final_vi.mp4`; video gốc và các bản âm thanh được giữ nguyên. Có thể hủy trong lúc xử lý, hoặc thử lại để dùng lại các phần đã tạo xong.

### Cắt Shorts từ video đã hoàn tất

Mở **Cắt Shorts** sau **Đóng gói video** ở bảng bên phải. Bấm **AI gợi ý đoạn hay**
để gửi phụ đề tiếng Việt và thời gian tới nhà cung cấp đã lưu trong **Cài đặt AI**
(tên nhà cung cấp hiện ngay trong mục này), hoặc **Thêm đoạn thủ công** để làm
ngoại tuyến. Kiểm tra 1–3 đoạn, sửa tiêu đề và thời gian `mm:ss` (có thể thêm
`.mmm`); mỗi đoạn dài 5–60 giây và các đoạn đã chọn không chồng nhau.

Chọn **Tự động**, **Bản tin** hoặc **Nền mờ**, rồi bấm **Tạo Shorts**. Video dọc
1080×1920 giữ âm thanh và phụ đề có sẵn của đoạn gốc. Kết quả nằm trong `shorts/`
cạnh `final_vi.mp4`, kèm file tiêu đề/mô tả và dòng nguồn nếu đã lưu
`source_credit.json`. Có thể mở từng video, sao chép tiêu đề & mô tả, hoặc hủy
trong lúc tạo. Tạo lại dùng lại các đoạn đã hoàn tất còn hợp lệ. Với video rất
dài, AI đọc phụ đề theo từng phần rồi so sánh các đoạn được gợi ý.

### Đổi video dọc sang khung 16:9

Với video dọc đã hoàn tất, mở **Đổi khung 16:9** sau **Cắt Shorts** trong bảng
bên phải. **Bảng thông tin** giữ clip bên phải, bảng tối bên trái có tiêu đề,
điểm tùy chọn, tối đa 3 ưu/nhược điểm mỗi loại và tóm tắt. **AI điền bảng** gửi
tối đa 60 dòng phụ đề tiếng Việt tới nhà cung cấp đã lưu trong **Cài đặt AI**;
tên nhà cung cấp hiện trước khi gửi. Hãy kiểm tra và sửa nội dung AI trả về.

**Cắt ngang** lấy một dải 16:9 theo chiều rộng video, rồi phóng lên 1920×1080.
Chỉnh **Vị trí đầu** và **Vị trí cuối**: 0 là trên, 50 là giữa, 100 là dưới;
vùng cắt di chuyển đều giữa hai vị trí. Khung xem trước đánh dấu vùng cắt ở vị
trí đầu; tiêu đề tùy chọn hiện trong hộp nhỏ góc trên trái. Cách cắt này có thể
loại bỏ phụ đề hoặc nội dung nằm ngoài dải đã chọn.

Có thể nhập mốc bắt đầu/kết thúc `mm:ss` (hoặc `mm:ss.mmm`), để trống để dùng hết
video. Bấm **Tạo video 16:9**; kết quả `final_vi_16x9.mp4` nằm cạnh bản gốc,
30 fps với âm thanh của chính clip. Bản gốc được giữ nguyên. Có thể **Hủy**,
**Mở** video hoặc **Mở thư mục** khi hoàn tất; tạo lại dùng lại kết quả còn hợp lệ.

### Video bán hàng theo sản phẩm (dự án SKU)

Trang **Bán hàng** làm video dọc 1080×1920 có giọng đọc tiếng Việt từ ảnh, clip và mô tả sản phẩm. Mỗi sản phẩm là một **dự án** trong `DubFlow Output\Ban hang - <tên> [<SKU>]`:

- `product.json` giữ thông tin, link, kịch bản, ảnh/clip, giọng và nhạc;
- `reference\` giữ ảnh mẫu, `footage\` giữ video tải cho sản phẩm;
- mỗi lần tạo nằm trong `run-…`.

Trang tự lưu sau mỗi thay đổi và mở lại dự án khi bạn mở app.

- **Nguồn sản phẩm…** mở trang Shopee, Shopee Affiliate, TikTok Shop, TikTok Creator Center, 1688 hoặc Taobao ngay trong DubFlow.
  - Bạn tự đăng nhập và tự tạo link affiliate.
  - DubFlow chỉ đọc phần đang hiện trên trang khi bạn bấm **Lưu sản phẩm vào dự án** hoặc **Lấy từ khóa & video từ trang**.
  - Không gọi API ẩn, không tự bấm, không chạy ngầm.
  - **Dán link Affiliate từ Clipboard** chỉ nhận link https của Shopee / TikTok Shop.
  - Ô dán link trên cùng và nút **Mở trang** cạnh "Link sản phẩm" ở Bán hàng mở link trang Shopee, Shopee Affiliate,
    TikTok Shop, 1688 hoặc Taobao. Link rút gọn affiliate (s.shopee.vn…) không mở ở đây: mở link của chính bạn bị tính
    là một lượt bấm.
  - **Mở trang Affiliate** đi từ trang shopee.vn của sản phẩm sang trang Chi tiết Hoa hồng của nó. **Mở trang Shopee**
    đi ngược lại: tìm tên sản phẩm trên shopee.vn.
  - Trên trang sản phẩm Shopee, **Lưu sản phẩm vào dự án** còn đọc video của shop và video người mua (sau khi bạn bấm
    phát), ảnh người mua và đánh giá của người đã mua (không lấy tên). Cuộn tới phần Đánh giá trước khi bấm.
    - Video chọn được tải vào `footage\` (nguồn `shopee`, chỉ từ máy chủ video của Shopee).
    - Đánh giá chọn được thêm vào "Mô tả sản phẩm" dưới dòng "Đánh giá của người đã mua (Shopee):"; **Viết kịch bản**
      dùng chúng làm tư liệu.
- **Ảnh mẫu.** **Thêm ảnh mẫu…** nhận tối đa 10 ảnh mẫu. **Kiểm định khớp mẫu** dùng AI đọc ảnh bạn chọn để so từng ảnh/clip với ảnh mẫu.
  - Clip lấy từ Khám phá (**Gắn vào SKU đang mở**), 1688, Taobao, Shopee hay Hàng đợi phải khớp mẫu thì mới được dựng.
  - Nếu chưa khớp, bạn phải tự xác nhận: **Tôi đã tự kiểm tra khớp mẫu, vẫn dựng**.
- **Tùy chọn khi dựng.** Mỗi tùy chọn mặc định tắt; khi tắt, video dựng y như trước:
  - **Làm sạch hình:** tự che chữ & logo, hoặc cắt khung sạch;
  - **Tự giảm nhạc khi có giọng đọc**;
  - **Tiếng gốc của clip** (0–30 %);
  - màu nền / màu chữ nổi của mẫu Bản tin, kèm cảnh báo tương phản;
  - **Nhãn CTA trên video**.
- **Hiệu ứng phụ đề.** Mặc định là **Cổ điển** (phụ đề như trước). Có thêm 4 kiểu động:
  - **Nảy sáng từng chữ:** 3–5 chữ một dòng; chữ đang đọc đổi màu và nảy nhẹ.
  - **Khung nổi từng chữ:** một khung màu chạy theo chữ đang đọc.
  - **Bật nảy từng cụm:** mỗi cụm 3–5 chữ bật nảy vào.
  - **Trượt mượt:** cụm 4–6 chữ trượt lên và hiện dần.
  - Chọn được màu chữ, màu tô sáng, vị trí (mẫu Toàn màn hình) và cỡ chữ 85–130 %. **Tự động tô màu con số & từ khóa** tô giá, con số và đơn vị.
  - Viết `**giảm 50%**` trong kịch bản để tô sáng cụm đó. Giọng đọc và file `.srt` bỏ dấu sao.
  - Viết `[chữ hiện|cách đọc]` khi phụ đề cần hiện một kiểu mà giọng đọc một kiểu, ví dụ `[Baseus|Bây sớt]`. Dùng được cả trong dấu sao: `**[169K|một trăm sáu mươi chín nghìn]**`. Phụ đề (`captions.ass`, `captions-N.srt`) hiện phần trước, giọng đọc phần sau.
  - Giá, số và đơn vị viết bằng số (`169K`, `169.000đ`, `1,5 triệu`, `15%`, `3s`, `65W`, `2000mAh`, `4K`) thì phụ đề hiện số, còn giọng VieNeu đọc thành chữ ("một trăm sáu mươi chín nghìn", "một triệu rưỡi", "mười lăm phần trăm", "ba giây", "sáu mươi lăm oát", "hai nghìn mi li am pe", "bốn ca"). Mã sản phẩm, giờ và tỉ lệ (`S23`, `1080p`, `10:30`, `16:9`) giữ nguyên. Giọng đám mây tự đọc số. Kịch bản cũ không có số và không có `[…|…]` thì đọc và hiện như trước.
  - Phụ đề động bám theo giọng đọc (đo khoảng lặng trên file giọng) và không cần thêm mô hình AI. Bản xem trước chạy đúng kiểu đã chọn.
  - Đổi kiểu phụ đề trong **Chỉnh sửa → Mẫu** thì giữ nguyên giọng đọc.
- **Gói đăng bài.** Mỗi lần tạo trong dự án có thư mục `post_package\run-…`:
  - tiêu đề A/B, mô tả và hashtag cho TikTok, Facebook Reels, YouTube Shorts;
  - `pinned_comment.txt` mang link affiliate. Link chỉ nằm ở bình luận ghim, không nằm trong mô tả.
  - **Viết bằng AI** viết lại bằng AI bạn chọn và không gửi link đi.

Agent AI (MCP, 91 công cụ) làm được cùng việc: `list_product_projects`, `get_product_project`, `create_product_project`, `update_product_project`, `verify_product_match`, `create_product_video` (với `product_project`) và `export_product_post_package`.

- **Nguồn sản phẩm qua agent** (#1303): `open_affiliate_source` nhờ app đang mở mở một trang Shopee, Shopee Affiliate, TikTok Shop hoặc TikTok Creator Center trong Bán hàng → Nguồn sản phẩm (hoặc trang tìm kiếm shopee.vn theo từ khóa). Bạn tự cuộn trang, rồi `scan_affiliate_page` quét những thẻ sản phẩm trang đang hiện vào Kho ứng viên, giống nút “Quét danh sách trên trang”. `get_affiliate_source_state` cho biết trang đang mở và lần quét gần nhất. Agent không bao giờ cuộn, bấm, chuyển trang hay gọi API của Shopee/TikTok; không mở link rút gọn affiliate. App ghi rõ trang nào do agent mở hay quét. Xem [ADR-0065](docs/adr/ADR-0065-product-first-sku-projects.md).

- `create_product_video` nhận `subtitle_style`, `subtitle_text_color`, `subtitle_highlight_color`, `subtitle_position`, `subtitle_font_scale` (0.85–1.3) và `emphasize_keywords`. Tham số nào bỏ trống thì lấy `subtitle_options` của dự án, nếu không có thì dùng mặc định.

- Khi bật tối ưu hậu kỳ, việc dựng đi qua app đang mở, nên khóa AI không bao giờ lộ cho agent.
- Xem [ADR-0065](docs/adr/ADR-0065-product-first-sku-projects.md).

### Tổng hợp nhiều video đã hoàn tất

Mở **Tổng hợp** sau **Video bán hàng**, chọn 2–30 video đã xong trong hàng đợi rồi dùng ↑ / ↓ để sắp xếp. Nhập chủ đề, chọn **Bảng thông tin** hoặc **Toàn màn hình**; tự viết hoặc bấm **AI viết mở đầu, chuyển cảnh & nhận xét**. AI dùng nhà cung cấp đã lưu trong **Cài đặt AI**, nhận chủ đề và tối đa 60 dòng phụ đề tiếng Việt mỗi phần. Hãy kiểm tra nhận xét, điểm và ưu/nhược điểm; mọi nội dung đều sửa được, kể cả mốc cắt đầu/cuối clip (giây).

Chọn giọng, tốc độ và nhạc tùy ý rồi bấm **Tạo video tổng hợp**. Nhạc chỉ phát dưới lời dẫn; các clip giữ âm thanh đã lồng tiếng. Kết quả 1920×1080 gồm `compilation.mp4`, `chapters.txt` và `description.txt` (chương + nguồn đã lưu), trong `DubFlow Output/Tong hop - <tiêu đề>/run-<id>`. Có thể hủy, mở video/thư mục và **Sao chép mô tả** khi hoàn tất. Một phần bị lỗi sẽ dừng toàn bộ bản tổng hợp và báo rõ phần đó. Xem [ADR-0046](docs/adr/ADR-0046-compilation.md).

### Phim tài liệu (đang phát triển)

Mở **Phim tài liệu** sau **Tổng hợp** để soạn một phim tài liệu tiếng Anh từ 2–5 nguồn tiếng Trung cùng chủ đề: video đã xong trong hàng đợi (dùng lời gốc và video gốc, không dùng bản đã lồng tiếng) hoặc một video kèm phụ đề `.srt`. DubFlow tách các số liệu trong lời gốc và tự quy đổi sang đơn vị Mỹ/USD kèm phép so sánh quen thuộc (tòa Empire State, sân bóng bầu dục, Boeing 747…). AI đã lưu trong **Cài đặt AI** viết kịch bản 4 hồi (Mở đầu, Vấn đề, Giải pháp kỹ thuật, Đánh giá), mỗi cảnh ghi rõ đoạn video nguồn. Số liệu không khớp nguồn hay bảng quy đổi được đánh dấu **Cần kiểm tra**, không bị xóa. Dự án nằm trong `DubFlow Output/Phim tai lieu - <tên>/run-<id>`. Trong tab **Kịch bản**, mục **Lời đọc tiếng Anh** chọn 1 trong 9 giọng Mỹ/Anh (Kokoro, chạy trên máy; lần đầu tải khoảng 370 MB) rồi tạo `narration.wav` chuẩn -16 LUFS, `captions_en.srt` và `master_audio_timeline.json` ghi mốc từng câu, cảnh, chương. Câu nào không đổi sẽ không phải đọc lại; khi kịch bản đã sửa sau lần đọc, trang báo lời đọc đã cũ. Sau khi có lời đọc, **Lập kế hoạch hình ảnh** tách cảnh các video nguồn, dò vùng phụ đề gốc để phóng/dịch khung tránh nó và chia mỗi cảnh thành các lát 3–4,5 giây lấy từ đoạn nguồn kịch bản gợi ý, xen kẽ góc máy giữa các nguồn (cùng một nguồn thì cách nhau ít nhất 8 giây, không dùng lại một đoạn). Mỗi cảnh hiện các lát để xem thử. **Dựng bản nháp** ghép các lát theo kế hoạch với lời đọc thành `documentary.mp4` (1080p, 30 fps, bỏ tiếng gốc, một tông màu chung, đẩy chậm Ken Burns cho cảnh dài), kèm `description.txt` (chương YouTube và nguồn) và `source_credit.json`; màn hình credit cuối chỉ chèn khi bật tùy chọn. Xem bản nháp ngay trong trang hoặc mở thư mục. Bấm **Chỉnh sửa** để mở bản nháp trong trình chỉnh sửa: phụ đề tiếng Anh nằm ở **Phụ đề**, các thẻ số liệu/lower third AI viết được đặt sẵn ở **Chữ** đúng lúc đọc, còn **Âm thanh** dùng để thêm hiệu ứng và nhạc nền. **Xuất sang CapCut** (đóng CapCut trước) tạo dự án `DubFlow - <tên>` ở đầu danh sách Projects của CapCut PC 9.x: mỗi lát cắt là một clip riêng, lời đọc ở rãnh âm thanh; phụ đề tiếng Anh nhập từ `captions_en.srt`. Ở mục **Bản nháp** chọn có in thẻ số liệu/tên địa điểm (mặc định bật), in phụ đề tiếng Anh lên hình (mặc định tắt, vì YouTube nhận `captions_en.srt`) và nhạc nền: nhạc tự tạo theo không khí từng chương (mặc định), file nhạc của bạn, hoặc không có; nhạc tự giảm khi có lời đọc. Khung hình đổi được ngay trong mục thông tin dự án mà không phải đọc lại lời hay quét lại phụ đề; các lát cắt đã chọn tay vẫn được giữ khi lập lại kế hoạch. Nguồn cũng có thể là video thường không kèm phụ đề: DubFlow tự nhận dạng lời gốc khi tạo dự án (vài phút mỗi video), không cần xử lý Vietsub trước. Mục **Kết nối Claude (MCP)** có sẵn lệnh `claude mcp add` và cấu hình Claude Desktop để Claude tự làm trọn một phim (tìm và tải video, tạo dự án, đọc dữ liệu nguồn, tự viết và lưu kịch bản, tạo lời đọc, lập kế hoạch, dựng) hoặc xem dòng thời gian, đổi lát cắt, đặt nhãn tiếng Anh lên chữ nước ngoài trong hình, chỉnh nhịp, xem khung hình, dựng lại bản nháp và xuất CapCut. Xem [ADR-0049](docs/adr/ADR-0049-documentary.md).

#### Kho âm thanh thật cho phim tài liệu

Mặc định phim tài liệu dùng nhạc nền và âm thanh môi trường tổng hợp. Để có nhạc và hiệu ứng thật (20 bản nhạc theo 6 mood, 18 âm thanh môi trường, 12 tiếng nhấn chuyển cảnh, 12 âm thanh đồ họa), chạy công cụ dựng kho một lần từ thư mục mã nguồn. Đặt `--root` vào thư mục `assets` trong thư mục dữ liệu DubFlow để bản cập nhật không xóa nó:

- Tự tải từ Freesound (chỉ giấy phép CC0; cần khóa API Freesound miễn phí): đặt biến môi trường `FREESOUND_API_KEY`, rồi chạy `python scripts/build_docu_audio_library.py --fetch-freesound --root D:\Tools\DubFlow\assets`. Thêm `--dry-run` để xem trước các file sẽ chọn.
- Dùng file của bạn: đặt tên file hiệu ứng đúng tên thẻ (ví dụ `rain.wav`, `act_sub_drop.mp3`, `stat_card_pop.wav`), để nhạc trong thư mục mang tên mood (ví dụ `dark_suspense\cello.mp3` hoặc `01_hook_tension\...`), rồi chạy `python scripts/build_docu_audio_library.py --ingest-local D:\am-thanh-cua-toi --root D:\Tools\DubFlow\assets`.
- Đo lại file đã bỏ vào kho bằng tay: `python scripts/build_docu_audio_library.py --analyze-only --root D:\Tools\DubFlow\assets`.

Công cụ cần FFmpeg (`--ffmpeg` hoặc biến `DUBFLOW_FFMPEG`, có thể dùng `runtime\media\ffmpeg.exe` của DubFlow) và numpy. Ở mục **Hậu kỳ âm thanh** của trang Phim tài liệu, chế độ **Tự động theo giọng đọc** (mặc định cho dự án mới) đặt mức nhạc, âm thanh môi trường và hiệu ứng theo độ lớn giọng đọc, từng hồi và các khoảng nghỉ; mức đã dùng nằm trong `.dubflow-work\render\audio_mix_report.json`. Thiếu file nào thì DubFlow dùng âm thanh tổng hợp cho phần đó.

### Gợi ý tiêu đề & hashtag khi đăng lại
Ở video đã xong, điền mục **Nguồn & quyền** để lưu tác giả, nền tảng, link nguồn, quyền sử dụng và ghi chú, rồi bấm **Lưu**. Video tải từ link được điền sẵn link và nền tảng khi chưa có thông tin đã lưu. Thông tin nằm trong `source_credit.json` cạnh video kết quả; link nguồn không tự xác nhận quyền sử dụng.

Gợi ý đăng bài sẽ thêm dòng nguồn vào mô tả để sao chép cùng nội dung và nhắc nếu quyền sử dụng còn **Chưa rõ**. Thông tin nguồn và ghi chú không được gửi tới AI.

Ở video đã xong, bấm **Gợi ý tiêu đề & hashtag**: app tạo sẵn vài tiêu đề, mô tả ngắn và hashtag tiếng Việt từ phụ đề (không cần mạng), mỗi mục có nút **Sao chép**. Chọn **AI** (Claude hoặc Gemini) rồi bấm **Viết bằng AI** để AI viết lại hay hơn — cần khóa API của bạn, lưu một lần trong **Cài đặt AI** (Windows Credential Manager); phụ đề tiếng Việt được gửi tới nhà cung cấp đó và tính phí theo tài khoản của bạn.

### Khám phá video và footage (một lần tìm, nhiều nguồn)
Bấm **Khám phá** ở thanh bên trái. Tab đầu tiên là **Tất cả nguồn**:
- Gõ từ khóa (tiếng Việt, tiếng Trung hoặc tiếng Anh) rồi bấm **Tìm**. App tìm cùng lúc trên **Bilibili**, **YouTube** và **SkyPixel** (flycam DJI) và hiện chung một danh sách. Mỗi video ghi rõ nguồn và độ nét (4K, 2K, 1080p). Hàng nguồn phía trên lọc theo từng nguồn và cho biết nguồn nào lỗi. **Tải thêm** lấy trang tiếp của mọi nguồn.
- Tiếng Việt được tự dịch sang tiếng Trung cho Bilibili/SkyPixel và sang tiếng Anh cho YouTube.
- **Hậu tố**: bấm 空镜 (cảnh trống), 航拍 4K (flycam), 无字幕 (không phụ đề), 素材 (tư liệu), 企业宣传片 (phim doanh nghiệp)… để thêm vào cuối câu tìm; bấm lần nữa để bỏ. Với YouTube, app dùng dạng tiếng Anh (B-roll, 4K drone, no text…).
- **YouTube**: chọn chất lượng 4K, HD, mọi chất lượng, hoặc **CC** (Creative Commons: chủ video cho phép dùng lại kèm ghi nguồn).
- **SkyPixel**: tải bản MP4 1080p; giấy phép của video hiện trên thẻ sau khi thêm.
- **Tìm thêm trên trang**: Douyin, Kuaishou và Xinpianchang chỉ tìm được qua trang của chính nó. Bấm tên nguồn để mở trang với cùng từ khóa; video bạn lướt qua tự vào danh sách.
- **Xinpianchang** (phim quảng cáo, phim doanh nghiệp): lần đầu trang hiện ô xác minh kéo hình, bạn tự kéo cho khớp. Chưa đăng nhập Xinpianchang thì tải được 720p; đăng nhập ngay trên trang để tải 1080p trở lên.

Các tab từng nguồn làm được những việc khác nhau:

| Tab | Đang hot | Gợi ý từ khóa | Trang kênh (dán link kênh) |
| --- | --- | --- | --- |
| Bilibili | của Bilibili | có | có, kèm nút **Thịnh hành** |
| Douyin | của Douyin | có | có |
| Kuaishou | của Kuaishou | không | có |
| Xinpianchang | của Bilibili | không | có |
| YouTube, SkyPixel | của Bilibili | không | không |

Tab **Tất cả nguồn** dùng danh sách hot và gợi ý của Bilibili. Tích chọn video rồi bấm **Thêm vào Hàng đợi**: video được tải về và xếp vào hàng đợi như khi dán link.

### Link Bilibili / Douyin
- **Link video trực tiếp** (`.mp4`, …): dán và tải ngay.
- **Bilibili**: dán link video `bilibili.com/video/BV…`. Chưa đăng nhập, Bilibili chỉ cho tải 480p. Vào **Cài đặt › Tài khoản › Tài khoản Bilibili**, bấm **Đăng nhập**, quét mã QR bằng app Bilibili rồi bấm **Xong** để tải 1080p (tài khoản 大会员: 4K). Nếu trang báo giới hạn truy cập, đợi vài phút rồi thử lại.
- **Douyin**: lần đầu, dòng tải sẽ báo cần phiên truy cập. Bấm **Mở Douyin**, đợi trang hiện video (có thể đăng nhập nếu muốn), rồi bấm **Lưu phiên & thử lại**. Phiên được mã hóa trên máy và hết hạn sau khoảng 23 giờ.

Chỉ tải và xử lý video bạn có quyền sử dụng.

### Giọng đám mây (Vibi.pro, ElevenLabs) khi có nhiều khóa

**Cài đặt › Giọng đọc** lưu được nhiều khóa Vibi.pro và ElevenLabs. Mục **Khi có nhiều khóa** chọn cách dùng chúng:

- **Tự chọn khóa đủ credit cho cả video** (mặc định):
  - Trước khi đọc, DubFlow đếm số ký tự cần đọc (câu đã có trong bộ nhớ đệm thì không tính).
  - Số ký tự nhân với hệ số credit của model mà dịch vụ công bố, cộng dư 15 %.
  - DubFlow hỏi số credit còn lại của từng khóa, rồi đọc cả video bằng khóa đầu tiên đủ credit.
  - Giọng ElevenLabs được đọc qua dịch vụ kia (cùng giọng, cùng model) khi các khóa của dịch vụ mình không đủ.
  - Không khóa nào đủ một mình: bắt đầu với khóa còn nhiều credit nhất, hết thì chuyển khóa.
  - Mọi khóa đều hết credit hoặc lỗi: DubFlow dừng trước khi đọc câu nào nên không tốn credit. Lồng tiếng khi đó dùng giọng có sẵn.
- **Tự chọn khóa đủ credit, không đổi dịch vụ**: như trên nhưng chỉ dùng khóa của dịch vụ đã chọn cho giọng.
- **Dùng khóa theo thứ tự đã lưu**: như trước, khóa hết credit thì chuyển sang khóa sau.

Cách này dùng cho mọi công cụ có lời đọc. Mỗi công cụ có công tắc riêng trong **Cài đặt › Giọng đọc**:

- Lồng tiếng, và lời đọc phim tài liệu (tiếng Anh), như trước.
- **Bán hàng: đọc kịch bản bằng giọng đám mây**, **Tổng hợp: đọc lời dẫn bằng giọng đám mây** và **Gói đăng bài: đọc mở đầu, kết thúc bằng giọng đám mây** (tiếng Việt). Mặc định tắt: đọc bằng giọng VieNeu như trước.

Khi bật, DubFlow chọn khóa đủ credit cho mọi câu của video trước khi đọc câu đầu tiên. Ở Bán hàng, Tổng hợp và Gói đăng bài, không khóa nào dùng được thì video vẫn được làm bằng giọng VieNeu, kèm lý do. Video Bán hàng hoặc Tổng hợp được dựng lại sau khi sửa vẫn giữ giọng đã dùng lần đầu.

Agent AI (MCP):

- Hỏi số credit từng khóa bằng `get_voice_credits` (chỉ thấy 4 ký tự cuối của khóa).
- Chọn dịch vụ và khóa bằng `voice_service`, `voice_key` của `queue_dubbing_job`, `create_product_video`, `create_compilation`, `package_video` và `narrate`.
- Video đọc bằng giọng đám mây do app DubFlow đang mở bắt đầu (app giữ các khóa). Công cụ trả về mã yêu cầu; agent theo dõi bằng `request` của `get_product_video`, `get_compilation`, `get_video_job` hoặc `narrate`.

Xem [ADR-0066](docs/adr/ADR-0066-cloud-voice-key-plan.md).

### Cập nhật & quay lại bản cũ
DubFlow tự kiểm tra bản mới mỗi ngày (hoặc bấm **Kiểm tra cập nhật** ở góc dưới thanh bên trái). Khi có bản mới, bấm **Cập nhật**: app tải bộ cài đã được ký số, kiểm tra chữ ký và mã băm rồi cài bên cạnh bản hiện tại và mở lại. Bấm vào số phiên bản để xem **Phiên bản đã cài** và **Dùng bản này** nếu muốn quay lại bản trước.

### Gặp lỗi?
- Thông báo lỗi hiện ngay trong dòng video; có thể bấm **Xử lý lại với tùy chọn khác** để tạo bản mới (bản cũ vẫn được giữ).
- Báo lỗi tại [Issues](https://github.com/thanhtuyen662002/DubFlow/issues), kèm thông báo lỗi và file `job_manifest.json` / `qc_report.json` trong thư mục kết quả nếu có.

## For contributors

GitHub is the durable engineering control plane for requirements, architecture, execution state, CI evidence, risks, decisions, Issues, pull requests, and releases.

### Start here

1. `AGENTS.md` — engineering constitution and non-negotiable invariants.
2. `docs/PRODUCT_SYSTEM_DESIGN.md` — product, UX, backend/frontend and AI pipeline design.
3. `docs/RISK_REGISTER.md` — product + engineering kill paths and recovery rules.
4. `docs/ENGINEERING_EXECUTION_PROTOCOL.md` — Issue/PR leases, anti-stall rules and CI lanes.
5. `docs/PROJECT_STATE.yaml` — durable current project state.
6. `docs/AUDIT_BOOTSTRAP.md` — bootstrap architecture/delivery audit.
7. `docs/adr/` — accepted architecture decisions.

Agents must not begin implementation from an Epic and must not push directly to `main`.
