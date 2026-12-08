# ADR-0071: Still pictures, licensed archives and screen tutorials in documentaries

Status: Accepted. Issue #1199 (stills and slice motion), epic #1198. Extends ADR-0049 (documentary projects, the
visual plan and the rough cut) and ADR-0062 (clean framing, hand cuts and credits).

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

## Consequences

- An archive-photo film can be made from pictures alone. Its stills are credited like any source (`creator`, `url`).
- The writers' numbers come from the code (`stills.MIN_SIDE`, `MAX_PIXELS`, `motion.PRESETS`, `STILL_AMOUNT`,
  `MAX_AMOUNT`, `MAX_ZOOM`), and tests compare them with the MCP's descriptions.
- The CapCut hand-off places a still's clip, without its motion. The rough cut and the layered Chỉnh sửa draft, which
  are built from the render, show the motion.
