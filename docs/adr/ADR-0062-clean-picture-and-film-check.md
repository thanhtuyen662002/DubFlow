# ADR-0062: Clean picture framing, crop-window reading and the film check

Status: Accepted. Issue #1062.

## Context

Four Mega Project documentaries (2026-12-02) were rejected for two reasons:

- Chinese text stayed visible in the picture: burned-in subtitles, faint credits wandering across the frame, disclaimers
  on the bottom rows, sliding titles, archive labels (资料), subtitles that start in the middle of a shot.
- The blur covers that hide captions looked patchy.

The films were re-cut by hand, outside DubFlow, with sandbox tools. Each slice got its own free 16:9 crop (position and
zoom up to 1.3x) that keeps every piece of text out of the frame. Each crop window was then read at source resolution,
and each render was checked frame by frame for flash frames, text and black bars.

That work also showed gaps in DubFlow itself:

- 15 sources are too few to fill a film with text-free footage.
- `{"planned": i}` failed on the satellite map.
- Slices were cut one frame off at some joints.
- Every render replaced the only copy of the film.
- Sources had no known creator for the credits.

## Decision

1. **A fourth framing preset, `clean`.**
   - A slice in this framing shows its own window of the source, `crop = [x, y, size]`, as fractions of the source's
     largest centred 16:9 rectangle. Zoom is `1/size`.
   - The zoom is capped at 1.3, or up to 1.5 when the source is wide enough to stay sharp at 1080p (`clean.zmax_for`).
   - **Amendment (#1271).** The Artemis film's 4K NASA sources were cropped at 1.36–1.5x, past the channel's 1.3.
     The plan option `max_zoom` (default 1.3, from 1.0 to 1.5) now caps every crop: the clean windows, the crops
     the plan and hand cuts fill in (`visual.zoom_cap`), and saved windows past it. A sharp source still never goes
     past what `clean.zmax_for` allows.
     - A source with no clean window under the cap is reported with how close its sharpness would let it zoom
       (`zmax_source` in its framing, and the plan warning).
     - A crop given by hand past the cap is kept, with a `zoom_warning`.
   - Nothing in this framing is covered or blurred.
   - `visual_plan.json` slices, hand cuts (`edit_scene_cuts`, `edit_timeline_cuts`) and replaced slices
     (`replace_timeline_clip`, the overrides file) may carry `crop`. A slice without `crop` keeps the old behaviour, so
     existing plans and the other presets render unchanged.
2. **Clean windows from a whole-frame scan.**
   - The PP-OCRv4 detector scans each source twice a second at 960 px. Bright and dark rows and columns give its
     letterbox and pillarbox bars (`picture_box`). The bundled FFmpeg has no cropdetect.
   - Per camera shot, the stretches a single crop within the zoom cap keeps clear of text, persistent logos and bars
     become the source's clean windows: `sources/<id>/clean_scan.json` and `clean_windows.json`, both cached and keyed.
   - In the clean framing, the matcher only cuts inside these windows (`Source.clean`), and each slice takes its window's
     crop.
3. **Reading what a window shows.**
   - A new PP-OCRv4 recogniser (`ocr/recognize.py`, numpy and onnxruntime only) reads the detected text. Its model
     profile is `production-ocr-rec-v1`, downloaded on first use from a pinned revision.
   - `verify_clean_plan` reads every footage slice inside its crop, four frames a second at source resolution.
   - It blocks the stretches that read text for their source (`clean_blocks.json`) and plans again, for a bounded number
     of rounds. Hand-picked slices are only reported.
4. **The film check (`check_film`).**
   - It runs on a render and looks for four things:
     - flash frames, as scdet cuts less than 0.45 s apart. Three or more such short shots back to back are a
       timelapse's or hyperlapse's cadence, reported as `steps` and not a fault (#1066: in the ep02 test render a tunnel
       hyperlapse and a truss timelapse gave 43 of its 44 flashes);
     - since #1299, before a short shot's cut counts, the frame after it is compared with the frame before it
       (`filmqa.coherence`). Both frames are grey at 192 × 108 px. Each detailed 12 px block of the frame after is
       looked for within 16 px in the frame before. When half the blocks or more are found, the camera moved and there
       was no cut; the cut is listed in `camera_moves` and left out of flashes and steps. EN 14's 25 fps drone flight
       through a steel truss repeats a frame every 0.2 s at 30 fps, and the jump after each repeat passed scdet's
       threshold. It gave flashes at sc_030/031 and three step runs in the shipped film. Those jumps found 0.56 to 0.9 of
       their blocks. True cuts in EN 13, EN 14 and the Shenzhen film found at most 0.19, and a continuation of one
       source shot found 0.28. A run of steps is judged as a whole. It goes away only when no short shot is left, and
       otherwise it stays one run. The Shenzhen film's time-lapse at 407 s found 0.41 to 0.59 of its blocks. Taking
       away only the cuts over the line would have left pairs of short shots there, which would be flashes. Only the
       frames either side of a short shot's cuts are read. Frames that cannot be read keep every cut;
     - text on any frame, with the detector run on every frame at 640 px;
     - text read at 1080p, each reading classed by the frames 0.4 s either side: `overlay` (same words, same place, the
       picture moving), `physical`, `unsure`, or `intended` (the film's own cards, labels and credits);
     - black bars.
   - The map and data slides are skipped, and so is the end card.
   - The cuts come from FFmpeg's log, with one filter chain over a change of colour tags (`-reinit_filter 0`, #1084). Up to
     1.2.13 they came from a `metadata` file, which FFmpeg emptied whenever it rebuilt the filters at such a change: on
     Tập 3, whose BT.601 slices changed the tags, the check saw 26 of 130 cuts.
   - Results and contact sheets go to `<run>/qa/<film>/` (`check.json`).
5. **Smaller fixes found on the way.**
   - Slices seek on the 30 fps frame grid (`roughcut.seek_time`), so a joint never repeats or drops a frame. The roughcut
     recipe goes up to `docu-roughcut-v8`, which re-renders each slice once.
   - A cut may keep a planned generated picture (the map) by index.
   - `add_sources` grows a project to 40 sources (`MAX_POOL`), 80 since #1229 (ADR-0074). New projects still start
     from 2–15.
   - `render_rough_cut save_as` keeps a render as `renders/<name>.mp4`, with its plan, options and mix report.
   - `download_video` records the uploader with the file (Bilibili owner, YouTube channel by oEmbed, SkyPixel user).
     `create_project` and `add_sources` read that record, and `set_source_credit` sets the uploader by hand.
   - `export_upload_package` builds the YouTube folder. It never refuses over credits (owner, 2026-12-03, #1070): a source
     the film shows without a recorded creator is listed in FOOTAGE by its title, platform and link, with no name and
     never a placeholder such as "Unknown", and the result returns it in `credit_missing` as a warning. A source the
     render shows that the project no longer lists is never dropped: FOOTAGE lists it by the title kept in its
     `source_context.json`, `credits.json` marks it `in_project: false`, and the result returns it in
     `sources_not_in_project` with a warning to add the source back or re-render.
   - Nor does it refuse over the description's length (#1244). Licensed stills are credited in full (title, author,
     licence with its link, source link), so a film with many of them can pass YouTube's 5000 characters: the ITER
     film's FOOTAGE alone was 7,158. Then the description lists each credit group once, `• Creator (Platform, licence)`
     (grouped by creator, platform and licence; a source without a creator by its title), under a heading that points
     to the pinned comment. `youtube_upload/05_pinned_comment.txt` holds the full lines, for the user to post under the
     video and pin, and the result says `credits: "compact"` with `pinned_comment_chars`. A comment over YouTube's
     10,000 characters is a warning; only a description still over 5000 in this form is refused. A package that fits
     removes a `05_pinned_comment.txt` left by an earlier one.

## Consequences

- The desktop app offers the preset as "Khung sạch (cắt bỏ chữ, không che)". Planning in it needs the OCR model, as the
  other presets' caption scan does.
- Switching to or from `clean` asks for a new plan.
- Old plans, old projects and the three earlier presets are unchanged.
- The new caches live in the run's work folder and can be deleted at any time.
- The first render after the update re-encodes every slice once, because the recipe changed.
- The recogniser adds a 10.9 MB model, downloaded the first time a crop window or a film is read.
- Not done here:
  - a layered Chỉnh sửa draft built natively from a render (music per act, ambience, SFX cues, cards as text);
  - better subject matching in `plan_visuals`.

## Follow-up

ADR-0064 (#1072) makes the plan subject-true, smooth and sharp:

- each camera shot is shown once, so there are no A/B/A splits or jump cuts;
- another subject's footage stays out of scenes that do not name it;
- soft, upscaled or blocky clean windows rank last.

`check_film` gains `blur` and `continuity`. The clean windows of this ADR are unchanged; `find_clean_windows` now
also says how each one will look at 1080p.

ADR-0072 (#1215) changes how `verify_clean_plan` fixes a plan:
- it replaces only the slices that read text, never with footage another slice shows;
- it reads each slice densely;
- the clean windows keep away from tags that come and go.

ADR-0072 (#1216) also lets `check_film` re-check only the slices changed since the last saved check
(`only_changed`, `slices`), merging its findings into that check's report.

ADR-0075 (#1233) lets `check_film` check a render against another, already-checked render (`baseline`), classes
readings inside the film's own drawn words as its own, and reports the engine's English words on a German film.
