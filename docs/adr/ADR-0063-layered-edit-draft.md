# ADR-0063: The layered Chỉnh sửa draft from two named renders

Status: Accepted. Issue #1074.

## Context

A documentary rendered with the auto mix (#1026) has every layer burned in: the act music, the ambience, the transition
and UI sounds, the number cards, the lower thirds. Chỉnh sửa can cut that film, but it cannot move, mute or restyle
any of those layers.

For the four Mega Project films of 2026-12-02 this was fixed by hand, outside DubFlow:

- each film was rendered twice, once full and once as picture and voice only;
- `make_edit_draft_ep.py` (sandbox) rebuilt every layer of the full render as a Chỉnh sửa item over the clean film;
- `draft_mixdown.py` mixed that draft down and measured it.

The hand steps worked, but they lived in a sandbox. Their drafts also ducked the narration 4 dB under the music for the
whole film. `duck_db` lowers the *main* sound while a clip plays, and the sandbox mixdown ignored it.

## Decision

1. **`make_edit_draft` (MCP) and `python -m engine.dubflow.docu edit-draft`** build the draft
   (`engine/dubflow/docu/edit_layers.py`). They take a project, the name of its full render and, optionally, the name
   of its picture+voice render (both from `render_rough_cut save_as`).
   - **The full render must have burned layers and must use `mix auto`.** Its saved `audio_mix_report.json` is the
     source of truth for every sound.
   - **The clean render must burn nothing:** graphics, captions and sfx off, music none. Without a name, the current
     `documentary.mp4` is used if its render status says it is clean.
   - **Both renders must last the same time**, within 0.5 s.
2. **What the draft holds** (schema 4, the editor's own limits and id scheme):
   - **Music.** One clip per music span of the report.
     - It plays the same library track, or the synthesised pad, with the engine's EQ pocket baked into a FLAC working
       copy.
     - Its level is `target + act delta - measured`, with the music bus's cross-fade windows and fades.
   - **Ambience.** One clip per ambience stretch.
     - The tag's file goes through the ambience EQ, at `L_VO - 17 - P_mask`, with 0.5 s fades.
     - Each clip starts at `start mod loop length`, the part of the loop the full render played there.
   - **Transition and UI cues.** Each one sits at its time and gain. A gain above the editor's 2x volume is baked into a
     working copy.
   - **Texts.** The number cards, the hero card and the lower thirds become Chữ texts, at their film times and in the
     film's look.
   - **Captions.** The English captions become an editable Phụ đề track, never burned on export. The YouTube package's
     `04_captions_en.srt` is used when present, else `captions_en.srt`.
   - **Markers.** One marker per act, one for act 3's dark turn, one per scene.
   - **No clip ducks the narration** (`duck_db` 0).
   - **What the editor cannot play is left out and said in the report:** the music's swell in pauses and the soft
     sidechain on consonants.
3. **Loudness.**
   - The draft's sound is mixed down offline with the editor's own export chain (`edit.rs mixed_script`):
     - main volume;
     - every clip trimmed, faded, set in volume and delayed;
     - a sum without normalisation;
     - the -1 dB limiter.
   - The mix is then measured with ebur128.
   - A uniform trim of every level brings it into -16 to -15.5 LUFS, as the full render's master correction did. The
     trim is at most ±6 dB in two steps, because the limiter can hold the first one back.
   - The report gives the result before and after the trim, the true peak and the full render's correction.
4. **Install.**
   - **The draft replaces `.dubflow-work/edit/project.json` atomically.**
   - **The user's previous draft is saved first as a version** (Phiên bản, `versions/v-<ms>.json`). The draft is
     re-read right before the install, so edits made during the build are what gets saved. A layered draft nobody has
     edited since is not saved again.
   - **The new draft is saved as a version too.**
   - **When a named clean render is given, it becomes `documentary.mp4`** (a hard link), because Chỉnh sửa always
     edits that file.
   - `install: false` writes `layers_draft.json` beside the draft instead.
   - `layers_report.json` is always written.
5. **Live pickup.**
   - The draft carries `agent: {id: "layers-<ms>"}`. The editor's own saves leave it out.
   - An open Chỉnh sửa on a documentary polls the host's `edit_draft_mark` every 3 s while the window is visible.
   - When the mark changes and nothing of the editor's own is pending (every change on disk, nothing dragged, exported,
     rendered or unapplied), it reopens the film on the new draft.
   - If changes are pending, it says the new draft is in Phiên bản. The editor's next save would then replace it on
     disk.
6. **The app action.** "Tách lớp để chỉnh" on a film the auto mix made now does three things:
   - it keeps the film as the render `ban-day-du-truoc-tach-lop`;
   - it renders picture and voice only (sound effects off as well);
   - it then runs `docu_edit_draft` and reopens on the layered draft.

   Films made with another mix keep the earlier split (Issue #525): the bed as one clip, the cards as texts.

## Consequences

- An agent hands a finished documentary to the editor with one tool call after two renders, never through CapCut.
- The layered draft reproduces the full render's levels within the trim. On the Glass Sphere film (611.8 s) it gave
  -15.7 LUFS at -2.2 dBTP after a +0.45 dB trim, against the full render's +0.55 dB correction. The music sits lower
  in pauses than in the full render, which swelled it.
- The layered draft starts from the whole film. The previous draft's cuts are kept only in Phiên bản. Cutting first
  and splitting afterwards needs the cuts redone.
- The working copies sit in `<run>/layers/edit/`. Their names carry a hash of the recipe, so a rebuild reuses them.
- A draft for a documentary run that DubFlow did not record is written beside the run, where Chỉnh sửa does not read
  it. Projects made through the app or MCP are recorded.
