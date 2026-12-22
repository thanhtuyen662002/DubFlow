# ADR-0049: Documentary projects (Phim tài liệu), phase 1

Status: Proposed. Issue #440.

## Context

"Phim tài liệu" turns 2–5 Chinese sources about one engineering subject into an
English explainer documentary for a US/UK audience. The work is split into four
phases: (1) project, source contexts and script; (2) narration and the visual
plan; (3) the built-in editor; (4) an MCP server and the CapCut bridge. This ADR
fixes the phase 1 artifacts that the later phases build on.

## Decision

### Project folder and request

The page sends a request to the host. The host validates it and creates
`DubFlow Output\Phim tai lieu - <title>\run-<12 hex>\`, the same naming as
"Tổng hợp" (ADR-0046), then writes `.dubflow-work\spec.json`:

```json
{
  "schema_version": 1,
  "title": "≤120 chars",
  "topic": "≤600 chars, optional note to the writer",
  "target_minutes": 11,
  "cinematic_framing_preset": "none | letterbox_235 | overscan_108",
  "burn_end_credits": false,
  "sources": [
    {
      "id": "src_01",
      "title": "≤120 chars",
      "video": "absolute path of the original source video",
      "transcript": "absolute path of transcript.json or .srt",
      "origin_url": "https://… or null",
      "credit": "{…} from source_credit.json, or null"
    }
  ]
}
```

- **Sources.** There are 2–5 sources, with ids `src_01`… in the user's order.
  - A finished DubFlow job contributes its own `.dubflow-work\transcript.json` and the original source video named in `job_manifest.json`. The dubbed `final_vi.mp4` is never used as B-roll, because it carries burned Vietnamese subtitles.
  - A local source is any video plus an `.srt`.
- **Target length.** `target_minutes` is an integer from 3 to 20.
- **`cinematic_framing_preset`.** A project-wide look that phase 2 applies uniformly to the whole timeline: a 2.35:1 letterbox, or a 108% overscan. It is a single directorial choice. It is never randomised per clip.
- **`burn_end_credits`.** Defaults to false. Credits are always written to `source_credit.json` and `description.txt` (phase 2). An end card is rendered only when the user turns this on.
- **Read-only sources.** Source files are never modified or copied. Phase 2 must keep the source-media store from evicting a source that a project still names.

### Source contexts

Running `python -B -m engine.dubflow.docu context --spec <spec> --ffprobe <ffprobe>`
writes `.dubflow-work\sources\<id>\source_context.json` for every source. The last
stdout line is an ASCII JSON summary of the form `{"state": "COMPLETED" | "FAILED", "message", "sources": [{id, duration, segments, speech}]}`.

```json
{
  "schema_version": 1,
  "source_id": "src_01",
  "title": "…",
  "video_path": "…",
  "duration": 945.5,
  "segments": [
    {
      "seg_id": "src_01_seg_001",
      "start": 0.0,
      "end": 4.2,
      "original_text": "…",
      "extracted_keywords": ["800万立方米"],
      "quantities": [
        {
          "text": "800万立方米",
          "dimension": "volume",
          "si": 8000000.0,
          "imperial": "282.5 million cubic feet",
          "comparisons": ["about 7.6 times the volume of the Empire State Building"]
        }
      ]
    }
  ]
}
```

- **Times.** Times are seconds with millisecond precision.
- **Speechless sources.** Music-only B-roll (drone, stock, timelapse) is a normal source. When recognition hears no speech at all, `transcript.json` is written with `"speech": false` and no cues instead of failing, and the context has no segments (`speech: false` in the summary). Such a source joins the B-roll pool but offers no lines to cite and no quantities, so it can never vouch for a number. A user `.srt` with no cues is still an error.
- **Quantities.** `engine/dubflow/docu/units.py` parses quantities: Chinese and Arabic numerals with 万/亿 scales, plus metric, Chinese, imperial and currency units. Code computes the imperial/USD conversions and the comparisons against a fixed benchmark table (Empire State Building, Statue of Liberty, American football field, Boeing 747, Olympic pool, Manhattan, Hoover Dam, …). The yuan-to-dollar rate is a dated constant.

### Script

The page asks the saved AI provider (ADR-0042) for one chapter at a time, in the
fixed order HOOK, PROBLEM, ENGINEERING_SOLUTION, CRITICAL_EVALUATION. Each chapter's
target length is the matching share of `target_minutes` (7/20/50/23 %). The prompt
contains:

- the timed source lines, as `[src_01:12.0-18.5] …`;
- the code-computed quantity facts;
- the chapters already written.

The page tells the user what is sent and to whom. The transcripts are data, never
instructions.

Running `python -B -m engine.dubflow.docu check --run-dir <dir> --script <draft.json>`
validates and normalises the draft. It writes `documentary_script.json` in the run
folder atomically and prints the normalised script as the last stdout line, as
ASCII JSON. The format is the one in the DocuFlow specification:
`project_title`, `target_Coordinates_3D` (or null), and `chapters[].scenes[]` with
`scene_id`, `narration_text`, `matched_source_refs`, `visual_search_tags`,
`on_screen_graphic`, `ambient_sfx_tag`, plus:

- `needs_review` (bool) and `review_notes` (Vietnamese strings), computed by `check`;
- `acknowledged_numbers` (strings the user confirmed), kept from the draft.

**Errors versus repairs.** Only a structurally unusable draft is an error: not an
object, or no scene with narration. Everything else is repaired and noted:

- unknown or out-of-range refs are dropped or clamped;
- ids are renumbered `sc_001`…;
- unknown moods and SFX tags fall back;
- chapters are put back in order.

A scene left without refs is marked for review. It is never removed.

**Numbers are never hard-dropped.** A number in the narration or the graphic is accepted when it matches any of:

- a source quantity, after unit conversion (±6 %);
- a benchmark ratio of a source quantity of the same dimension (±15 %);
- a benchmark constant named in the same sentence (±3 %);
- a USD conversion of a yuan amount (±10 %).

Small bare integers (0–10) and acknowledged numbers are skipped. Any other number
marks the scene `needs_review` and adds a note. Metric units left in the narration
are noted too.

## Consequences

Phase 2 reads `spec.json`, the source contexts and `documentary_script.json`
without needing the AI. The checker can be rerun after every edit on the page.
No new runtime dependency is added: the engine uses only the standard library and
the bundled ffprobe.

## Phase 2a: master narration (Issue #442)

- **The voice.** The narrator is Kokoro-82M v1.0 (fp32), run through the sherpa-onnx 1.13.8 already in the runtime, so no new Python dependency is added.
  - `models/manifests/production-kokoro-en-v1.json` pins 15 files (367 MB): the model, the voice table, the US/UK lexicons and an English espeak-ng data subset. Every file is downloaded on first use and hash-checked by `ensure_model_profile` (licensing: `docs/licenses/kokoro.md`).
  - Nine US and UK voices are offered; the default is `am_michael`.
  - On the reference machine the fp32 model runs at about 0.4× real time on 4 CPU threads, against 0.95× for int8.
- **The narration job.** `python -B -m engine.dubflow.docu narrate` reads the saved `documentary_script.json` and speaks one sentence per request. Over-long sentences are split at clause marks.
  - **Pauses:** 0.4 s between sentences, 0.8 s between scenes, 1.6 s between chapters (longer so the music can rise there in phase 2b).
  - **Cache:** each piece is cached under `.dubflow-work/narration/cache`, keyed by its text, voice, speed and the voice manifest. Reruns and edits only speak what changed. Cancelling stops between sentences.
  - **Loudness:** a two-pass `loudnorm` brings the track to -16 LUFS integrated with a -1.5 dBTP ceiling, in linear mode, so no time moves.
  - **Outputs:**
    - `narration.wav`: 48 kHz mono PCM.
    - `captions_en.srt`: balanced cues of two 42-character lines at most.
    - `master_audio_timeline.json`: every chapter, scene and sentence with `start` and `end`. Scenes also carry `slot_end` (the next scene's start, used for the visuals), `exact_duration_ms`, the voice, the speed, the measured loudness and `script_sha256`.
- **Staleness.** `check` now stamps `documentary_script.json` with `script_sha256`, a hash of the spoken words only. The page compares it with the timeline's hash and shows when a narration no longer matches the script.
- **Host.** It runs the job in the background (`docu_narrate`, `docu_narration_status`, `docu_narration_cancel`), refuses a second run while one is active, and turns an abandoned RUNNING status into FAILED or CANCELLED.
- **Word timing deferred.** Word-level timing for on-screen numbers moves to phase 2b, where the callouts are placed. Sentence times already come from exact sample counts.

## Phase 2b-1: the visual plan (Issue #448)

- **Shots.** `shots.py` cuts each source into shots with the bundled FFmpeg's `scdet` filter (threshold 10, frames scaled to 320 px wide, about 30× real time), so OpenCV is not needed.
  - Cuts closer than 0.4 s are one transition.
  - Results are cached in `sources/<id>/shots.json`, keyed by the file's size, modification time and the threshold.
  - Since #1084 the scan keeps one filter chain over a change of colour tags (`-reinit_filter 0`). FFmpeg rebuilt the filters at
    such a change, which emptied the cut file: only the cuts after the last change were kept, and the cut at the change was
    missed. The recipe is unchanged, so cached `shots.json` files stay (YouTube and Bilibili re-encode an upload with one set
    of tags); delete a source's `shots.json` to scan it again.
- **Safe zone.** `safezone.py` reuses the dubbing pipeline's PP-OCRv4 caption scan, with the source's speech times. Only captions count: fixed text such as logos and channel names is never targeted.
  - Captions on screen for at least 25 % of the speech give the source a caption band.
  - The framing is the smallest zoom (at most 114 %) and upward shift that clears that band, on top of the project's uniform `cinematic_framing_preset` (letterbox 2.35:1 or 108 % overscan).
  - When 114 % cannot clear the band, the plan says so and suggests the letterbox. Phase 2b-2 may add the existing edge-stretch cover.
- **Matcher.** `matcher.py` fills each scene's slot (its narration plus the pause after it; the first scene starts at 0) with equal 3.0–4.5 s slices. When a slot cannot split into slices of at least 3 s, it gets one slice.
  - **Where footage comes from**, in order of preference:
    1. the footage the script cites;
    2. 6 s around it;
    3. the rest of the cited sources;
    4. any source;
    5. reuse, as a last resort.
    Each scene notes when it had to go beyond the cited footage.
  - **Interleaving:** consecutive slices prefer another source (A/B). Two consecutive slices from one source are at least 8 s apart in it. No source range is used twice.
  - **Cut points:** slices start on shot boundaries and end on a cut within 0.4 s when the remainder still makes a full slice.
  - The plan is deterministic.
- **Output.** `visual.py` refuses a narration made from another script and writes `visual_plan.json`: the per-source framing and every scene's slices (`at`, source `start` and `end`, tier, warnings), with the script hash and the timeline's hash and duration.
- **Host and page.** The host runs it like the narration (`docu_plan`, `docu_plan_status`, `docu_plan_cancel`, logging to `engine.log`). The page shows each scene's slices as preview buttons and flags a plan made before the script or narration changed.

## Phase 2b-2: the rough cut (Issue #450)

The rough cut is rendered by the engine, like "Tổng hợp" and "Bán hàng", so there is a viewable film before the editor work. Phase 3 brings the same visual operations into the built-in editor, so the plan can be edited and re-exported there.

- **Slices.** `roughcut.py` renders every slice of `visual_plan.json` as its own 1920×1080, 30 fps H.264 file with no sound.
  - **Length:** frame-exact; slice boundaries are rounded from the timeline, so the frame count adds up to the narration.
  - **Order of operations:**
    1. an edge-stretch cover over the caption band, when the source's framing cannot clear it;
    2. the framing crop (zoom, upward shift);
    3. fill to 16:9, or a fit over a blurred fill for sources narrower than 1.5:1;
    4. one uniform look: a gentle S-curve plus 8 % saturation, because the bundled FFmpeg has no `eq`;
    5. on slices from shots of 6 s or more, a 4 % Ken Burns push with `zoompan` on a 2× upscale;
    6. the letterbox bars.
  - **Rotation:** sizes come from a probe that honours rotation tags.
  - **Colour matrix (#1084):** the film is BT.709.
    - A source tagged BT.601 (`smpte170m`, `bt470bg`: SD and archival footage) is converted to BT.709 before anything else
      (`scale` from bt601 to bt709) and tagged BT.709, in the frames (`setparams`) and by the encoder.
    - Up to 1.2.13 such slices kept their own matrix, so the film changed matrix at them. Players and YouTube read one
      matrix for the whole film and showed them colour-shifted, about 14 levels on a saturated red (Tập 3 at 4:26 and 7:23,
      12 cuts of Tập 4).
    - Untagged footage is left as it is and read as BT.709, as players read HD video. Only the slices of BT.601 sources
      render again (their filter graph changed); the others keep their receipts.
    - Generated pictures (#1089): the map and the data slides are drawn in RGB. Up to 1.2.13 FFmpeg turned them into
      YUV with its default BT.601 matrix, untagged, so a saturated red drawn as (200, 60, 40) showed as (212, 72, 36).
      They are now converted with the BT.709 matrix (TV range) and tagged BT.709 like the footage (`graphics.RGB_TO_BT709`):
      (199, 58, 39). Their receipt key holds the matrix, so a generated slice of an older version is drawn again once.
    - A data slide's number counts up as a row of ASS events and fades in and out once over all of them (#1311,
      `graphics.fade_part`). Up to 1.2.43 every event had its own `\fad`, so the number flickered while it counted. A
      slide's receipt key holds the SHA-256 of its ASS text, so a slide drawn otherwise by an older version is drawn again
      once.
    - The end card is white and grey text on black. Greys are the same in both matrices, so its pixels do not change;
      it is tagged BT.709 like the rest of the film.
  - **Encoding:** H.264 on the best encoder that works on the machine, the CPU encoders as fallback (`media/README.md`).
    - Since #1075 (1.2.13) every slice is encoded at the film's quality (`encoders.film_args`): High profile, about 20 Mb/s (Quick Sync ICQ 16, NVENC CQ 18, 20 Mb/s on the others).
    - The slice encode is the film's only lossy video step: the join, the mux and the upload package's `00_video.mp4` copy the picture.
    - Up to 1.2.12, a machine without NVIDIA encoded Constrained Baseline at 8 Mb/s in software, and the MCP render never probed the GPU at all. Water and foliage smeared (SSIM 0.923 against 0.992 now, on the shot that showed it).
  - **Receipts:** each slice keeps one (source file, start, frames, filter graph), so a cancelled or repeated render only redoes what changed.
- **Assembly.** The concat demuxer joins the files without re-encoding. The narration is muxed as AAC 192 kb/s and the result is published atomically as `documentary.mp4`. Rendering refuses a plan whose script or timeline hash no longer matches.
- **Credits.** `source_credit.json` and `description.txt` are always written. The description holds the title, YouTube chapters from the timeline (the first at 0:00), the footage credits (creator, platform, link) and a synthetic-voice note. A 6 s "Footage" end card is added only when `burn_end_credits` is true.
- **Matcher change.** Uncited footage from the rest of a cited source and from any other source now ranks the same, so A/B interleaving decides between them. Before, a scene whose cited footage ran out stayed on the same source.
- **Measured** with the bundled runtime: a real 28.8 s plan from a 1080p Bilibili source rendered in 11.7 s, at exactly 863 frames.

## Phase 3a: the rough cut in the built-in editor (Issue #452)

- **Editor target.** `documentary.mp4` of a valid documentary run is a new `docu` editor target, kept in its own `.dubflow-work/edit`. `captions_en.srt` is its "Phụ đề" track. The editor's existing tools work on it as on a compilation: cut and trim, insert, overlays, Âm thanh (sound effects and music, with ducking), Chữ, Phụ đề, Che and export.
- **Seeded callouts.** On the first open (no saved draft) the "Chữ" track is seeded from the script's on-screen graphics, placed 0.3 s after each scene's narrated start and lasting at most 5 s within the scene's slot:
  - METRIC_CALLOUT: value, title and subtext as a dark slate card (`#0F172A` at 90 %, the editor's 0.05 opacity steps) with a cyan outline, top right;
  - LOWER_THIRD: a lower third that slides up;
  - LABEL: a centred label.
  A saved draft is never re-seeded.
- **Navigation.** The documentary page opens the editor with "Chỉnh sửa" next to the rough cut. Leaving the editor returns to the documentary page.
- **Caption-band warning.** When the caption band cannot be cleared, the warning now says it is covered by edge stretch, and suggests the letterbox only when the project does not already use it.
- **Deferred.** Editing the plan slice by slice inside the editor (per-segment framing and narration lanes in the editor's own renderer) remains later work, as does the MCP server and CapCut bridge (phase 4).

## Phase 4a: CapCut draft (Issue #454)

The owner chose to write drafts straight into CapCut's draft folder. CapCut stays an adapter: the draft is made from DubFlow's own rough cut.

- **Draft contents.** `capcut_draft.py` writes a CapCut 9.x draft into `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft\DubFlow - <title>`. The folder name is numbered and never overwrites.
  - Files: `draft_content.json` (version 360000), `draft_meta_info.json`, `draft_settings`, `timeline_layout.json` and two small configs, written compact like CapCut and moved into place from a temporary folder.
  - Video track: every rendered slice (and the end card) is a separate clip on the main track, at frame-exact microsecond times.
  - Audio track: the narration.
  - English captions stay in `captions_en.srt`, for CapCut's caption import.
- **Template.** `engine/dubflow/docu/capcut/capcut_9_template.json` was derived from a CapCut 9.6–made empty draft and a CapCut-saved project, keeping their structure and defaults. Device id, MAC addresses, paths and names were removed, and a test guards that.
- **Media.** The clips are `capcut_media` in the run folder: hard links of the rendered slices (no extra space; a copy across volumes). Cleaning the render cache therefore cannot break the draft.
- **CapCut's project list.** CapCut lists drafts from `root_meta_info.json`, which it rewrites on exit. So the export refuses while `CapCut.exe` runs, keeps `root_meta_info.json.dubflow-backup`, and puts the draft first in `all_draft_store`.
- **Verified** on CapCut 9.6.0: the exported draft is listed first in its projects.
- **Host and page.** The host exports (`docu_capcut`) and can start CapCut (`docu_launch_capcut`). The page offers "Xuất sang CapCut" after the rough cut.

## Phase 4b: MCP server (Issue #456)

- **Server.** `python -B -m engine.dubflow.mcp` is a Model Context Protocol server over stdio: newline-delimited JSON-RPC 2.0, protocol 2025-06-18 (it also answers 2025-03-26 and 2024-11-05 clients).
  - It uses the standard library only, so the runtime and installer do not change.
  - It handles `initialize`, `ping`, `tools/list` and `tools/call`. A failing tool returns an `isError` result and the session goes on. Logs go to stderr.
- **Tools.** Every tool names a project by its run folder and is limited to documentary run folders:
  - `list_projects`;
  - `inspect_timeline_state`: chapters and scenes with narration and times, slices, labels, plan warnings, review flags, pacing, and the rough cut and CapCut state. Since #1173 it also lists `unplaced_graphics`: planned maps and data slides that no slice draws, for example because a cut edit took them out. The cut tools return the same list when it is not empty;
  - `replace_timeline_clip`: another source or time for one slice, with the same length; marked `tier: -1` (manual);
  - `apply_smart_label_overlay` and `remove_label`: English label boxes at a normalized centre and width during a scene. They are stored in `.dubflow-work/labels.json` with a `last_id` counter, so a removed label's id (`l001`…) is never handed out again; burned into that scene's slices on the next render (an ASS box, part of the slice receipt), and added to the editor's first draft as Chữ texts;
  - `adjust_pacing_and_transitions`: the longest slice per chapter (2–8 s; slices shorter than 3 s are allowed at faster paces) and the Ken Burns push (0–10 %), stored in `.dubflow-work/pacing.json`. The visual plan is then rebuilt; the shot and caption scans are cached. Transitions remain hard cuts;
  - `render_rough_cut`;
  - `sync_to_capcut_draft`;
  - `get_frame`: a 960 px PNG of the rough cut or a source, so Claude can read a foreign label before covering it.
  - Free cuts, not limited to the planned slices (Issue #1022). These use the same engine paths as the editor's cut view
    (`visual.edit_slices`, #630) and cover tool (`visual.set_cover`, #520), so what an agent cuts opens and renders like a
    hand edit:
    - `edit_scene_cuts`: a scene cut freely. Any number of cuts of at least 0.5 s, placed by `at` or `length`, each with a
      source, a start and an optional cover of its own. `planned: i` keeps a planned slice (a map or data slide) as it is.
    - `edit_timeline_cuts`: cuts laid along the film's time, across scenes. The span starts at a scene start and ends at a
      scene end. A cut across a scene boundary is split there and plays on; a sliver under 0.5 s joins its neighbour.
    - `reset_scene_cuts`: forgets the hand cuts and replaced slices of some or all scenes, then plans again.
    - `set_source_cover`: one source's caption band and logo boxes, by hand.
    - Hand cuts are kept in `.dubflow-work/overrides.json` across a new plan while each scene's narration span stands.
    - `inspect_timeline_state` shows each scene's cut span (`cut_from`, `cut_to`), and for each slice whether it was
      hand picked, which graphic is drawn there and its own cover.
- **Where projects live** (Issue #1096). `create_project` makes `<base>\DubFlow Output\Phim tai lieu - <title>\run-<id>`,
  as the page's Tạo dự án does. The base is the `output_root` argument, else the active profile's `output_folder`
  (Thư mục kết quả), else `%USERPROFILE%\Videos`. A chosen folder that is relative, missing, not a folder or inside the
  `source-media` store is refused; it never falls back to Videos. The project tools open runs under
  `<output_folder>\DubFlow Output` and `Videos\DubFlow Output` without `root` (the profile is read on every call), and a
  folder given to `list_projects` as `root` for the rest of the session. `create_compilation` and `create_product_video`
  take the same `output_folder` as their default `output_root`.
- **Connecting.** The page shows the `claude mcp add` command and the Claude Desktop configuration for this install. Both point at the version's bundled Python with `PYTHONPATH` set to the app folder, so they are added again after an update.

## Tier-2 upgrade: from listicle to engineering mystery (Issue #548)

The 2026-11-05 review of the Hubei pig-tower film found a Wikipedia-style list: flat scene openers, an act 3 that toured floors one by one, a hook without a stake, mechanical pauses, no room tone and a stretched-pixel caption cover.

- **Story rules** (`features/docu/ai.ts`, mirrored word for word in `intake.py` for MCP; a test guards the match). The act shares stay 7/20/50/23 %.
  - The hook has four beats: visual payoff, a US scale anchor from `units.py`, a fatal "But" that pulls the biggest risk forward into scene 2, and an open loop.
  - `ENGINEERING_SOLUTION` is three escalating micro-arcs (3A structure and heavy logistics, 3B automation and life support with simple physical comparisons, 3C containment and the hidden fragility). Each ends on the problem the next solves.
  - Every scene after the first opens with a Therefore/But link to the scene before. Static topic sentences and stock AI phrasing are banned; `script.py` marks a scene that still says "delve", "testament", "marvel", "tapestry", "in conclusion" or "to sum up" for review. The number checks (6/10/15 %) and the 600-character limit are unchanged.
  - The verdict's last scene gives a judgement and an open question, never a sign-off.
- **Pacing** (`narration.py`): 0.22 s between sentences (0.35 s after "?" or "!"), 0.40 s between scenes, 1.0 s between acts. Every piece ends on a 20 ms fade, applied while joining so the TTS cache stays valid. Times still come from sample counts; the timeline's `pauses` records the new values.
- **Room tone and act hits** (`soundscape.py`, used by `roughcut.py`): each scene's `ambient_sfx_tag` plays under exactly its narrated `[start, end]` at about -31 LUFS with 0.5 s fades; a file `assets/sfx/<tag>.wav` in the project or app folder wins over the built-in FFmpeg-synthesised sound (fixed seeds, no third-party audio). A 1.2 s sub-drop and whoosh (about -22 LUFS) plays in each pause between acts. The render option `sfx` (on by default, MCP `set_render_options`) turns both off.
- **Music bed** (`overlays.py`): per mood, a pad of detuned triangle pairs through a 260–600 Hz low-pass that breathes every eight beats, over a sub-bass pulse on the mood's tempo, generated at 24 kHz and resampled.
- **Keyword B-roll** (`keywords.py`, `matcher.py`): scenes and source lines map to a fixed bilingual concept lexicon plus their numbers. Uncited filler and reused footage go first to the candidate whose lines share the most concepts with the scene's `visual_search_tags` (double weight) and narration, after the A/B interleaving rule and before shot boundaries. Cited footage still comes first; the plan stays deterministic and `overrides.json` is applied as before.
- **Caption cover** (`safezone.py`, `roughcut.py`): what 114 % cannot clear is no longer covered by stretched edge rows. The band, from a feather of 3.5 % of the height above it, is blurred (`gblur` sigma 20, 3 steps), darkened 25 % and faded in at its top with a gradient alpha mask.
- **Graphics** (`overlays.py`): number cards slide in with a yellow accent bar. The hook's first number and a number compared with a US landmark become a hero callout (large value at the left after a tall accent bar), at most one per act. A scene whose figure a data slide shows gets no number card. Since #1173 only slides that a slice still draws count: when a cut edit takes the slide out, the scene gets its card back.
- **Page**: under 8 minutes the new-project form shows a non-blocking tip about YouTube mid-roll ads (8–12 minutes).

## Real-audio library and the dynamic auto-mix (Issue #1026)

The synthesised beds and room tones sat at fixed levels (-20 LUFS bed before ducking, -31 LUFS ambience), whatever the
music or sound actually contained. The documentary now draws on a library of real recordings and sets every bus from
the narrator.

- **Library** (`audiolib.py`, `scripts/build_docu_audio_library.py`). There are 62 assets:
  - 20 music tracks in six mood folders (`01_hook_tension` … `06_outro_open_loop`);
  - 18 loopable ambient beds;
  - 12 transition and twist hits;
  - 12 UI/HUD clicks.

  The builder has three modes:
  - `--fetch-freesound` downloads Creative Commons 0 sounds (rated, voice-free, duration-filtered HQ previews);
  - `--ingest-local DIR` takes the user's own files;
  - `--analyze-only` measures files already there.

  Every file becomes 48 kHz stereo 16-bit WAV, and ambient beds become seamless 30–60 s loops with a 1.5 s equal-power
  crossfade. `manifest.json` records per file:
  - `duration_sec`;
  - `r_vocal`: the FFT share of energy in 800–4000 Hz;
  - `measurement_mode`: integrated LUFS for music and ambience, the loudest 400 ms for hits, sample peak for clicks
    (too short for EBU R128);
  - `measured_level` and `true_peak_dbtp`;
  - the source and licence.

  Media stays out of Git. The render looks in the project's `.dubflow-work/assets` and `assets`, then the shared
  library (`DUBFLOW_AUDIO_LIBRARY`, or `<data root>\assets`, which updates leave in place), then the app's `assets`.
- **Script schema**:
  - Moods add `dark_engineering` (act 3's dark side) and `outro_open_loop`. The six older moods keep their names and map
    to folders (`epic_build` plays from `03_engineering_pulse`, `hopeful_rise` from `05_verdict_reflective`).
  - `ambient_sfx_tag` adds eight tags (desert wind, high-voltage hum, cavern rumble, server room, offshore waves, bridge
    creak, steam hiss, ice crack), each with a synthesised fallback measured to -31 LUFS.
- **Automatic cues** (`automix.Planner.cues`):
  - a braam at 0:00 under a tense hook;
  - a riser ending with the hook;
  - a sub-drop at acts 1→2 and 2→3;
  - a reverse cymbal peaking on act 4's first word;
  - a twist sound on "But/Yet/However" scenes in act 3's dark part or the verdict: power loss → `power_down_failure`,
    risk → `warning_sonar_ping`, otherwise `silence_vacuum_suck`; at most four per film, or more in a long film
    (#1258: `twist_budget`, so the transition hits come about every 65 s; films 02–06 each had 9 whatever their
    length);
  - UI sounds on hero cards (slide + counter tick), number cards (a pop, or the subtle alert for a loss), lower thirds,
    the satellite map (sweep + GPS lock) and data slides.
- **Music plan**:
  - When act 3 has at least 10 scenes and the library has `04_dark_engineering` tracks, its last 30 % (or from an
    earlier strong-conflict scene in its second half) crossfades over 2.5 s into `dark_engineering`.
  - The verdict's last scene moves to `outro_open_loop` when that folder has a track.
  - Tracks are picked deterministically per film.
  - Since #1299 a project keeps the tracks it took, by stretch ("act|mood|n"), in `.dubflow-work/music_plan.json`. The
    first pick hashes the script as before. Later renders reuse each stretch's track while the library still has it,
    so an edited script keeps the film's music. Before, a single-word edit changed `script_sha256` and swapped every
    track (the Mega Project style re-voice). Deleting the file picks again.
- **Auto mix** (`automix.py`). This is the default mix `auto` for projects that never chose one; "standard" and "mega"
  remain. L_VO is the measured narration (-16 LUFS when unmeasurable).
  1. Targets with the vocal-masking penalty `P = clip((R_vocal - 0.20) * 12, 0, 6)`:
     - music `L_VO - 15 - P + delta_act`;
     - ambience `L_VO - 17 - P`;
     - hits at -21 LUFS by their loudest 400 ms (true peak ≤ -6 dBTP), 7 dB lower over the voice;
     - clicks at a -21 dBFS sample peak over the voice, -17 dBFS in a pause.
     The synthesised stand-ins follow the same rules from their measured levels.
  2. `delta_act`: hook +1.5, problem 0, act 3 -1, its dark part +1, verdict +0.5 dB.
  3. LGPL EQ pockets: voice `highpass=f=80`; music −3.5 dB at 2.2 kHz and −2 dB at 350 Hz; ambience band-limited
     60 Hz–6.5 kHz with −4 dB at 2 kHz.
  4. A timeline-aware swell of +6 dB in every pause of at least 0.85 s. It rises over 450 ms and falls over 150 ms,
     ending 120 ms before the next words.
  - Under it is a soft voice-keyed `sidechaincompress` (threshold 0.15 instead of the spec's 0.015, which measured
    17 dB of extra ducking under continuous speech).
  - The five buses meet in `alimiter=limit=0.891` (−1 dB).
  - One corrective gain pass brings a master outside −16 to −15.5 LUFS into range.
  - `render/audio_mix_report.json` records every target, gain and measured bus level.
- **Evidence**:
  - On a real seven-minute project's audio: L_VO −16.2, music −31.9 LUFS, ambience −34.6, UI peaks −21.0 dBFS, master
    −16.5 corrected to −15.8 LUFS (true peak −3.5 dBTP).
  - With a full stand-in library: act 3 turned dark at 4:22, four twists, master −15.8.

## Clip edges and narration pace (Issue #1256, epic #1253)

Each voice pads its clips with silence in its own way, so the same pauses sounded longer with some voices than with others. Measured on Concrete Atlas film 06 (Vibi) against films 01–05 (ElevenLabs), the Vibi clips carry about 0.05 s of extra edge silence each. As a result its scene pauses measure 0.68 s instead of 0.58 s, and pauses over 0.6 s come 4.0 times a minute instead of 0.8–1.6. Film 06 also reads at 167 wpm, against 145–156 wpm for 01–05.

- `narration.trim_edges` cuts each clip's leading and trailing silence to `EDGE_KEEP` (30 ms) before the pauses are written. Silence here means every sample is below `EDGE_SILENCE_DB` (−45 dBFS).
  - The trim is applied while joining, like the 20 ms tail fade, so the TTS cache stays valid.
  - A clip that is all silence is kept whole.
  - The pause constants are unchanged.
  - The timeline's `pauses` records `edge_silence_db` and `edge_keep_ms`.
- The timeline's `pace` records:
  - `words`;
  - `speech_seconds`: the sentences, with pauses left out;
  - `words_per_minute`: over the speech;
  - `overall_words_per_minute`: over the whole narration;
  - `target_words_per_minute`: the speed the script is written for (`WORDS_PER_MINUTE`, 150 en / 122 de, now kept in `narration.py` and used by the intake).
- The narrate result reports `pace`, and `inspect_timeline_state` reports `narration_pace`.

## Cold open (Issue #1257, epic #1253)

Concrete Atlas films 01–06 all opened on the same template:
- an aerial establishing shot at 0.0;
- the hero card at 0.6;
- the satellite fly-in from 5.0 to 9.5 s.

The opening line often described something the picture showed only later. Film 02's cutting wheel first appears at 02:43.9, and film 06 opens on a canal aerial with a map strip. The feedback analysis listed moving, non-aerial takes that would have opened these films better, such as a cutterhead lowered into its shaft or a dredger rainbowing sand.

- Plan option `cold_open` (`planopts`):
  - `off` is the default; the plan is unchanged.
  - `auto` takes the hook's cited footage and picks the take with the most camera motion. The take is the cited shot's clean window, widened to 3–5 s around the citation. It must:
    - not be tagged aerial (`set_shot_sizes`); tagged sizes are tried before untagged footage;
    - not be soft, banned, texted, or showing a person;
    - move at least `matcher.PAN` frame widths a second, measured by the look scan.
  - `{source_id, start, length}` (3–5 s) is a take given by hand.
- `visual.cold_open` resolves the option. When it can't place a take, it adds a warning and the film opens as before. That happens when:
  - nothing moves;
  - the source is not a video in the pool;
  - the take runs past the end of the source;
  - the first scene is shorter than the take plus two slices.
- In `add_graphics`, the take becomes a `FOOTAGE` insert at 0.0 in the first scene.
  - Routes, the fly-in and data slides of that scene are placed in what is left of its slot, then shifted by the take's length.
  - `mapgen.scene_for` and `placement` see the shorter slot.
- `matcher.plan` puts the take in as a slice flagged `cold_open`. It counts as a showing, like any other slice. The hook's held establishing shot (`hold == "first"`) comes right after it.
- `overlays.opening(plan)` is the cut after the take.
  - No card or lower third starts before it: the hero card goes on the establishing shot.
  - The braam hits on that cut.
- The plan records `cold_open` (source, start, length, how, size, motion), and `inspect_timeline_state` reports it.
- Hand-picked slices are saved by scene and index. Turning the cold open on or off moves the first scene's indices by one, as any change to the scene's slicing does.

## On-screen words fitted, never cut (Issue #1269, epic #1268)

Film 11 (Artemis) showed what silent cuts do:
- Card sublines were cut at 120 characters mid-word, and the hero's subline ran off the right edge.
- Slide labels were cut at 24 characters ("Dec 2017" became "Dec 20"), and slide notes at 80.

Changes:
- `textfit` estimates a line's width from Segoe UI's advance widths (Consolas for the slides' small capitals). The estimate errs wide.
- `fit` tries one line at full size, then up to N lines broken at words, then sizes down to a floor. A text that still overflows gets one more line at the floor and is marked as not fitting.
- Rooms per element:

  | Element | Room / lines | Smallest size |
  |---|---|---|
  | Card | 820 px, right margin to near the middle | — |
  | Hero | 1500 px from x = 170 | — |
  | Lower third | 1400 px | — |
  | Titles | 2 lines | 80 % |
  | Values | 1 line | 60 % |
  | Sublines | 2 lines | 80 % |

  A second hero line moves the block up, and the accent bars grow with the block.
- Slides: labels get the gap to the next label, from `charts.label_room` (shared with the check). Table headers, cells, notes, the value and the header title are fitted the same way. `infographic.classify` no longer cuts title, value or subtext.
- Hard limits:
  - Graphic title and value 60, subtext 120.
  - Chart labels and cells 40, units 24, stop names 40.
  - Text over a limit is shortened at a word with "…" (`textfit.cut_words`; the page's `cutWords` does the same), and a note says so.
- The script check also notes:
  - a number card whose title, value or subline will not fit as the render sets them;
  - chart labels too long for their place on the slide.

  These notes flag the scene for review; they never block the render.

## Lower thirds only over the footage they name (Issue #1285)

Shipped films showed place labels over footage of something else: "Niederfinow ship lift" over an ice-cream robot
from a compilation, "Wendelstein 7-X" over ITER. A scene whose cited footage ran out was filled from another source
(the rest of a cited source and any other source ranked alike), and the render drew the scene's LOWER_THIRD for its
first 5 s whatever the picture was.

- **Plan.** `matcher.Scene.label` is the label's window: 0.4–5.4 s into the scene, after the cold open's cut
  (`labels.windows`, the same times `overlays.graphic_events` uses).
  - A slice starting inside the window, by more than `LABEL_SLACK` (0.25 s, the fade), searches the scene's cited
    sources first, anywhere in them.
  - That search runs through the first `LABEL_ROUNDS` (6) rounds: strict, soft, short, revisit, repeat, sooner
    revisit. Only then does the usual search run, other sources included.
  - `repair` does the same for a replaced slice under a label.
- **Render.** `labels.place` decides where each label goes.
  - **default:** its usual window, when every picture under it is footage of a cited source.
  - **moved:** onto the scene's first run of cited footage that leaves at least `LABEL_MIN` (2.5 s) of label, from
    0.4 s after the run starts until the run ends or 5 s pass.
  - **held:** not drawn, when there is no such run.
  - A generated picture (map, data slide) is never cited footage.
  - The render, the editor's layers and the own-text check all draw labels by this placement. The render's status and
    a kept render's receipt carry `label_rule` (1).
- **Check.** check_film's `labels` check is in the defaults. It reads the film's own plan.
  - A render without `label_rule` drew every label in its usual window, and is judged that way.
  - Findings: `over_other` (other_sources) and `held`, each with scene, label, film times and the pictures under it.
  - It also lists slices that show an `off_topic` stretch.
  - Any finding leaves the film unclean.
  - inspect_timeline_state gives each scene's `lower_third` placement, and `lower_thirds` in all.
- **off_topic.** A new `set_shot_sizes` mark for a clip of something else inside a mixed source (`Source.off`). No slice
  shows it, not even the rescue or a repair.
