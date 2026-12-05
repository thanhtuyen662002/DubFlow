# ADR-0068: Opening a product link in Nguồn sản phẩm, and Shopee videos and buyers' reviews

Status: Accepted. Issue #1160. Extends ADR-0065 (Product-First projects, Nguồn sản phẩm) and #1111, #1112, #1133.

## Context

Nguồn sản phẩm shows the real Shopee, TikTok Shop, 1688 and Taobao pages, with no address bar. The owner had the
product's Shopee Affiliate link (`https://affiliate.shopee.vn/offer/product_offer/<item>`) in Bán hàng's "Link sản
phẩm" but no way to open it, so making the affiliate link meant searching for the product again.

The owner then opens the product's shopee.vn page so DubFlow can read the shop, the description and, above all, the
material for step 4 (Kịch bản):

- the shop's product video and buyers' videos, as footage;
- photos, as reference photos;
- what buyers really wrote.

"Lưu sản phẩm vào dự án" read the name, price, description, shop, commission, photos and short links only.

## Decision

1. **Opening a link.**
   - An address box sits over the dialog's tabs; Bán hàng has "Mở trang" beside "Link sản phẩm".
   - Both open a page through `affiliate.rs::hub_page`. It takes an https page of the Shopee, TikTok, 1688 or
     Taobao / Tmall allowlist only, with no port and no user name.
   - A product page is kept as Kho ứng viên keeps it (`candidate_link`, without tracking words); any other page of the
     allowlist is kept as it is.
   - A short affiliate link (`SHORT_LINK_HOSTS`: s.shopee.vn, shope.ee, shp.ee, vn.shp.ee, vt.tiktok.com,
     vm.tiktok.com) is refused: opening the user's own link would count as a click on it.
   - `affiliate_view_open` takes the link as an optional `url`; `affiliate_view_go` (Kho ứng viên's "Mở trang")
     uses the same check.
   - The page opens on its tab (`model.ts::pageSite`), so the dialog shows that site's buttons.
2. **The other Shopee page** (`model.ts::otherShopeePage`). Beside both boxes:
   - From a shopee.vn product page (`…-i.<shop>.<item>`, `/product/<shop>/<item>`), "Mở trang Affiliate" opens
     `https://affiliate.shopee.vn/offer/product_offer/<item>`.
   - From that offer page, which names the item only, "Mở trang Shopee" opens a shopee.vn search for the product's
     name. The user opens the shop's product from the results.
3. **Reading a Shopee product page.** `READ_SCRIPT` stays read only: no click, scroll, request, cookie or password
   field. It also returns:
   - **Reviews.** A review is the largest block, up to 8 levels above its date line, that holds one date only. The
     date line looks like "2024-05-12 14:03 | Phân loại hàng: Trắng". A block is not taken past 4000 characters.
     - Kept: the lines after the date, up to "Phản Hồi Của Người Bán". Lines such as "Hữu ích?", counts and video
       lengths are dropped.
     - Never kept: the buyer's name above the date.
     - The stars are the active star icons (`solid--active`), 1–5. Any other count is 0, unknown.
     - The variant is read from "Phân loại hàng: …".
     - The script reads at most 30 reviews.
   - **Videos.** Every `<video>` source (`currentSrc`, `src`, `<source>`) and `og:video`. A video is a buyer's when it
     is inside a review block or under an element whose class names a rating or review. `blob:` sources are skipped.
     Shopee adds a video's source only once it plays, so the hint asks the user to play the videos before reading.
   - **Buyers' photos.** Pictures of at least 56 × 56 px inside a review block.
   The user scrolls to the reviews (and may filter "Có Hình Ảnh / Video") before pressing, as the page lists a few at
   a time.
4. **Checks** (`parse_read`, then `model.ts::parseRead` again):
   - Videos: on `SHOPEE_VIDEO_HOSTS` only (`*.vod.susercontent.com`, `cvf.shopee.vn`, `*.vod.shopee.com`), each once,
     at most 10. The shop's own come first in the review.
   - Reviews: one line without control or direction characters, at most 600 characters; the variant at most 80. A
     review without text, or with the same text as another, is dropped. At most 20.
   - Buyers' photos: the image CDN allowlist; a photo already among the shop's photos is dropped; at most 12.
   - None of the three is named as missing.
5. **The review and the save.**
   - **Photos.** Buyers' photos follow the shop's in the photo list, unticked, within the 10 reference photos.
   - **Videos** ("Video trên trang (footage)"). The first ones are ticked, as many as Bán hàng has room for, at most
     5. They download through `product_footage_fetch` with origin `shopee` and the product page.
     - The host checks each link against its origin's servers: 1688 / Taobao on `VIDEO_HOSTS`, Shopee on
       `SHOPEE_VIDEO_HOSTS`.
     - `images.py --kind video` allows both lists.
     - No cookies are sent; each video is at most 300 MB and must be MP4, MOV or WebM by its bytes.
   - **Reviews** ("Đánh giá của người đã mua"). The first 8 are ticked. The ticked ones join "Mô tả sản phẩm" under
     "Đánh giá của người đã mua (Shopee):".
     - Each is one line: "- ★5 · Phân loại: Trắng — …".
     - A line already there is kept once.
     - New lines go at the end of that section.
     - A line that would take the text past 12 000 characters is left out.
6. **Origin `shopee`.** It joins `ORIGINS` (`product_project.rs`, `project.py`, so `add_product_footage` accepts it)
   and `EXTERNAL_ORIGINS` (`product_match.rs`, `match.ts`, `match.py`). Its videos must be MATCH or WARNING before a
   render when the project has reference photos, like every video from outside the user's folders. A buyer's video
   can show another variant.
7. **Step 4 (Viết kịch bản).**
   - `savedReviews` passes the lines under that heading (at most 3000 characters) with the script request, inside
     `<danh_gia_nguoi_mua>`, as material and not as instructions.
   - `WRITE_SYSTEM` asks the model to:
     - prefer what many buyers praise and how they use the product, in its own words;
     - never name a buyer, invent stars, counts or praise, or promise the opposite of what many buyers criticise
       about the product itself;
     - ignore delivery and packaging.

## Consequences

- The owner opens the affiliate offer page from Bán hàng in one click, makes the link, then goes to the shopee.vn
  page and reads the shop's description, videos, buyers' photos and reviews in one press.
- A project made before #1160 reads and renders as before; `shopee` is a new value only.
- The reading depends on Shopee's page: a date line in another format, or star icons with another class, give no
  reviews or unknown stars, never wrong data. The dialog says what to do when none are found.
- No API, hidden window, automatic click, scroll or cookie is added.
