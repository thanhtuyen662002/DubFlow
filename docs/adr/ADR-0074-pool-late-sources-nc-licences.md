# ADR-0074: An 80-source pool, sources added after planning, non-commercial licences

Status: Accepted. Issue #1229. Builds on ADR-0062 (clean picture, film check), ADR-0071 (licensed archive sources) and
ADR-0072 (slice repairs).

## Context

The season-2 Mega Project films (2026-12-10) are produced over MCP in the clean framing and checked frame by frame
before upload. Three gaps came up:

1. **The pool cap.** `add_sources` refused past 40 sources (`MAX_POOL`). The Shenzhen–Zhongshan Link film reached 40
   with 20 vetted sources still waiting. A 15–17 min film in the clean framing needs more: many sources have only a few
   clean seconds, and some have to be dropped for their licence.
2. **Sources added after planning.** `add_sources` writes the source to `spec.json`. Only `plan_visuals` fills
   `visual_plan.json`'s `sources` list, and every later step looks a source up there:
   - `replace_timeline_clip` answered "Không có nguồn src_NN";
   - `edit_scene_cuts` and `edit_timeline_cuts` refused the source;
   - the render had no framing for it;
   - `plan_visuals {replace}` (ADR-0072) could pick it but never added its entry.

   A new plan is not an option: it re-picks every slice of a picture that has already been checked frame by frame. The
   films were finished by appending entries by hand.
3. **Non-commercial licences.** A source's credit carries a free-text licence: "SkyPixel Use", "Attribution CC",
   "Attribution-NonCommercial CC", "CC BY-NC 4.0". The films go to a monetized channel, so footage under a
   NonCommercial licence must never end up in one. Eight SkyPixel sources across two films were CC BY-NC, and
   nothing flagged them.

## Decision

1. **`MAX_POOL` is 80.**
   - New projects still start from 2–15 sources.
   - Source ids stay two digits (`src_01`–`src_80`), which the upload package's id check expects.
   - Nothing else sizes the pool:
     - the planner, scans and checks loop over the sources they are given;
     - the editor lists every source that has a plan entry;
     - `spec.json` at 80 sources is about 56 KiB, under its 256 KiB limit.
2. **A source added after planning gets its plan entry when a slice is first pointed at it.**
   - `visual.ensure_sources(run, plan, ids)` appends the entry of each project source the plan does not list yet.
     Existing entries are never touched. The plan changes only when every entry could be built, and the caller writes
     it.
   - The entry is what `plan_visuals` writes (`visual._entry`), built from what earlier scans left cached, without
     reading any media (`visual.source_entry`):
     - id and duration (from the source context);
     - shots (`shots.json`);
     - kind, and a still's picture size;
     - the look scan's `look` and the face scan's or hand-marked `people`, when there are any;
     - the framing:
       - **Clean framing:** from the source's clean windows (`clean_windows.json`: count, seconds by zoom, zmax, frame
         size). Without them the call is refused and names `find_clean_windows`, which makes them. No crop is ever
         guessed from nothing.
       - **Other framings:** from the cached caption-band and logo scans and the hand cover, if any. Without them
         nothing is covered, as in a plan made without OCR.
   - Where it runs:
     - `replace_timeline_clip` and `edit_scene_cuts` / `edit_timeline_cuts` (through `visual.edit_slices`, which the
       editor's cut view also uses) return `sources_added`.
     - `plan_visuals {replace}` (`visual._repair`) appends the entry its own scan made for a source a replacement
       shows, and lists it in the report's `sources_added`.
     - The render (`roughcut.render_framings`) builds a missing entry for a source a footage slice shows and keeps it in
       the plan. One it cannot build yet is framed as before: the slice's own crop, else the whole frame.
   - A test checks that the entry made this way equals the one `plan_visuals` makes for the same source.
3. **Non-commercial licences are flagged, never refused.**
   - `archives.noncommercial(licence)` is true for:
     - NonCommercial / Non-Commercial / Non commercial (and German "Nicht kommerziell");
     - BY-NC, BY-NC-SA, BY-NC-ND;
     - NC as an element of a CC licence ("CC NC 2.0", or a name of only CC elements such as "NC-SA 2.0").

     Case does not matter. "Attribution CC", "CC BY-SA 4.0", "SkyPixel Use" and a site's own terms are not flagged.
   - Where it shows:
     - `add_sources` still adds such a source. It names it in `warnings` (one line per source) and in `nc_sources`
       (`[{source_id, licence}]`).
     - A download record's NonCommercial licence is now kept in the credit, however it is worded, so it can be flagged.
       A site's own terms are still not credited.
     - `check_film`: when a slice of the checked film shows such a source, the summary gets
       `nc_sources: [{source_id, licence, slices: ["scene_id:index", …]}]`, and `clean` is false. A CTA insert's
       footage counts (`cta_mid:0`).
     - `export_upload_package`: one `problems` line per source, naming its licence and slices, and the same
       `nc_sources`.
     - `inspect_timeline_state`:
       - `sources` now lists every project source: one added after the plan is marked `in_plan: false`, and one
         under such a licence is marked `noncommercial: true`;
       - `nc_sources` lists the sources the plan's slices show.
   - It is lookup only: no media is read.

## Consequences

- Sources can be added and cut in at any point, and the checked picture stays as it was.
- A slice on an NC source keeps `check_film` from reporting the film clean until it is moved, for example with
  `plan_visuals {replace}` or `replace_timeline_clip`. The planner itself does not avoid NC sources: a channel that is
  not monetized may use them.
- A render may now write the plan, but only to add a missing source entry. Slices are never changed.
