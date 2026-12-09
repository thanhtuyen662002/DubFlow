# ADR-0073: Documentary calls to action as inserts

Status: Accepted. Issue #1223. Builds on ADR-0049 (documentary rough cut), ADR-0062 (clean picture, film check),
ADR-0063 (layered edit draft) and ADR-0066 (cloud voices through the app).

## Context

The season-2 English films (Shenzhen–Zhongshan Link, Pinglu Canal, Sichuan–Tibet Railway) and their German versions
need two calls to action, spoken by the film's own narrator with a small animated card:

- mid-film: "like and subscribe";
- at the end: "comment and subscribe".

The films' picture has already been checked frame by frame (`check_film`, hours a film). A CTA must not change that
picture. A CTA laid over existing footage would change frames that were checked, and its line would talk over the
narration.

## Decision

1. **A CTA is an insert.**
   - The mid CTA is a short bumper at a scene boundary that is also a slice boundary.
   - The end CTA is a bumper after the last scene, before the end card.
   - The length is `max(3.8 s mid / 4.6 s end, 0.30 s lead + the line + 0.7 s / 1.0 s tail)`.
   - Every slice keeps its encode and its receipt. The insert is a part of its own (`cta-<kind>.mp4`), put in
     `concat.txt` after the slice it follows. Everything after it plays that much later.
2. **Options are per project** (`.dubflow-work/cta.json`, MCP `set_cta`):
   `{enabled, mid: {after_scene: "auto" | "sc_NNN", text}, end: {text, label?}}`.
   - `auto` is the chapter boundary nearest the middle within 45–55 % of the runtime; else the scene boundary nearest
     the middle in that window; else the chapter boundary nearest the middle.
   - Within each of those, a cut between two camera shots comes first: an insert where one shot goes on across the
     scene boundary would cut away from it and come back (`splits_shot`). A named `after_scene` there gets a warning.
     A boundary whose cut falls inside a spoken line is never taken.
   - A boundary is never inside the hook (the first 60 s, or the hook chapter if it is longer; 0.5 s slack, because
     a chapter ends at its pause, a few ms after the cut).
   - `after_scene` must be a narrated scene and not the last one.
   - The text is written per film, in the film's language. A line over 9 s is refused; one over 5 s gets a warning.
3. **Voice: the narration's own.**
   - Each line is read with the producer, voice and speed of `master_audio_timeline.json`.
   - The line is trimmed and brought to the narration's integrated loudness (true peak ≤ −1.5 dBTP). A peaky line
     the ceiling would leave quieter goes through a soft look-ahead limiter (at most 6 dB off its peaks) instead.
   - It is cached by `(recipe, producer, voice, speed, spoken text)` in `.dubflow-work/cta/voice`. A render never
     pays twice, and a changed line is the only one read again.
   - A cloud narration's settings (`narration/vibi_voice.json`) must still be the narration's voice.
   - When every line is already in the shared cloud cache (`models/vibi-cache`), the MCP server reads it with no key.
   - Otherwise the request goes to the open app (inbox kind `docu_cta`). The app copies the narration's settings into
     the CTA job's folder and reads them back with the keys saved today (`vibi::narration_again`). It runs
     `python -m engine.dubflow.docu cta-voice` with the keys in the environment only.
   - The job's status reports the characters, the estimated credits and the balance before. It never reports a key.
   - An on-device (Kokoro) narration's lines are read by the MCP server itself.
4. **The audio goes in inside the pause.**
   - The narration (48 kHz) is split at `sample`, the point nearest the cut that is at least 60 ms inside the pause
     between sentences. A scene's first word can start a few ms before its picture cut.
   - A cut more than 0.25 s from any pause is refused.
   - The span is `frames × 1600` samples (the lead, the line, silence), with a 5 ms fade either side.
   - The picture shifts at `frame / 30`, the audio at `sample / 48000`. Both move by the same length, so everything
     after the insert stays frame-exact.
5. **Picture under an insert: never a freeze or black.**
   - Tiers, in order:
     - `continue`: the previous slice's shot, continued past its end from the exact next frame. It keeps the slice's
       crop, inside a clean window, and its push carries on gently.
     - `lead_in`: the next scene's first shot, started earlier and still into its cut.
     - `chapter`: a clean window no slice shows, from a source of that chapter.
     - `film`: the same from any source of the film.
     - `repeat` (last resort): the footage shown farthest away, framed tighter with a slow pull.
   - It is never footage another slice or the other insert shows (1 s margin either side). It is never a still, a
     screen recording, a map or a slide.
6. **The card is ASS, drawn on the insert only.**
   - 1920×1080, lower left: x ≥ 96, never past the centre, bottom 78 px above the frame or any letterbox bar, higher
     above burned captions. It fades and rises 24 px into place, and fades out before the insert ends.
   - Mid: a thumbs-up, a red SUBSCRIBE pill, a cursor that presses it (the pill turns into a grey SUBSCRIBED) and a bell
     that swings.
   - End: a comment bubble and "Tell us in the comments" (or `end.label`) over the same button.
   - German: ABONNIEREN / ABONNIERT and "Schreib's in die Kommentare".
   - With `sfx`, a soft click (`cta_click`, a sample peak of about −27 dBFS, 6 dB under the film's other UI sounds)
     plays at the press, under the voice.
   - Nothing flashes. `graphics: false` keeps the insert, its picture and its voice, with no card and no click.
7. **Everything timed against the film follows the inserts**, through `cta.film_timeline`, `film_plan`, `film_events`
   and `film_captions`:
   - Captions (`captions_en/de.srt` as the film plays, each CTA line captioned) are written into the upload package,
     the edit draft and the CapCut export. The project's own captions files stay those of the narration.
   - Music and the auto mix see the CTA line as a narrated scene, so the bed plays on under it, ducked for the voice.
     A CTA between two chapters is the earlier chapter's last beat, so the act hit comes after it.
   - `description.txt` and `export_upload_package` chapters are at film times.
   - `make_edit_draft`:
     - the film's segment is split at each insert, so the CTA is a segment of its own;
     - its card is a still over it (`overlays`), the card as it looks after the press;
     - an act marker sits at its start;
     - the full and the clean render must have the same inserts.
   - `check_film`:
     - reads the render's plan with the inserts as slices of kind `cta`;
     - takes the card's words as the film's own text;
     - its continuity checks judge the footage either side as if the insert were not there.
8. **Records.**
   - Every render writes `.dubflow-work/render/cta.json`: the inserts, their picture, the film spans, `graphics` and
     the language.
   - `save_render` keeps it as `renders/<name>.json` key `cta`.
   - The render status carries a `cta` summary.

## Consequences

- A checked film gets its CTAs without a new picture: only the inserts are new frames.
- `check_film {only_changed: true}` falls back to a full check after CTAs are added, because the film's length and
  its own words changed (`full_because` says so). When the rest was checked already, check the two inserts by eye
  (`get_frame` or a contact sheet) instead.
- The film is longer by the inserts (about 8.4 s for both). Chapter times and captions in the upload package change
  with it, so a package made before the CTAs must be made again.
- A clean (`graphics: false`) render and a full render keep the same timing, so `make_edit_draft` still lines up.
- Reading a cloud line costs about one credit a character of the line, once (cached).
- The German films (made by re-fitting the English picture through `roughcut.run`) get the same inserts at the same
  boundaries; their lines and cards are German.
- No change to the plan's, the timeline's or the narration's own files. New files only:
  - `cta.json`, `cta/voice/*`, `cta/status.json`;
  - in the render folder: `render/cta.json`, `cta-<kind>.{mp4,json,ass}`, `narration-cta.{wav,json}`.
- A render with CTAs enabled whose lines have no voice yet fails with a message that points to `set_cta`.
