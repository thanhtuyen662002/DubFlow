# ADR-0076: A clean first plan from a per-source ingest scan

Status: Accepted. Issue #1235. Builds on ADR-0062 (clean picture, film check), ADR-0064 (subject-true picture flow),
ADR-0072 (slice repairs) and ADR-0074 (pool, late sources, NC licences). It replaces ADR-0074's "the planner itself does
not avoid NC sources".

## Context

The season-2 Mega Project films (16 min, English and German, clean framing) took about 11 h each, and 70–80 % of that
went to QA rounds after the first plan. The first plan broke rules that the engine could have known before it picked a
single slice:

- **Text and marks.** The OCR clean windows (ADR-0062) miss small fixed tags and floating uploader marks that OCR does
  not read as text. Shenzhen had 7 full-frame watermark slices; Pinglu had 36 watermark reads.
- **Flashes, fades and transitions.** White/black cards, dissolves and zoom blurs inside a "shot" passed the shot
  detector. ep15 had 15 flash slices.
- **Stepped time-lapse.** Footage that holds a frame and then jumps looks broken in a film.
- **Faces.** The face scan only kept out presenters (`people`), and only where a scene did not ask for people. Shenzhen
  had 29 face slices and ep09 about 41.
- **The flow.** A shot could come back any number of times, at any distance, as an A/B/A split. Shenzhen had 9 splits,
  Pinglu 13 and ep09 10.
- **Licences.** NC sources were flagged by `check_film` (ADR-0074), after the render. Shenzhen had 39 NC slices and ep15
  had 17.
- **Comparison footage.** Footage of another subject filled gaps where the narration never named it ("wrong bridge":
  38 slices in Shenzhen).

Each of these was then found by a human or a sandbox script (`dedup.py`, `facescan.py`, `nccheck.py`, `flowcheck.py`,
`register_sources.py`, `xscan.py`). Each fix was a `replace_timeline_clip` that could itself break another rule.

## Decision

### 1. The ingest scan (`ingest.py`), once per source

One FFmpeg pass decodes every frame at 384 × 216 grey (`-fps_mode passthrough`, one rawvideo pipe; a second output
deadlocked on long sources). From it come:

- **Per-frame signals:** mean luma Y, detail S (the spread of 32 × 18 block means) and change D (the mean block
  difference from the frame before). They are stored packed, one byte each per frame (`frame_scan.json`, recipe
  `frame-scan-v2`, keyed by the video's identity), and cost about 3 s for a 3-minute 1080p source and 40 s for a
  6-minute 4K one.
- **Frame times** come from the video's own packets (a demux-only FFmpeg pass, `-c copy -f framecrc`): a steady rate
  is stored as `{start, fps}`, a variable one as every frame's time. They never come from the container's duration,
  which often runs past the video (an audio tail): on ITER that misplaced frames by 0.2 s at 84 s, and made every
  shot cut look like a jump inside a shot.
- **Banned stretches** (`ingest.banned`), each `[start, end, kind]`, padded by 0.25 s:
  - `flat`: a card or a black/white screen (S under 6), plus the fade ramp leading into it;
  - `flash` and `dip`: one to a few frames much brighter or darker than both sides;
  - `jump`: a large change between two frames that is not at a shot cut (or at another event's edge);
  - `transition`: a short run of large changes between steady stretches, such as a dissolve or a zoom blur inside a
    shot;
  - `judder`: stepped motion (held frames, then jumps) over a window that contains no cut.
- **Marks** (`ingest.marks_of`): boxes of edges that stay put across at least 6 different looks of the source (a
  "look" is a stretch whose picture differs from the last one). They catch corner tags and fixed uploader marks that OCR
  misses. A box must be small and sit at an edge, and the boxes together must stay under 10 % of the frame, so a still
  camera's scene, letterbox bars and lines across the frame are never marks.

  **Amendment (#1272).** The Artemis film's 4K NASA sources showed the size checks are not enough:
  - Girders, railings and factory floors hold edges at random spots in most looks.
  - A tripod or time-lapse camera holds a tree line or the VAB's steel.

  These left 4–11 marks across the middle of src_05/10/16/23/31, and those marks left no clean window at all.

  A box is now a mark only if it looks like an overlay on a changing picture (`ingest.overlay_like`):
  - its strokes are dense (at least 10 % of the box held in 60 % of the looks) and a ring 2–8 px around it is calm (at
    most 27 % held in 30 % of the looks); or
  - the ring barely ever holds (at most 2.5 %: a faint logo).

  We measured this on the Artemis and ITER films' 64 marks. All 16 channel logos and camera ids were kept, and 48 boxes
  on girders, railings, ground and still scenes were dropped.
  - The scan keeps the dropped boxes as `picture_marks`.
  - A frame scan cached before this change is used as it is. `scan_sources` with `refresh: true` redoes it.

  **physical_text (#1272).** A source stretch tagged physical_text (`set_shot_sizes` marks) may show text inside the
  picture: the NASA meatball or BOEING on a rocket, NO STEP on a panel.
  - **Where.** "Inside" means within `clean.PHYSICAL_BOX` (8 % from the sides and top, above the bottom 22 %).
  - **What still counts.** Text, logo-like regions, recurring tags and marks that reach the edges, the corners or the
    bottom band (tags, camera ids, dates, captions).
  - **Who uses it.** The clean windows, `crop_for_span`, the `mark` risk of a hand pick and `verify_clean_plan`'s reads.
  - **Plan entry.** The tag reaches the plan's source entry at once, as `ingest.physical`.

These are computed from signals, not decided by a model, and they are cached. A failed scan gives a source no banned
stretches and no marks, as before this ADR.

### 2. Faces as the film frames them

`ingest.faces_in_view(face_scan, windows)` reads the cached face scan (ADR-0064) against each clean window's crop:

- a face counts where its height is at least 10 % of the framed picture, so a 1.3× crop makes a face 1.3× bigger;
- a face outside the crop does not count.

The result becomes the source's `faces` spans, padded by 1 s.

### 3. Hard rules in the planner (`matcher`)

Every round of the search keeps these rules, except the last (`free`) and the new `again` round described below:

- **Banned stretches** are never shown.
- **Faces** are shown only in a scene that asks for people (`people_ok`).
- **Presenters** (`people`, from the face scan or hand marks) are shown only in a scene about a person speaking:
  `heads_ok`, from new `subject.HEADS` words such as interview, presenter, host and speech. Workers in a scene that
  asks for people are not enough.
- **Showings.** A camera shot comes on screen at most `MAX_SHOWINGS` (2) times; a run of continuing slices counts as
  one showing. It never comes back within `SPLIT_WINDOW` (36 s) of where the film left it, so there is no A/B/A.
  Footage already shown comes back only `FAR_REPEAT` (150 s) later.
- **Another subject** (`OFF`, ADR-0064) is shown only in the `free` rescue, and flagged `off_subject`.
- **NC sources** are not in the pool (`visual.pool`) unless they are all the project has. `plan_visuals` warns
  `NC_LEFT_OUT`. A hand pick may still show one with `force`.
- **Clean windows** (ADR-0062) now also leave out the banned stretches. Their crop also excludes the marks (recipe
  `clean-windows-v4`). Zoom stays ≤ 1.3.

When nothing fits, the rounds relax in this order: soft, short, revisit, reuse, loose, then `again`, `text`, `free`.
`again` drops the showing rules but keeps every other rule; its slices are flagged `rescue` ("add a source"). A clean
shot shown a third time still beats burned-in text, another subject or a face. Plan rules record `max_showings`,
`far_repeat`, `split_window` and `face_shown`. Each source entry gets `ingest: {banned, marks, faces, nc}`.

### 4. Repairs keep the same rules

`matcher.repair` (used by `plan_visuals {replace}` and `verify_clean_plan`) changes as follows:

- it never reuses the footage of a slice it replaces (± `REUSE_MARGIN`);
- it checks the showing rules against slices later in the film as well as earlier ones (`_Around.look_ahead`);
- it never takes another subject, a face or a banned stretch;
- it replaces a slice whose source has left the pool (an NC source);
- when no fresh footage is left, a last round allows one far repeat, marked `reused`.

The old "off-subject, then text" repair round is gone. A slice nothing can replace is kept and reported.

### 5. Hand picks are checked (`replace_timeline_clip`)

Before writing, `replace_timeline_clip` judges the new slice in place (`risks.slice_reasons` plus the flow).

- **Refused by default.** If the slice breaks a hard rule, the call returns `{applied: false, problems, alternatives}`
  and the plan is not changed.
  - `alternatives` lists up to 5 slices of the same length that pass every rule. They come from clean windows (clean
    framing) or the matcher's windows, away from footage the film already shows.
  - Each alternative carries its crop and can be passed back as it is.
- **`force: true`** applies the pick anyway. The result's `risks` names what it breaks.
- A pick that breaks nothing applies as before and gains `applied: true`.

### 6. Risks are reported (`risks.py`)

`risks.assess(plan)` names, for every footage slice, the rules it breaks. The reasons are:

- `nc`, `banned:<kind>`, `face`, `presenter`;
- `no_crop` (clean framing without a crop), `mark` (the crop shows a mark), `crossed` (the slice spans a cut);
- `split`, `jump_cut`, `repeat` (a repeat within 150 s, or a third showing);
- `off_subject`.

The shot rules (`crossed`, `split`, `jump_cut`, the showings) are judged only for sources whose cuts are known.

- `inspect_timeline_state` gains `risks: {slices, at_risk, hand_picked, reasons: {reason: count}, slices: […150]}`, and
  each slice that breaks a rule gains `risks: [reason, …]`.
- `verify_clean_plan {fix}` also replaces automatic slices at risk (each once, in the same repair rounds as text) and
  returns what is still at risk as `risky`. Hand picks are listed there and never replaced.

### 7. `scan_sources` (new MCP tool, 86 tools)

`scan_sources {project, source_ids?}` makes the ingest scan where it is missing and reports, per source:

- shots;
- banned seconds by kind;
- marks;
- face and presenter seconds;
- the NC licence;
- in the clean framing, the clean seconds under these rules when the OCR scan is cached.

It replaces the sandbox scripts' source vetting. Running it before `plan_visuals` is optional, because `plan_visuals`
makes the same scans; it is how a producer sees which sources are worth keeping before planning.

## Compatibility

- **No durable schema change.** The new caches (`frame_scan.json`) are files next to each source context. Plan entries
  gain an optional `ingest` object and plan rules gain four numbers. Older plans load and render unchanged, and a
  source without a frame scan plans as before.
- **Clean windows are recomputed.** The windows recipe bump (`clean-windows-v4`) recomputes them from the cached OCR
  scan, with no new OCR pass. The first re-plan of an existing project runs the frame scan once per video source.
- **A new default for `replace_timeline_clip`.** A pick that breaks a hard rule is now refused, where it used to always
  apply. Callers that must keep such a pick pass `force: true`; every existing argument is unchanged.
- **NC sources leave the planner's pool.** ADR-0074's `check_film` and upload-package flags stay as they are, for hand
  picks and older plans.

## Consequences

- The first plan obeys the rules the season-2 QA rounds enforced by hand. Remaining risks are counted in
  `inspect_timeline_state` before any render.
- `dedup.py`, `facescan.py`, `nccheck.py`, `flowcheck.py` and `register_sources.py` are no longer needed:
  `scan_sources`, the plan's rules and `risks` do their work. `xscan.py` is only partly covered: the frame scan's marks
  find fixed tags, while text that moves still needs `verify_clean_plan`'s OCR reads.
- A project with too little clean footage now shows `rescue` flags and `NC_LEFT_OUT` / pool warnings instead of quietly
  breaking a rule. The answer is more sources, not a looser plan.
- The thresholds were calibrated on the ITER project's 56 video sources. The ingest scan is deterministic and runs on
  CPU, so the fast test lanes cover it with synthetic frames, plus one real FFmpeg clip where FFmpeg is present.
