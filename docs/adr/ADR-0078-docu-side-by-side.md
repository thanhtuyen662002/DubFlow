# ADR-0078: Documentary work done side by side

Status: Accepted. Issues #1317, #1319, #1321 and #1323. Builds on ADR-0062 (clean picture), ADR-0076 (ingest scan) and ADR-0077 (scan speed).

## Context

Since 18 December 2026 the channel films spent 797 minutes in `add_sources` and `scan_sources`. The sources are scanned
one after another, five scans each (shot cuts, frame scan, text scan, look, faces). Each scan is one FFmpeg decode and
a little Python, so a 20-thread PC had about 1.2 cores busy. The film's clips are mostly cut out by hand beforehand from
stretches somebody has looked at, yet each gets the whole-frame text scan, the slowest one.

## Decision

1. **Fill the caches first, side by side** (`docu/prescan.py`).
   - Every scan is already cached in its source's own folder. `prescan.warm` runs the scans of up to 4 sources at once,
     each source's in their usual order, and only fills those caches.
   - The callers (`scan_sources`, `add_sources`' clean windows, `plan_visuals`) then run unchanged, one source after
     another. Results, their order, warnings and the handling of a failed scan stay theirs. A scan that failed while
     warming is tried again there, once.
   - One source for every 4 threads of the budget (`DUBFLOW_THREADS`), at most 4. Six were no faster than four.
2. **One model per call.** The text detector was loaded again for every source. All sources of a call now share one; its
   session pool is safe to call from several threads.
3. **`text_free` in `add_sources`.** The caller vouches that no frame of the clip shows burned-in words, a logo, a
   watermark or bars. The text scan is then written as clean instead of being made. It is bound to the file's identity:
   a changed file is scanned. The other scans still run, and `check_film` still reads every frame of the film, so a wrong
   claim is found there. It is off unless asked for.
4. `add_sources` reports its `timing` like the other stages.

## Evidence

i7-12700H, installed 1.2.44 runtime and FFmpeg, 6 clips of the ISS film (about 150 s) through the MCP server:

| | add_sources | scan_sources |
|---|---|---|
| before | 68.7 s | 18.1 s |
| side by side | 33.8 s | 9.4 s |
| side by side, `text_free` | 23.6 s | 10.3 s |

The answers of both tools are the same before and after, and so are all scan files. The gain is smaller when other jobs
already keep the PC busy.

## The film check (#1319)

Eleven of the films since 18 December had the whole film checked again (314 minutes) after a small change, because nobody
passed `only_changed`. A partial check takes 4 minutes, a whole one 15 to 25. Within a whole check, the cuts, the bars and
the blur each decoded the film, and each contact sheet frame was a seek that decodes from the keyframe before it.

1. **A check compares by itself** (`clean_tools.plan_auto`). Told nothing, `check_film` does what `only_changed: true`
   does. Where that cannot be used (graphics, words or length differ) and the last check was of another kept render, it
   takes that render as the baseline (ADR-0075). `only_changed: false` reads the whole film.
   - It builds only on a check of the same `CHECK_RECIPE` that read at least as densely (`every`), both kept in the
     report's basis. Raise the recipe when a check changes what it finds. Reports without one cause one whole check.
   - When the film file is not the one that was checked, slices with flashes, bars or blur are read again even if their
     plan entry is the same: rendering again is how those are cured.
2. **One decode for the picture** (`filmqa.picture_pass`). A whole film's cuts, bars and blur come from one FFmpeg. It runs
   beside the text checks when the thread budget is at least 12, otherwise before them. Partial checks read short
   windows as before.
3. **A sheet's frames together.** The frames of one contact sheet that lie within 8 s of each other come from one decode.

Evidence: one minute of a real film (Rahmede Viaduct), all checks, whole film: 83.9 s and 666 CPU-seconds before, 70.8 s
and 586 after, with the same findings in every part of `check.json`.

## The render's slices (#1321)

The rough cut encoded its slices one after another. A slice's filters run on about one core and its encode on the GPU, so
most of the PC waited: 54 renders since 18 December took 450 minutes.

1. **Footage and still slices are encoded side by side** (`roughcut._encode_waiting`), `resources.parallel_renders` at once
   (4 with the default budget). Maps and data slides are still drawn one at a time, before them. Plans, receipts, FFmpeg
   commands and the join are unchanged, so a slice kept from an earlier version is still reused.
2. **A folder per running FFmpeg**, with the slice's subtitle file, because `run_ffmpeg` keeps its log and progress in the
   folder it runs in.
3. **Failing among others is not failing.** All slices of a film come from one encoder. A slice that fails beside the others
   is encoded once more alone, and only a failure there moves the film to the next encoder.

Evidence: 24 slices of the ISS film, Quick Sync, i7-12700H: 57.9 s one by one, 28.0 s four at once, 26.9 s six at once.
All 24 files are the same, byte for byte.

## One call for what is one decision (#1323)

A film's labels were set one call each, and removed one call each before that; one German film alone had 120 refused
calls against the limit of 60 labels. A film cut from a map made beforehand was first planned automatically, only for every
scene of that plan to be replaced.

1. **`set_labels`** replaces the project's whole set of labels (up to 300). All are checked first; with one wrong nothing
   changes and the wrong ones are named. A label that was there already keeps its id.
2. **`plan_visuals {scenes}`** takes the cut map, every scene once, as `edit_scene_cuts` takes them. The sources are scanned
   and the maps and slides planned as always; no footage is chosen (`matcher.drawn_only`). Refused cuts put the plan and
   the hand cuts back as they were.
3. **`graphic: n`** in a scene's cuts names its map or data slide by number, because its place among the planned slices is
   not known before there is a plan.

Evidence: the finished ISS film's own 160 cuts, given as a map to a copy of the project, make the same 160 slices.
