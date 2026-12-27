# ADR-0078: Documentary work done side by side

Status: Accepted. Issue #1317. Builds on ADR-0062 (clean picture), ADR-0076 (ingest scan) and ADR-0077 (scan speed).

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
