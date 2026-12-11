# ADR-0064: A subject-true, smooth and sharp picture plan

Status: Accepted. Issue #1072. Follows ADR-0049 (the matcher) and ADR-0062 (clean framing and the film check).

## Context

Oscar's review of the four Mega Project films (2026-12-03) asked for three things in the automatic plan.

- **Subject.** 20–40% of slices showed the wrong thing: another bridge, another experiment, Kansai airport in a film
  about Dalian, a presenter's face. In Tập 3, footage of Kansai filled 34 slices in 18 scenes that never mention
  Kansai.
- **Flow.** "1 cảnh của 1 src nó bị cách cảnh là show ra làm cảm giác xem nhưng bị đứt mạch": one camera shot of a
  source cut apart and shown again a few seconds later, with another shot in between (A/B/A). The matcher kept two
  slices of one source 8 s apart and never looked at shots: the ep02 test plan had 87 such splits and 63 shots shown
  again later, one shot 17 times.
- **Sharpness.** A blurred ("nhòe") shot at 7:28 of Tập 3. Measured, it is not a soft source: 8-pixel blocks from the
  film's own encode (h264_mf at 8 Mb/s starving on rippling water), strength 2.0–2.1 against 1.0–1.6 everywhere else.
  Soft sources exist too: upscaled 720p uploads and out-of-focus close-ups.

## Decision

1. **Every camera shot is shown once.** The matcher tracks each `(source, shot)` it has put on screen (`_Flow`).
   - Two slices in a row from one shot must continue each other: the second starts where the first ended. That is
     one continuous shot on screen, never a jump cut. A run of one shot lasts at most `HOLD_MAX` (9 s).
   - A shot the film has left is not used again while any fresh shot fits. When the pool runs out it may come back
     only `REVISIT_GAP` (60 s) of film later. The slice is flagged `revisit` and the plan warns.
   - Two slices in a row from one source go forward in it. A pan is not followed by a pan the other way when
     anything else fits. Motion comes from the look scan (point 3).
   - A slice that would leave less than `TAIL` (1 s) of its shot runs on to the shot's end, its natural cut.
   - Generated pictures (the map, data slides) break a run. A shot shown before and after one is still a split.
   - The searching passes, each allowing a little more:
     1. fresh, sharp, on-subject footage;
     2. soft filler;
     3. slices down to `RELAXED` (now 1.5 s, was 1.0 s);
     4. a revisit after 60 s;
     5. repeated seconds (`reused`, rendered with another crop);
     6. a revisit sooner than 60 s;
     7. footage with big burned-in text;
     8. another subject's footage or presenter stretches;
     9. last, a slice across a shot cut.
   - Each slice records what it needed in `flags`: `soft`, `short`, `revisit`, `off_subject`, `person`. Each scene
     gets a note, and the plan asks for more sources (`add_sources`) when shots had to come back.
   - `SAME_SOURCE_GAP` is gone, since the shot rules replace it. `plan.rules` records `one_use_per_shot`,
     `revisit_gap` and `hold_max`.
2. **Subject (`subject.py`).**
   - **The bridge between languages.** The narration is English and the sources are Chinese. The script's citations
     link them.
   - **Names.** A name is a word the script capitalises in mid-sentence, or an acronym. Generic place words (Bay,
     Airport…) do not count.
   - **A source's own names.** These are the names shared by at least half the scenes that cite the source, and at
     least twice as common among them as in the film. They exclude the film's main subject, which is named in the
     first sentence of the project's topic.
   - **Sources that stay main footage.** A source keeps no own names in four cases:
     - most of the scenes citing it also name the main subject (it is shown in a comparison);
     - its title shares rare character pairs with the most cited sources' titles;
     - it is one of the most cited sources;
     - `set_source_subject` says so.
   - **Classes for a scene:**
     - footage of another named subject is `ON` where the scene names that subject, else `OFF`;
     - a scene that cites `OFF` footage loses that citation (Kansai cited for "waves gnaw at the seawalls" in a Dalian
       scene);
     - `OFF` footage fills a scene only in the search's last passes, flagged.
   - **Filler.** Uncited footage ranks by how close the scene's words are to the words of the scenes that cite its
     source (TF-IDF cosine, 0–10), plus 3 when it is `ON`, plus the old keyword score of its source lines.
   - **People (`faces.py`).** Presenter, interview and other close person stretches (`Source.people`) are used only by
     a scene whose visual tags ask for a person (interview, portrait, scientist, engineer, worker…).
     - They are found with OpenCV YuNet (`face_detection_yunet_2023mar.onnx`, MIT, 232 589 bytes). Its model profile is
       `production-face-yunet-v1`. Like the OCR recogniser it is downloaded on first use from a pinned revision of
       opencv_zoo and checked against its SHA-256 (Oscar approved this one file on 2026-12-03). It runs on onnxruntime
       and numpy.
     - Each source is read once a second at 640 px (about 30 ms a frame with decoding) and cached as
       `sources/<id>/face_scan.json`.
     - A person stretch is one face at least 15% of the frame high for 2 s or more. In the Glass Sphere sources the
       Xinhua interview faces are 36–42% high, reporters and engineers talking 22–50%, close-ups of lab workers 30–37%.
       Workers across a site, crowds and a face passing the camera stay out.
     - It only finds where faces are. It never says who anyone is, and nothing leaves the computer.
     - Without the model (offline) or when a scan fails, the plan still runs and warns that only hand marks keep people
       out.
   - **By hand.** `set_source_subject` (new MCP tool, `.dubflow-work/subjects.json`) names a source's subject, marks it
     as main footage, or marks its presenter stretches. These marks win over the citations, and hand-marked `people`
     replace what the face scan found in that source (`[]`: it shows nobody).
3. **Sharpness (`look.py`).**
   - `plan_visuals` and `find_clean_windows` sample each source once a second at its own resolution (at most 1920
     wide). The result is cached as `sources/<id>/look_scan.json` and keyed by the file's size and time.
   - Each sample keeps five measures:
     - the median width of its strong edges;
     - its detail (mean two-pixel difference);
     - its 8-pixel blocks;
     - its global motion (phase correlation of 64x36 thumbnails).
   - `window_quality` judges each clean window through its crop. It is `soft` when:
     - the film enlarges the source more than 1.6 times (fewer than 1200 source pixels across 1920);
     - its edges are wider than 4 px at the film's scale;
     - its edges are 1.45 times its own source's usual width;
     - or its blocks reach 1.6.
   - The thresholds come from 15 real sources. On the 13 sharp 1080p ones the median edge width is 1.9–3.2 px. The two
     720p uploads come out at 4.4–4.8 px at 1080p.
   - **Uncited filler** never uses a soft window while sharp filler is left. **Cited footage** keeps its soft windows,
     ranked after the sharp ones of the same citation. The citation is what the scene is about.
   - `find_clean_windows` reports each window's upscale, edge width, blocks and reasons, and lists soft windows last.
   - A failed look scan never stops a plan. That footage is just not ranked by sharpness.
4. **Two new `check_film` checks.**
   - **`blur`** runs over every frame at 1080p (about 18 ms a frame) and measures sharpness (one-pixel over two-pixel
     differences), detail and 8-pixel blocks on every fourth row and column. It flags three things:
     - `blocky` frames: blocks ≥ 1.8 with detail;
     - `soft` frames: under 60% of their slice's detail and 0.04 under its sharpness;
     - soft slices: median sharpness 0.05 under the film's.
     On Tập 3 it finds exactly one blocky interval, 447.4–448.6 s: the 7:28 seals. It also finds 8 soft slices; the
     ones looked at are out-of-focus close-ups.
   - **`continuity`** (`continuity.py`) reads the plan the film was rendered from and the sources' `shots.json`. It
     reports A/B/A splits (a shot back within 30 s), jump cuts inside one shot, slices under 1.5 s, and shots shown
     again. The same summary is saved in every new plan as `plan.flow`.
   - Both checks write contact sheets under `qa/<film>/` and count against `summary.clean`.

## Results

These were measured on copies in `_sandbox\clean-native-test`, re-planned with the old (`main` d9797c52) and the new
matcher (with the face scan) from the same script, timeline and scans. No narration or dubbing was run.

| | ep02 JUNO (clean framing) before | after | Tập 3 Dalian (overscan) before | after |
|---|---|---|---|---|
| footage slices | 203 | 224 | 185 | 202 |
| A/B/A splits | 87 | 0 | 44 | 0 |
| jump cuts inside a shot | 0 | 0 | 0 | 0 |
| slices under 1.5 s | 0 | 0 | 0 | 0 |
| shots shown again (> 30 s later) | 63 | 118, all ≥ 60 s apart | 24 | 4 |
| a shot back at all (splits + repeats) | 150 | 118 | 68 | 4 |
| Kansai footage in scenes not naming Kansai | – | – | 34 slices in 18 scenes | 0 |
| a person on screen in a scene not asking for one | 22 (11%) | 0 | 1 | 0 |
| slices in soft footage (`window_quality`) | 89 (44%) | 44 (20%) | 35 (19%) | 36 (18%) |

- **Film-level blur.** The ep02 after-plan was rendered in the sandbox and checked with `check_film blur continuity`.
  - Blocky frames: 0. Soft slices: 0. Splits: 0. Jump cuts: 0.
  - Five 0.4 s soft dips are all the same moment: a light washing out a night-sky timelapse shot, which the short
    pool brings back five times, each at least 60 s apart.
  - The earlier clean test render of the same film shows that dip once.
  - On Tập 3 as delivered (not re-rendered) the check finds the 7:28 blocks and 8 soft slices.
- In Dalian, 23 of the 36 soft slices come from src_05, a main source that is soft in 29 of its 92 windows. 15 of the
  36 are cited footage, kept with a `soft` flag.
- ep02 has 233 s of text-free footage for 612 s of narration (ADR-0062 already warned), so shots must come back:
  2.6 times over on average. The new plan never brings one back within 60 s, flags each such slice `revisit`, and asks
  for more sources.
- Faces: the ep02 interview programme (src_08) is a person on screen for 729 of its 1 156 s, and the other ep02
  sources for 0–47 s each. The Dalian sources, mostly aerial, have 16 s in all. A look at 12 detected stretches found
  people in every one: interviews, reporters, engineers talking, lab workers, and one portrait inset in an animation.

## Consequences

- Plans made before this change still render. Their slices have no `flags`, and `plan.flow` is absent until the next
  `plan_visuals`.
- The first `plan_visuals` after the update scans every source once for sharpness: about a minute per 10 minutes of
  1080p footage. Later plans read the cache.
- `check_film` with its default checks takes a few minutes longer: the blur check reads every frame.
- The first plan after the update also reads every source once for faces, about 30 s per 10 minutes of footage,
  and downloads the 232 KB face model once.
- The render's own blocking (7:28) is found, not fixed. Its cause is the software `h264_mf` fallback writing H.264
  Constrained Baseline at 8 Mb/s; the encoder fix is a separate change (#1075, merged in #1076).

## Amendment (#1254): shot sizes and spec sentences

Measured on the six published Concrete Atlas films (epic #1253):
- aerials fill 60–78% of the picture in four films, with runs of up to 29 shots;
- sentences with two or more numbers are mostly covered by aerials (84% in film 06).

The engine has no picture classifier, so sizes are tagged, not guessed:
- `set_shot_sizes` tags source stretches as `aerial`, `aerial_water`, `ground_wide`, `medium` or `close`. Tags are kept in `.dubflow-work/shot_sizes.json`. A later tag paints over an earlier one; `null` untags.
- `get_source_sheet` shows a source's shots 20 to a page, captioned with shot number, times and size, so an agent or a person can tag them.

In the matcher (`matcher.Source.sizes`, `Scene.spec`, `_Flow.variety`), these slices rank after other footage of the same rank. The rule sits after `held` and before `rank`, so a cited aerial gives way to fresh medium or close footage:
- a slice that would make an aerial run longer than `MAX_AERIAL_RUN` (3 shots) or `AERIAL_SECONDS` (12 s);
- a slice that would make a water-only run longer than `MAX_WATER_RUN` (2);
- a slice that would leave a spec sentence (`spec`, two or more numbers, years not counted) more than `SPEC_RELIEF` (6 s) without a medium or close shot.

How sizes affect runs and relief:
- A generated picture ends a run and gives relief.
- Untagged footage breaks a run and gives no relief.

These rules never fail a plan. The plan records:
- each footage slice's `size`;
- the tags in `sources[].sizes`;
- a `variety` summary: tagged, aerial and water share, longest aerial run, spec sentences.

## Amendment (#1255): look-alike repeats

A shot is a stretch between two scdet cuts. Two different shots can still show the same picture: a long hover cut into several shots, or one take used twice minutes apart in its source. Until now `REVISIT_GAP` and `MAX_SHOWINGS` treated them as strangers. The feedback analysis of films 01–06 counted them as repeats when their 16 × 9 colour layouts correlate 0.9 or more.

- **Layout scan.** The looker now also caches `layout_scan.json` next to each source's look scan: a 16 × 9 RGB thumbnail once a second (`look.LAYOUT_*`), keyed by the video's identity.
  - On a 114 s Bilibili source the scan takes 5 s.
  - A failed or empty FFmpeg run is never cached, and the plan goes on without a layout.
- **Layout.** `look.Layout` standardises each thumbnail over its 432 values. Two source moments are alike at a correlation of `ALIKE` (0.9) or more.
  - On that source, seconds 68 and 77 (the same tokamak interior under different captions) are alike.
- **Planning.** `matcher.Source.layout` holds the layout, which `visual.with_sizes` reads from the cache. `_Flow.kin` finds the earlier shots of the source whose slices show the picture of a candidate's middle. Each such shot counts as the candidate's own shot:
  - it may come back only `REVISIT_GAP` later in a round allowing revisits, never within `SPLIT_WINDOW`, and at most `MAX_SHOWINGS` times;
  - showing it adds a showing to that shot.
- **Repair.** `_Around` applies the same rule to the slices after the one being replaced.
- **Takes.** The take a run of slices carries on is not a repeat of itself: a slice starting `TAKE_GAP` (−0.6 to 1.2 s of source) after the one before it, in the same source, continues the take, across a cut too.
- **Risk report.** `risks` reads the layouts and names a slice `look_alike` when it shows the picture of another shot of its source less than `REVISIT_GAP` after that shot left the screen. `verify_clean_plan` then replaces it like any other reason.
- A source without a layout plans as before.

## Amendment (#1259): the variety check

`check_film` gains a seventh check, `variety` (`docu/variety.py`). Like continuity, it reads the plan the film was rendered from, so it always covers the whole film, partial and baseline checks included. It also reads the narration as the film plays it, `set_shot_sizes`' sizes and marks, the look scans' layouts, the film's own drawn words (`owntext.items`) and the mix report's sound effects.

Findings, each making the film not clean:
- **`aerial_runs`**: aerial shots in a row lasting over `AERIAL_SECONDS` (12 s) or more than `MAX_AERIAL_RUN` (3) shots. A slice that continues the one before it (same source, `JOIN`) is the same shot.
- **`water_runs`**: more than `MAX_WATER_RUN` (2) water-only aerials in a row.
- **`bare_spec`**: a spec sentence with a stretch over `SPEC_RELIEF` (6 s) of known non-relief footage. Relief is any of:
  - a medium or close shot;
  - a map or data slide;
  - a number card, hero card or step banner the film drew.
- **`look_alike`**: `risks.look_alike` over the whole film.
- **`bare_pauses`**: a narration pause over 0.6 s whose cut joins two aerial shots, with nothing drawn over the pause (card, lower third, step, label, map, slide) and no sound effect from 0.5 s before it.
  - Pauses are measured on `narration.wav` with FFmpeg `silencedetect` at −40 dB for 0.6 s, then moved to film times past the CTA inserts.
  - A voice clip's own silent edges lengthen the timeline's gaps: on film 06 the timeline shows 3 gaps over 0.6 s while the narration has 62.
  - Without the narration file, the timeline's gaps are used.
- **`insets`**: footage marked `inset` (a burned-in inset, picture in picture or map strip at the frame edge).
- **`fog`**: footage marked `fog` (a grey cloud or fog fly-through) held over 1 s.
- **`aerial_share`**: aerial footage over 50 % of the film's picture time or 60 % of a chapter's.

Marks are new tags in `set_shot_sizes` (`marks: [{start, end, mark}]`, `matcher.MARKS`), stored next to the sizes in `shot_sizes.json`. No detector finds insets or fog yet, so the check reports only what is marked. Footage without a size is never guessed:
- it ends a run and a bare stretch;
- it is neither aerial nor relief;
- `numbers.untagged` gives its seconds, share and sources.

Spec, pause and chapter checks need the timeline the plan was made from; when it changed, they are skipped (`numbers.timeline: false`).

Check on film 06 (Pinglu Canal, `final-full`), with the feedback analysis's hand classes of its 341 slices as sizes. Each pair is analysis → check:

| Measure | Analysis | Check |
|---|---|---|
| Longest aerial runs (s) | 85.01 / 65.27 / 51.45 / 44.15 | the same, at the same times |
| Spec sentences | 38 | 38 |
| Spec sentences with > 6 s and no relief | 27 | 28 |
| Long pauses | 4.0 per minute, 45 s | 3.91 per minute, 44.7 s |
| Long pauses on bare aerial cuts | 38 | 34 |
| Aerial share | 78 % | 77 % |
