# ADR-0072: Clean-plan fixes without repeats, dense slice reads, recurring tags, partial film checks

Status: Accepted. Issues #1215, #1216 and #1219. Amends ADR-0062 decisions 2 and 3, and adds a partial mode to its film check.

## Context

The Mega Project season-2 films (2026-12-09) went through `plan_visuals` → `verify_clean_plan` (fix) → render →
`check_film`. Three faults in the clean-picture pipeline cost hours of work by hand.

**Repeated footage.**
- `verify_clean_plan` blocked the text it read, then made the whole plan again.
- Each round left fewer clean windows, so the matcher fell back to its reuse tier.
- The reuse tier always starts a repeat at a window's start, so the same few seconds came back again and again.
- Results:
  - Shenzhen film (957 s, 374 slices): 144 slice pairs showed the same source frames, and one 2 s shot appeared 4 times.
  - Three Gorges ship lift: 81 pairs. Sichuan–Tibet: 36 pairs.
- A full re-plan also moved slices that had already been read as clean, so each round read them again.

**Text that comes and goes.**
- Bilibili uploads often flash an uploader's tag, a channel logo or a date stamp only part of the time
  ("小胡航拍平陆运河 bilibili", "央视新闻", "广西新闻", "2026.10.05").
- The whole-source scan (2 samples a second) treated a mark as a logo only when it was present in 12% of the samples.
  An intermittent tag was therefore avoided only where a sample happened to catch it.
- A slice was read at 4 frames a second, so a tag shown for half a second got at most two frames.
- What reached the Pinglu render (check_film, 69 overlay reads), mapped back to the plan the film was rendered from:
  - five slices were hand replacements (`replace_timeline_clip`) that had no crop: the scan knew no crop that cleared
    their text, so they showed the full frame, watermarks and all, and nothing said so;
  - two were automatic slices with a tag at the crop's edge, read in none of their 10 frames.
  - The season's own re-check of 36 slices that "carry such text" ran `check_clean_window` without the slices' crops,
    on the full frame. Inside their crops, the plan's reads were clean in every frame.

**Every re-check reads the whole film.**
- After a few slices change (`replace_timeline_clip`, `edit_scene_cuts`, a fix round), the new render can only be
  checked with a full `check_film`: 3–3.5 hours for a 16-minute film on a busy PC.
- Everything outside the changed slices is the same picture as in the last check.

## Decision

1. **A fix replaces only the slices that read text, and never with footage another slice shows.**
   - `verify_clean_plan` (fix) still blocks the stretches it read (`clean_blocks.json`). It then runs `plan_visuals` in
     repair mode (`visual.run(..., repair=[{scene_id, index}])`).
   - Repair mode prepares the sources exactly as a plan does: cached scans, clean windows with the new blocks, looks,
     faces and subjects. It then hands the saved plan to `matcher.repair`.
   - `matcher.repair` walks the plan in film order. Each named slice gets new footage at the same place and of exactly
     the same length. The rules are the plan's own:
     - one shot per slice;
     - the shot rules, which now also count the slices after it (`_Around`);
     - subject, people and sharpness ranking.
   - The new footage keeps `REUSE_MARGIN` = 1 s of source time away from every other slice of the plan, the dirty
     slice's old footage included.
   - Its passes are, in order: strict, soft, a revisit 60 s away, a revisit sooner, then another subject or a presenter.
     There is never a reuse pass and never a slice across a cut.
   - When nothing fits, the slice is kept as it was and reported in `kept`. Later rounds do not try it again.
   - Every other slice of the plan is left byte for byte as it was, so the next round's reads come from the cache.
   - Only planned footage of a video source is replaced. Generated pictures, hand-picked slices, stills and screen
     recordings are left alone; hand-picked slices are only reported, as before.
   - The result adds `replaced` (from → to, with any flags) and `kept`.
   - The same repair is open to MCP for chosen slices (#1219): `plan_visuals {replace: [{scene_id, index}]}` replaces
     only those and re-plans nothing else. A requested slice it cannot replace (unknown, a generated picture,
     hand-picked, a still or screen source) is listed in `skipped` with why. The server's instructions prefer it to a
     hand pick with `replace_timeline_clip`.
2. **Fresh footage keeps a margin in `plan_visuals` too.**
   - The strict passes take only footage at least `REUSE_MARGIN` from every slice already placed. The exception is the
     slice just shown, whose end may be continued frame to frame.
   - When the plan's last-resort reuse tier must repeat footage, a repeat may also start where an earlier use ends.
     The ranking prefers the stretch shown the fewest times on average, so repeats spread over the footage instead of
     landing on one window's first seconds.
3. **Slices are read densely.**
   - A slice under 3 s is read at every frame, at most 30 a second: a 50 or 60 fps source is read at every other frame.
     This uses an FFmpeg `select` on the frame times with `-fps_mode passthrough`, so no frame is read twice.
   - A longer slice is read at 6 frames a second.
   - A tag shown for 0.5 s is on at least 14 read frames of a short slice and 2 of a long one, at any phase.
   - The read cache recipe goes to `crop-read-v2`, so slices read sparsely before are read again once.
   - `check_clean_window` stays at 4 frames a second; its windows are up to 120 s long.
   - Screen recordings are not read: their text is what they show.
4. **Recurring tags in the whole-source scan.**
   - `clean.recurring` finds text at one spot that appears in at least `RECUR` = 3 separate stretches (samples less than
     `RECUR_GAP` = 4 s apart are one stretch).
     - "One spot" means the same line and height, overlapping across at least half the narrower box.
     - Only spots near an edge or corner count: not the centred caption band, not the middle of the frame, not a big
       area.
   - Every clean window of the source keeps its crop away from such a tag, also where no sample saw it. The most
     frequent tags are placed first.
   - Where no crop within the zoom cap can also keep a tag out, the windows are cut `TAG_PAD` = 2 s around each of its
     appearances instead.
   - `crop_for_span` (hand cuts in the clean framing) applies the same rule, so a hand cut near such an appearance is
     not clean.
   - The windows recipe goes to `clean-windows-v3`, so windows are recomputed from the cached scans. The scan itself is
     unchanged.
   - `find_clean_windows` lists the tags it found (`recurring_tags`).
5. **A hand pick that cannot be cleaned says so.** In the clean framing, `replace_timeline_clip` returns a `warning`
   when no crop is known to clear the text of the chosen stretch, because the slice then shows the full frame.
6. **`check_film` can re-check only what changed** (#1216).
   - Every check now stores in `check.json` what it saw (`basis`) and when (`checked_at`):
     - one mark per slice: a hash of its whole entry in the plan (source, start, end, crop, kind, time and the rest);
     - one mark for what lies over the whole film: the script hash, the plan's graphics, the render options that draw
       on the picture (graphics, captions, caption size), the film's own words, the narration and film lengths.
   - `only_changed: true` compares the render's plan with the project's newest saved check that has a `basis`, of any
     render. The slices whose mark is new are the changed ones; `slices: [{scene_id, index}]` adds chosen slices (and
     implies `only_changed`).
   - The frame checks (flashes, text, read, bars, blur) then read only `AROUND` = 1 s either side of each changed slice
     and answer for `EDGE` = 0.5 s of that; the rest is context (a cut needs the frame before it, a reading its
     neighbours 0.4 s away). Windows less than a second apart are read as one.
   - Each window is decoded from an exact seek half a frame before its first frame, so frame times stay on the film's
     own 30 fps grid; FFmpeg's scene-cut times are counted from that same seek.
   - The report is merged: the earlier findings stand outside the re-checked spans and the new ones inside. A finding
     shorter than 0.5 s (a flash, a reading) goes by its middle; a longer one (a bar, a blur run) is cut at the span's
     edges. Blur judges only the changed slices, against the film's sharpness from the earlier check.
   - The merged report becomes the next basis, so the following `only_changed` compares with it.
   - Continuity is read from the plan, so it always covers the whole film.
   - The whole film is checked instead, and `full_because` says why, when:
     - there is no saved check with a basis (checks from before this change have none);
     - the whole-film mark changed;
     - a chosen frame check is missing from the earlier report;
     - the re-checked spans would cover more than `PARTIAL_MOST` = 60% of the film.
   - The full check stays the default.
   - ADR-0075 (#1233) adds a check against another, already-checked render (`baseline`): a German version against
     its English film, a final render against its `qa` render, with findings mapped across CTA inserts.

## Consequences

- Fix rounds are much cheaper after the first read: only replaced slices are read again.
- A film whose sources run out of unused clean footage keeps a few dirty slices (`kept`) instead of filling up with
  repeats. The note says to add sources or to pick by hand.
- The first `verify_clean_plan` after the update reads every slice again, now densely. That is roughly four times the
  frames of the old read, mostly in slices under 3 s.
- Plans made after the update can differ slightly:
  - fresh footage keeps the 1 s margin;
  - the windows of sources with recurring tags are a little more zoomed, or shorter.
- Existing plans are unchanged until they are planned or fixed again.
- A partial re-check after a fix round reads a few percent of the film instead of all of it.
- It trusts that a slice whose plan entry did not change renders to the same frames. A change of encoder settings or of
  something outside the plan and the whole-film mark (a new FFmpeg, say) needs a full check.
- `check.json` gains `basis` and `checked_at`, and `partial` after a partial check. The
  contact sheets of a partial check cover the merged findings; text boxes are drawn only for intervals read this time.
- No durable schema changes:
  - the plan's slices keep their fields;
  - `clean_blocks.json`, `clean_checks.json` and `clean_windows.json` keep their shapes;
  - the visual status file may carry a `repair` report.
