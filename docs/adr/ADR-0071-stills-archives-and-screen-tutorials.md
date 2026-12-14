# ADR-0071: Still pictures, licensed archives and screen tutorials in documentaries

Status: Accepted. Issues #1199 (stills and slice motion), #1200 (licensed archives), #1201 (screen tutorials),
#1202 (plan options) and #1203 (the Phim tài liệu page), epic #1198. Extends ADR-0049 (documentary projects, the visual plan and the rough cut) and
ADR-0062 (clean framing, hand cuts and credits).

## Context

The German-niche review left two kinds of film DubFlow could not make:

- **Everyday history, such as the GDR.** These films are told in archive photos: the Bundesarchiv collection on
  Wikimedia Commons, the Internet Archive. Each photo is shown with slow Ken Burns motion and credited.
- **Tutorials for an audience of 50 and over.** These are screen recordings played step by step, zoomed onto the button
  that matters, with large step titles and captions.

A documentary took only videos. Every footage slice got the same gentle centred push (`KEN_BURNS_ZOOM`, 4 %), set
once for the whole project. MCP could choose a slice's footage and crop, but not its motion.

## Decision

1. **A still is a source** (`stills.py`, `project.SOURCE_KINDS`).
   - **What it takes.** `create_project` and `add_sources` take a picture (`image`, or a picture's path in `video`). The
     formats are JPG, JPEG, PNG, WEBP, BMP, TIF and TIFF.
   - **What it refuses.** A short side under 240 px is a thumbnail. A picture over 150 megapixels would need gigabytes
     to decode. Either is refused.
   - **What it warns about.** A picture under 1280 px wide is used, with a note that it will look soft.
   - **The spec.** It records `kind: "still"` and the original `image`. A spec without `kind` is all videos, so every
     earlier project reads as before.
2. **The still clip.**
   - **What it is.** At intake each still gets `still.mp4` in its source folder: 8 s of the picture filling 1920×1080,
     cropped to 16:9 round its middle and coded H.264 through the usual encoder chain. It is the source's `video`.
   - **Why.** The shot, text, look and face scans, the matcher, the cut editor and `get_frame` then treat a still like
     any other source, unchanged.
   - **How long a still is shown.** The clip's 8 s are the longest a still is ever shown: the matcher uses no range of a
     source twice.
   - **No OCR.** Outside the clean framing a still is not scanned for captions or logos, since it is never framed or
     covered.
   - **Re-use.** A clip made from the same file (path, size, time) is kept.
3. **A still's words.** No speech is recognised on a picture.
   - **With a description.** The still's `description` (an archive's caption, or one the MCP client writes) becomes its
     one source line, cut to 400 characters on a word. The script can then cite the photo and use its dates and places.
   - **Without one.** The still is speechless B-roll, like a music-only video.
   - **Subtitles.** An `.srt` given as `subtitles` wins over both.
4. **The film never shows the clip** (`roughcut.still_graph`, `motion.still_graph`). A still slice is drawn from the
   original picture:
   - the part the motion crosses is cropped;
   - it is scaled so the tightest window is 3840 px wide (twice the film, so a slow move never steps a whole pixel),
     capped at 8192 × 4608;
   - it is padded to a 16:9 canvas (the padding is never shown) and converted to BT.709;
   - zoompan moves over it for the slice's frames, plus one spare frame for the rate filter;
   - then the look, the labels and the letterbox bars are applied, as on footage.

   The receipt holds the picture's path, size and time, and the graph.
5. **Motion** (`motion.py`). A motion is a 16:9 window that moves and zooms over the picture. It is either a preset
   or explicit windows:
   - **Presets.** `zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `pan_up`, `pan_down` and `none`.
     - `amount` (0–0.5, default 0.12) is a zoom's push, or a pan's zoom.
     - `focus` (`[x, y]` of the picture) is where a zoom goes in, or the middle of a pan.
     - A pan crosses at most 0.6 of its window's width or height.
   - **Windows.** `from` and `to` windows: `{x, y, zoom}`, where `x` and `y` are the centre as fractions of the
     picture, and `zoom` runs from 1 (the largest 16:9 window that fits) to 4.
   - **Easing and timing.**
     - `ease` is `smooth` (the default, smoothstep) or `linear`.
     - `start` and `length` are seconds into the slice. Before the move the slice holds the first window; after it, the
       last. A screen tutorial's quick focus zoom is `to {x, y, zoom: 2}, start 0.3, length 0.8`.
   - **How it moves.** The window's width changes at an even rate on a log scale, so a zoom feels steady. Windows never
     leave the picture.
   - **Canvas limit.** Two windows too far apart for zoompan's 10× limit are drawn toward each other until the canvas
     needs at most 9.5×.
6. **The planner's motion for a still** (`motion.auto`, `visual.still_motions`). Every still slice gets a motion in film
   order:
   - a panorama (2:1 or wider) is panned along, right and left in turn;
   - a picture as tall as it is wide, or taller, is tilted up to `[0.5, 0.4]`;
   - any other picture gets zoom in, pan right, zoom out and pan left in turn.

   All of these use 12 %. Back-to-back slices of one still in a scene are joined into one slice
   (`visual.join_stills`), so a picture gets one unbroken move, not a jump halfway.
7. **Motion is the MCP's to set** (`set_slice_motion`, the cut tools' `motion`).
   - **On any footage slice.** Any footage slice, still or video, takes a motion. On a video it replaces the planned
     push and works on the framed 1920×1080 picture. `none` holds a still; `null` gives the slice back to the planner.
   - **Kept across plans.** A motion set by hand is kept in `overrides.json` (`motions`), keyed by scene, slice and
     source. A new plan puts it back on the slice that still shows the same source, and warns about the rest.
     `reset_scene_cuts` forgets it.
   - **In hand cuts.** `edit_scene_cuts` takes `motion` per cut. A scene cut by hand keeps its motions in its cut.
   - **What MCP sees.** `inspect_timeline_state` shows each slice's motion, and each source's kind and picture size.
   - **Unchanged films.** A slice without a motion is drawn exactly as before, with the same graph and the same receipt,
     so a film without stills or hand motions is not drawn again.

8. **Licensed archives** (`archives.py`, #1200).
   - **Official APIs only.** Wikimedia Commons is searched through the MediaWiki Action API (`generator=search` in the
     File namespace, `prop=imageinfo` with the file's `extmetadata`). The Internet Archive is searched through
     `advancedsearch.php`, and an item's files and licence come from `/metadata/<id>`. No key is used. The User-Agent
     names DubFlow and nothing about the user. There is no scraping and no hidden endpoint.
     - Since #1307 the User-Agent follows the Wikimedia User-Agent policy's form, `DubFlow/<version> (<contact>)`. Its
       contact is the project's public repository link. Since 2026 Wikimedia holds a client with no contact to 10
       requests a minute per IP address, and behind a shared (CGNAT) address that limit runs out while the user waits.
       A tester got HTTP 429 at one request every 7 minutes.
   - **Reusable licences only.** A result is kept only under public domain, CC0, CC BY or CC BY-SA, ported versions
     included. A Commons licence is read from its `License` code, else its short name. An Internet Archive licence is
     read from its `licenseurl`. NC, ND, GFDL-only and unknown licences are dropped, both from searches and from
     downloads.
   - **Download.** `download_archive_item` reads the item again from the archive, so the licence never comes from the
     caller.
     - It fetches only over https, and only from `commons.wikimedia.org`, `upload.wikimedia.org`, `archive.org` and the
       Internet Archive's own servers under `archive.org`. Every redirect hop is checked.
     - A busy answer (HTTP 429 or 503) is tried once more, after the wait it asks for, up to 30 s. A decimal
       `Retry-After` such as Wikimedia's `11.000` counts as that many seconds. A failed download leaves no empty
       folder.
     - Size caps apply: 100 MB for a picture, 4 GB for a film, 8 MB for an API answer.
     - The first bytes must match the file's type, and the file is written as `.partial` and then replaced. A folder
       or file that is a link (symlink or junction) is refused.
     - The Internet Archive's best file is the one with the most pixels, an original before a derivative.
       Thumbnails, GIFs and text files are never sources.
   - **The attribution travels with the file.** `info.json` holds the title, author, platform, licence (name, URL,
     kind), description, date and page. `create_project` and `add_sources` fill a source's title, description and
     licence from it, and the licence is kept in the source's `credit`.
   - **TASL credits.** A licensed source is credited by title, author (platform), licence and link:
     - on the end card, by the licence's name;
     - in `description.txt` and the upload package, with the licence's link too.

     Public domain reads "Gemeinfrei" in a German film. `set_source_credit` sets or removes a licence by hand. Only
     a CC or public-domain licence that a download recorded is credited, so a site's own terms (SkyPixel's) are kept
     in `info.json` but never named as a licence.
   - **Restrictions.** A Commons file with personality or trademark restrictions comes back with them, and its
     download carries a warning.

9. **Screen tutorials** (`screenrec.py`, #1201).
   - **Recording.** MCP `record_screen` records with the bundled FFmpeg's `gdigrab`. It runs one recording at a time
     per server, with these actions:
     - `start`: the whole desktop, a region or one window by its title; 5-60 fps, the mouse pointer on or off, and a
       hard limit of 1-120 minutes. Each H.264 encoder from `encoders.h264_encoders` is tried in turn until one is
       still running after two seconds.
     - `mark`: one step, with a label.
     - `status`, `stop`, and `windows` (lists the open windows).

     Frames go to a Matroska file, which survives a crash. `stop` sends FFmpeg its quit key and copies the file into
     `recording.mp4`. A recording has no sound. The step marks are moved back by FFmpeg's start delay, measured up to
     the moment stop was asked. They are written to `steps.srt`: step N runs from its mark to the next one. `info.json`
     says `kind: screen`. A folder or path that is a link is refused, as for downloads.
   - **A screen source.** `kind: "screen"` is a video source with these rules:
     - Its lines are its step marks, or an `.srt` the caller gives. Its speech is never recognised.
     - The planner runs no scan on it: no shots, caption band, logos or clean windows.
     - The render fits the whole screen into the frame, on a dark slate, without crop, cover, grade or push. It only
       moves when a motion is set by hand, such as a focus zoom on a button.
     - `create_project` and `add_sources` take a recording's video as it is: the `info.json` beside it makes it a
       screen source, with its `steps.srt` and title.
     - A plain video without a sound track is not recognised either: it is a source of pictures.
   - **Steps in order.** A scene that cites ranges of a screen source shows them in order, as one piece
     (`visual.step_order`, after the matcher). The ranges play back to back at one speed that fits the narration,
     clamped to 0.5-3x:
     - A range too short for the narration holds its last frame.
     - A range too long for 3x is cut, with a warning.
     - A scene with a map or data slide keeps its plan.
     - A hand cut keeps a planned step's range and speed.
   - **Slice speed.** Any video slice can play at 0.25-4x: `set_slice_motion` `speed`, and `speed` on a cut of
     `edit_scene_cuts` and `edit_timeline_cuts`. A slice at speed s reads s times its length of its source. It starts
     earlier when that would pass its source's end, and it is refused when its source is too short. The render reads
     that range (`-t`), retimes it (`setpts`) and holds the last frame (`tpad`) before labels and motion, so they go
     on over held frames. Hand speeds are kept in `overrides.json` like hand motions. A still has no speed.
   - **STEP graphic.** `on_screen_graphic` type `STEP` is a large banner for its whole scene. It reads "STEP n" in
     yellow ("SCHRITT n" in a German film), with the instruction in white below on up to two lines. n counts the
     film's steps, unless the value is a number. The value is not checked as a figure. Chỉnh sửa lists each banner as
     one text.
   - **Large captions.** `set_render_options` `caption_size: large` burns captions at 66 px on a solid dark box, for
     an older audience.

10. **Plan options and scene graphics over MCP** (`planopts.py`, #1202).
    - **Plan options.** `set_plan_options` keeps the project's options in `plan_options.json`, and `plan_visuals`
      reads them:

      | Option | Default | Limits |
      | --- | --- | --- |
      | `fly_in` (the satellite fly-in) | true | true or false |
      | `max_slides` | null: by the film's length | 0-10 |
      | `card_slides` (number cards may become slides; the script's CHARTs always may) | true | true or false |
      | `max_routes` | 3 | 0-6 |
      | `route_look` | satellite (a vector chart offline) | satellite or chart |
      | `still_motion` | auto (`motion.auto`) | auto or a preset |
      | `still_amount` | 0.12 | 0.02-0.5 |
      | `screen_speed` (a tutorial step's range) | [0.5, 3] | 0.25-4 |

      Null gives an option back its default. Only the options that differ from their defaults are stored, and a plan
      records them under `options`. A project without any options plans exactly as before.
    - **Re-planning.** `set_plan_options` re-plans at once when the project has a plan; with `replan: false` it does
      not. Hand cuts, motions and speeds are kept. `get_plan_options` gives each option's value, default, limits and
      meaning. `inspect_timeline_state` shows the values, and `replan_needed` when the plan was made with other
      options.
    - **Scene graphics.** `set_scene_graphic` changes or removes one scene's `on_screen_graphic`, of any type. The
      saved script is checked again as `save_script` checks it:
      - A figure the sources do not support flags the scene.
      - Chart or route data that cannot be drawn becomes a number card.

      A graphic is not spoken, so the script's hash, and with it the narration, stays valid. The change is refused if
      checking again would change the narration or the scenes. Number cards, lower-thirds and STEP banners change at
      the next render. The plan is marked `replan_needed` so its maps, routes and data slides follow; `replan: true`
      re-plans at once.

      **Amendment (#1270).** A re-plan drops every hand cut, and film 11 had to clear the flag by hand after
      text-only edits. Now the flag is set only when the edit can move something the plan places:
      - a data slide's kind changes (or a scale card's weight);
      - a route appears or goes.

      Otherwise (`mcp_tools.graphic_in_place`) the scene's planned data slide or route takes the new words in
      `visual_plan.json`, keeping its backdrop, language and look. The slices stay as they are, and the result's
      `replan_needed` lists only reasons left by earlier changes.

11. **The Phim tài liệu page** (#1203). The page offers what MCP offers, through the same engine code:
    - **Sources.**
      - "Thêm ảnh tĩnh" adds a picture with a one-line description, its only source line.
      - A still, and a file DubFlow downloaded (an `info.json` beside it), is prepared by the engine's `source`
        command, `intake.prepare_source`, as `add_sources` prepares it. That gives a still's clip, a recording's steps,
        and an archive file's credit and licence.
      - Plain files and DubFlow jobs are prepared as before.
      - The project's source list names stills, screen recordings, creators and licences.
    - **Kho ảnh/video có giấy phép.** The `archive-search` and `archive-download` commands call `archives.search`
      and `archives.download`, as `search_archives` and `download_archive_item` do. A file is saved in
      Videos\DubFlow Sources and added with its credit.
    - **Plan.**
      - Each slice shows its motion, its speed and a step's hold.
      - The cut editor sets a still's motion preset (keeping the planned strength) and a footage cut's speed
        (0.25-4). A cut sends only what was chosen there, so a planned step keeps its speed and hold.
    - **Options.**
      - "Phụ đề cỡ lớn" sets `caption_size`.
      - "Tùy chọn kế hoạch" sets `fly_in`, `max_slides`, `card_slides`, `max_routes`, `route_look` and
        `still_motion` through the `plan-options` command. It also says when the plan was made with other options
        or after a scene graphic changed.
    - **Script.**
      - The editor offers `STEP` (Bước hướng dẫn); Chỉnh sửa shows it as one banner text.
      - The page's AI writes `STEP` under `intake.STEP_RULES`, word for word, and learns which sources are screen
        recordings or stills.
      - A project of plain videos asks the AI exactly as before.

## Consequences

- An archive-photo film can be made from pictures alone. Its stills are credited like any source (`creator`, `url`),
  and an archive file also by its licence.
- Searching and downloading need the archives online. Tests use recorded answers, and a film never needs the
  network once its files are downloaded.
- The writers' numbers come from the code (`stills.MIN_SIDE`, `MAX_PIXELS`, `motion.PRESETS`, `STILL_AMOUNT`,
  `MAX_AMOUNT`, `MAX_ZOOM`), and tests compare them with the MCP's descriptions.
- A tutorial can be recorded, cited and rendered over MCP alone: `record_screen`, then `create_project` with its
  `source`, a script whose scenes cite the steps and carry `STEP` graphics, `plan_visuals` and `render_rough_cut`.
- The recording needs Windows (`gdigrab`). Tests use a fake FFmpeg process; the encoders and graphs are checked with
  a real FFmpeg.
- The CapCut hand-off places a still's clip, without its motion. The rough cut and the layered Chỉnh sửa draft, which
  are built from the render, show the motion.
