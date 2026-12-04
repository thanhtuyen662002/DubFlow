# ADR-0041: Product videos from product images

Status: Proposed, Issue #347.

## Context
Sellers have product photos, and often the partner's own clips. The product facts (name, price, features) are printed on the photos, so typing them into a form is slow. They want short vertical sales videos with a Vietnamese voice and subtitles, in several script variants at once.

DubFlow already has:
- the VieNeu Vietnamese voices with an optional GPU (ADR-0039);
- the bundled FFmpeg with libass;
- the session-only Claude key used by posting suggestions.

## Decision
1. **Claude reads and writes, the user decides.**
   - The desktop sends downscaled JPEG copies of the chosen photos to Claude (`claude-opus-5-5`, structured output). Claude returns the product name, price, features and audience into an editable form.
   - From the form, Claude writes 1–5 script variants. The prompt forbids inventing facts, prices, discounts or health claims, and asks for prices and numbers written as spoken words.
   - The user edits the scripts before rendering. The key stays in memory for the session, and nothing is sent without the user pressing a button.
2. **The timeline follows the voice.** `engine.dubflow.product` splits each script into sentences (at most 180 characters each).
   - It speaks each sentence once with VieNeu at natural pace (`natural_speech`, no duration fitting) and places the sentences one after another with short gaps.
   - Captions of at most 48 characters share each sentence's time in proportion to their length.
   - The video lasts as long as the narration.
3. **One "Bản tin" template** at 1080×1920, 30 fps:
   - the user's photos or clips fill the top 1080×1200;
   - a green panel below carries the product name, the captions and the price;
   - photos get a slow pan; clips are cut into segments of at most 5 seconds, in the user's order, repeated as needed;
   - optional background music the user supplies is looped under the voice at a set volume.
   - an optional background image replaces the green: one at least 1.2 times taller than wide (1080×1920) covers the whole frame under the media, any other (1080×720) covers the panel. It is scaled to cover and cropped, and the name and captions then get a dark outline (Issue #358).
   A second template, "Toàn màn hình", fills the whole frame with the media and puts the name, captions and price on translucent boxes; a background is not used there. Narration may run at 1.0, 1.1 or 1.2 times VieNeu's natural pace, and the script length asked of Claude scales with it (Issue #360).
4. **Batch.**
   - Each variant becomes `video-<n>.mp4` with its `script-<n>.txt` and `captions-<n>.srt` in `DubFlow Output\Ban hang - <product>\run-<id>`.
   - A status file reports progress to the desktop, and one variant's failure does not stop the others.
   - Sentences repeated across variants are synthesized once.
5. **Only the user's own material.** The feature takes local files the user picks. It never downloads, transforms or re-posts other people's videos.

## Consequences
- Script quality depends on the AI and on what is legible in the photos. The editable form and scripts are the safeguard.
- CPU narration takes about real time; the GPU path is used when available, with the same CPU fallback as dubbing.
- Per-sentence visuals came later with mastering (see below).

## Later changes (state at 1.2.15)

Points 1, 3 and 5 above describe the first version. They have since changed:

- **Any AI that reads images, with a saved key.** The page offers every provider that reads images:
  - Claude (`claude-opus-5-5`);
  - Gemini (`gemini-3.5-flash-lite`, falling back to `gemini-3.8-flash`);
  - ChatGPT, DeepSeek, Kimi, Grok, OpenRouter, Mistral AI, and any OpenAI-compatible server.

  The key is stored in Windows Credential Manager and shared by every settings profile (ADR-0061); the chosen provider is per profile. Nothing is sent before the user presses "Đọc bằng AI" or "Viết kịch bản bằng AI". "Đọc bằng AI" sends the pasted text and the first 8 photos.
- **Three templates.** "Chỉ chữ" shows no media: the name, one animated card per highlight (highlights appear on screen only here), and the price, over a gradient or the user's background. The background library (`<data>\backgrounds`) keeps the chosen image and crop per template in the profile.
- **Narration speeds 1.0–1.3.** The page, the editor's Mẫu tab, the host and MCP all accept 1.0, 1.1, 1.2 and 1.3.
- **Clips from Hàng đợi.** "Chọn từ Hàng đợi" adds queue videos as clips, up to the same 30 photos and clips as the page. Those can be videos the user downloaded through Khám phá or a link. The rule in point 5 therefore became a reminder on the page: "Chỉ dùng ảnh, clip và nhạc bạn có quyền sử dụng." Rights stay the user's responsibility, as for dubbing a downloaded video.
- **Mastering** (ADR-0052, ADR-0054): "Nhẹ", "Cân bằng" or "Mạnh" pick footage per sentence. They can send up to 60 keyframes to the chosen AI, and the user reviews each sentence's shot ("Duyệt cảnh") before opening the video in Chỉnh sửa. "Render lại video này" rebuilds one video in place.
- **Chỉnh sửa › Mẫu** re-renders a product video with another template, text, background, script, voice or speed into a new run beside the old one. It reuses the narration when the script, voice and speed are unchanged.
- **MCP** (`create_product_video`, #996): an agent writes the scripts itself and starts a run without the AI step or mastering.
- **SKU projects** (ADR-0065, #1108): the page keeps one product in `product.json` in its own `Ban hang - <name> [<sku>]` folder (SKU, links, scripts, photos and clips, voice, music, mastering) and saves as the user works. A render started from it is made in that folder. MCP reads and changes the same file (`list_product_projects`, `get_product_project`, `create_product_project`, `update_product_project`).
- **Product-First** (ADR-0065, #1109–#1115). Each of these is off by default and leaves the render as before:
  - reference photos and an AI match check that gates outside footage ("Kiểm định khớp mẫu");
  - Làm sạch hình (cover or crop the source's text);
  - Nguồn sản phẩm (Shopee / TikTok Shop / 1688 / Taobao pages read only on the user's press);
  - Âm thanh (ducking, clip sound);
  - Bản tin colours with a contrast check;
  - a CTA label;
  - a post package per run (TikTok, Facebook Reels, YouTube Shorts, pinned comment with the affiliate link).
- **MCP after #1115.** `create_product_video` takes the same options, and `product_project` to render into a SKU
  project. A mastering level other than off now goes through the open app, which adds the vision AI and its key.
  `export_product_post_package` returns or remakes a run's package.
