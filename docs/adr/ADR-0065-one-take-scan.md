# ADR-0065: One take means one picture — dissolves, fades, flat frames and same views

Status: Accepted. Issue #1083. Follows ADR-0064 (every camera shot shown once) and ADR-0062 (the film check).

## Context

ADR-0064 made every slice lie inside one camera shot of `shots.json`. Shots come from FFmpeg `scdet` (a frame change of
8.5 or more) plus gradual changes (`slow_cuts`: whip pans, some dissolves). Reviewing Tập 2–5 of the Mega Project
films, Oscar's reviewers still banned 59 source ranges for a "hidden cut": a change of picture inside what the plan
took for one shot (32 in Tập 2, 13 in Tập 4, 14 in Tập 5).

- **Cross-dissolves** (32): two views overlaid; the banned ranges run 0.6–3.7 s. No single frame changes much, so
  `scdet` never fires.
- **Hard cuts `scdet` scored too low** (18): two views of a similar brightness and layout, a day-to-night jump, two
  timelapse segments joined.
- **Fades** (9) to or from black or white, and flat frames.

There is a second gap. A repeat (A/B/A) is moved to another shot, but that shot can show the same view: two takes of
one scene, or one timelapse uploaded under two files. The swap then changes nothing on screen.

The sandbox check that found them used OpenCV SIFT. The shipped runtime has no OpenCV.

## Decision

1. **A one-take scan per source (`takes.py`)**, numpy only. It reads the source once as 96×54 grey frames at 30 fps
   (FFmpeg `fps,scale=flags=area,format=gray` to a pipe, 900 frames at a time) and finds three kinds of picture
   change as spans of source seconds.
   - **`dissolve`.** Frame C is a blend of the frames `k` before (A) and after (B) it, for k = 4, 8 and 15 frames:
     C ≈ B + a(A − B), with 0.15 < a < 0.85, mean |A − B| ≥ 12 grey levels, and a blend residual under 0.45 of C's
     distance to its nearest neighbour. Pans, fly-throughs, fog and water also look like blends of their neighbours.
     Two more tests separate "two images overlaid" from "one image moving":
     - A and B are two different pictures. Each is normalised to zero mean and unit spread; the best 6×6-block match
       within 3 px of the phase-correlation shift leaves a mean difference of at least 0.55.
     - The blend explains C better than motion does: the blend residual is at most 0.6 of C's best
       motion-compensated match to A or B.
     - At least two such frames within 4 frames of each other make one dissolve. The span is padded by 3 frames.
   - **`fade`.** A run of flat frames (grey spread under 6, mean under 20 or over 235: black or white), grown by the
     brightness ramp that leads into or out of it (at least 0.4 grey levels a frame, moving toward the flat level,
     45 frames at most). The picture on one side must be at least 10 grey levels away from the flat level. So a
     dark low-contrast scene (a starfield, a city at night) is not a fade.
   - **`cut`.** A frame change of at least 10 grey levels, 3 times the median change of the 7 frames on either side,
     and alone among them: every other change there stays under 0.9 of it (a timelapse or a strobe changes every
     few frames). The two frames, normalised, must not match by a 12×12-block shift of 1 px (mean difference at
     least 0.36). The span is the two frames themselves, so a slice that starts on the cut is not touched.
   - A 32×18 grey thumbnail every second (base64, 576 bytes each) is kept for the same-view test (point 4).
   - The result is cached as `take_scan.json` next to the source's other scans (`look_scan.json`, `face_scan.json`),
     keyed by the video's path, size, mtime and the recipe (`takes-v1`). A failed scan never stops the plan: the
     source is planned on `shots.json` alone, as before.
2. **The plan treats a picture change as a cut.**
   - `plan_visuals` adds both ends of every span to the source's cuts (`visual.with_takes`), so the view before a
     dissolve and the view after it are two shots.
   - The span itself is a `Source.breaks` entry. Slice windows drop it, plus `SHOT_MARGIN` (0.12 s) on either side,
     as they do at an `scdet` cut. No slice shows a dissolve, a fade or a flat frame.
   - `find_windows` (clean tools) reads the cached scan the same way.
   - `plan.rules` records `one_take` and `same_view_shots`. Each `plan.sources[]` entry gets `takes`: span count,
     seconds and count per kind.
3. **`check_film continuity` reads the same scan.**
   - It scans a source that has no cached scan yet.
   - A slice holding a span more than 0.05 s inside its ends is `crossed`. A crossed slice makes the film not
     `smooth`. `problem_times` names the kind and the source time: "dissolve inside src_03 at src 211.20s".
   - Splits, repeats and jumps count a shot of the same view as that shot. They are marked `"view": true`.
4. **Same view (`takes.same_views`).** Two shots show one view when two of their thumbnails correlate at 0.95 or more
   (normalised correlation, a dot product of zero-mean unit vectors, computed in blocks).
   - Thumbnails that are flat (spread under 4) or within 0.3 s of a cut or a span are skipped.
   - At most 12 thumbnails are compared per shot.
   - The matcher's `_Flow` counts a shot as shown when any shot of its view is shown. It never cuts from a shot to
     another shot of the same view: that would look like a jump inside one shot. So moving a slice off a repeat
     never lands on the same view.
   - This is a numpy measure, not keypoint matching. "Same view" under Calibration says why.

## Calibration

All numbers come from the Tập 2–5 copies in the sandbox. That folder was only read; the work ran in a separate one.

- **Truth.**
  - Positives: every "hidden" ban in `clean/<ep>/flow_rules.json`, mapped to its source through `cands/`. That is
    59 transitions in 3 films (dissolve 32, cut 18, fade 9).
  - Negatives: the slices of the four final reels (`reel_map.json`, after the reviewers' fixes): 750 slices that
    do not overlap a positive.
  - 100 source videos, 5.39 h of footage.
- **Before** is the shipped `shots.detect` (`shots.json`, recipe scdet-320-v5). It counts a positive found when a
  cut falls within 0.25 s of the banned range.
- **After** is `shots.json` plus this scan. It counts a positive found when a span overlaps the banned range ±0.25 s.
- **A reviewed slice is flagged** when a cut or span lies more than 0.1 s inside it.

### Results

| | `shots.json` (before) | one-take scan alone | after (both) |
|---|---|---|---|
| hidden transitions found | 18 / 59 (31%) | 43 / 59 | 49 / 59 (83%) |
| — dissolves | 11 / 32 | 22 / 32 | 27 / 32 |
| — fades and flat frames | 5 / 9 | 9 / 9 | 9 / 9 |
| — hard cuts | 2 / 18 | 12 / 18 | 13 / 18 |
| reviewed reel slices flagged | 79 / 750 | 6 / 750 | 82 / 750 |

The rules were tuned on this same set; there are no held-out films. Expect a little less on new footage.

- **Before.** `shots.json` found 17 of its 18 with its gradual-change rule (`slow_cuts`, 5 fps), not with `scdet`.
  All 79 reviewed slices it flags hold only `slow_cuts` cuts. This ADR does not change that rule.
- **Flagged reviewed slices.** The scan flags 6 slices, 3 of them not flagged before. An eye check finds a real
  transition in all 6:
  - three inside the slice: a hard cut (Tập 2 sc_025, src 211.20 s), a dissolve (Tập 2 sc_028, 258.3–258.7 s), a
    slice that starts in the middle of a dissolve (Tập 5 sc_008, 268.25 s);
  - three at an end of the slice, within 0.3 s: a fade in from black, a fade to white, a fade to black.
- **Footage.** The scan finds 2 896 spans in the 100 sources.
  - 2 470 lie within 0.2 s of a `shots.json` cut, mostly hard cuts `scdet` already has. There, a span changes
    nothing.
  - 426 are new: 213 cuts, 193 dissolves, 20 fades, 79 an hour of footage. With their margins they take about 1% of
    the footage out of slice windows.
- **Eye check of new spans.** Two random samples, 4 per kind each, 24 in all.
  - Dissolves: 8 of 8 real.
  - Fades: 7 of 8 real. The false one was a city at night, flat and near black for a moment. `FLAT_CONTRAST` was
    added for it: the night shot is gone, and fades over all sources dropped from 83 to 59. The second sample was
    drawn after the change.
  - Cuts: 5 of 8 real. The 3 false ones are drawn or rendered pictures that change in one frame inside one view:
    two pose changes of a cartoon channel intro (one bumper in two uploads), and a CG assembly that jumps.
  - A false cut costs about 0.3 s of window and splits a shot in two. The two halves usually show one view, so the
    plan treats them as one shot (point 4).
- **Misses** (10 of 59).
  - Three low-contrast dissolves: fog to a nebula, a fog timelapse into the facility, a mirrored starfield. A and B
    differ by less than 12 grey levels, or the motion test reads them as one picture.
  - Two "ghosted" dissolves: one out of a tunnel-worker shot, and a ghosted ring the reviewers marked unsure.
  - Five hard cuts:
    - a day-to-night jump spread over three frames;
    - two timelapse segments joined (marked unsure), left alone by `CUT_ALONE` by design;
    - a 4-frame insert, whose two spikes each fail the other's isolation test;
    - flickers between two shots of the piers, which fail the isolation test the same way;
    - a dark tunnel to a lit hall, a change of 9.6 grey levels, just under `CUT_MIN`.
- **Speed.** Decoding 1080p H.264 to 96×54 grey ran at about 12× real time, and the analysis at about 22× real time
  on one core (5.39 h in 14.8 min). Both were measured while other jobs ran on the machine.
- **Crash zooms.** None of the 59 bans is a crash zoom. A crash zoom is one picture scaled fast between two steady
  views; `shots.slow_cuts` (the whip-pan rule) already cuts it on both sides, which a test now pins. The one-take
  scan does not look for it again.

### Same view

- **The issue's measure.** SIFT under 15 RANSAC inliers against the replaced slice means "not the same view". It was
  run (OpenCV, in the sandbox only) on the middle frame of each of the 751 reel slices, every pair within one film:
  71 770 pairs. 1 641 pairs have 15 inliers or more; 66 106 have fewer than 8.
- **Numpy measures against it.** Four were compared: correlation of 32×18 thumbnails, of 16×9 thumbnails, of 32×18
  thumbnails allowing a 2 px shift, and of 96×54 frames after the phase-correlation shift. None tracks SIFT. For the
  32×18 correlation:

  | correlation at least | SIFT 15+ pairs linked | SIFT < 8 pairs linked |
  |---|---|---|
  | 0.80 | 128 / 1 641 | 1 292 / 66 106 |
  | 0.90 | 79 | 315 |
  | 0.95 | 55 | 44 |

- **SIFT is not the truth here.** The eye check shows why.
  - Of the SIFT 15+ pairs with a low correlation, 8 of 8 sampled match on burned-in captions, channel bugs and news
    tickers (CCTV-13 bars, a station logo), not on the view.
  - Of the SIFT < 8 pairs at 0.95 or more, 7 of 8 sampled are one view on screen: a fog-bound sea from one drone
    flight, where SIFT finds no keypoints.
- **Eye check by correlation** (random pairs):
  - 0.95 or more: 8 of 10 are one view, 1 is doubtful (open water), 1 is two views (a bridge valley against a sunrise
    over the same valley);
  - 0.93 to 0.95: 3 of 10 are one view. The rest are two views with one layout: the horizon at the same height, a
    bridge across a valley.
- **Decision: `SAME_VIEW` 0.95.** It catches what the issue asks for: a swap that changes nothing on screen. It rarely
  links two different views. Another take from another angle is not linked; swapping to it changes the picture,
  which is what the reviewers asked for.
  - 125 of the 71 770 pairs (0.17%) reach 0.95. They touch 103 of the 751 slices; 79 of the pairs are in Tập 5,
    whose sea flights in fog look alike from one shot to the next.
  - Keypoint matching on onnxruntime was not needed. It would also match the captions and logos that most of these
    sources carry.

## Consequences

- **Old plans.** Plans made before this change still render. Their `plan.rules` have no `one_take`, and their
  sources no `takes`, until the next `plan_visuals`.
- **First plan after the update.** It reads every source once more: about a minute per 10 minutes of 1080p footage.
  `take_scan.json` holds about 0.5 MB per 10 minutes of footage, mostly view thumbnails. Later plans and checks read
  the cache.
- **Fewer windows.** Slice windows lose about 1% of the footage, and sources get more, shorter shots.
- **Same-view links.** On the four films' sources, 250, 60, 151 and 69 shots are linked to another shot of their
  view. Most links stay within one source: an interview cut back and forth between the same two framings, one drone
  flight. Showing one of them counts as showing all.
- **Stricter check.** `check_film continuity` is stricter: a film whose slices hold a dissolve, a fade or a faint
  cut is no longer `smooth`, and a same-view jump or repeat is reported. Films delivered before may now show such
  slices; each one is a real transition.
- **Not done here:**
  - `slow_cuts` flags 79 of the 750 reviewed slices. Whether those are its own false cuts needs a look of its own.
  - Two cuts a few frames apart (a short insert, a flicker) and hard cuts inside timelapses are still missed.
