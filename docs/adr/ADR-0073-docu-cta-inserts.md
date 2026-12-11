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
   - The mid CTA is a short insert at a scene boundary that is also a slice boundary.
   - The end CTA is an insert after the last scene, before the end card.
   - It lasts as long as its line (#1227): `max(2.8 s mid / 3.4 s end, 0.20 s lead + the line + 0.35 s / 0.60 s tail)`.
     The 2.8 s / 3.4 s minimum leaves the button time to be pressed.
   - Every slice keeps its encode and its receipt. The insert is a part of its own (`cta-<kind>.mp4`), put in
     `concat.txt` after the slice it follows. Everything after it plays that much later.
2. **Options are per project** (`.dubflow-work/cta.json`, MCP `set_cta`):
   `{enabled, mid: {after_scene: "auto" | "sc_NNN", text}, end: {text, label?}}`.
   - `after_scene` takes any scene. The owner places a CTA right after a scene that has just explained an
     interesting technical detail, so the editor picks that scene per film (#1227).
   - `auto` is the fallback. It looks within 40–60 % of the runtime, nearest the middle, in this order:
     1. a chapter boundary (#1258: film 06's mid CTA at 07:17.7 broke into the middle of its ENGINEERING chapter);
     2. right after a scene with a number card or a data slide (`technical_scenes`: a callout with a value or a title,
        not a lower third or a step banner; a chart or figure a slice draws, not a map);
     3. any scene boundary.
     Outside the window, the same order applies anywhere after the hook.
   - At each step, a cut between two camera shots comes first: an insert where one shot goes on across the scene
     boundary would cut away from it and come back (`splits_shot`). A named `after_scene` there gets a warning.
     A boundary whose cut falls inside a spoken line is never taken.
   - A boundary is never inside the hook (the first 60 s, or the hook chapter if it is longer; 0.5 s slack, because
     a chapter ends at its pause, a few ms after the cut).
   - `after_scene` must be a narrated scene and not the last one.
   - The text is written per film, in the film's language: objective, tied to the engineering, one sentence of about
     3–7 s (up to about 130 characters).
   - A line over 10 s is refused. A mid line over 7.5 s gets a warning, and so does an end insert over 8 s.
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
   - **Amended by #1243: every tier keeps the clean film's rules (ADR-0076) like any slice**, judged as a scene that
     asks for neither people nor an interview. The 1.2.32 ITER film showed a seated interview under its end CTA: the
     clean windows tiers 3 and 4 search are only clean of text, and they also cover interviews.
     - `cta.picture_rules` gives the reasons a picture breaks a rule: `risks.slice_reasons` (face, presenter, banned,
       mark, nc, no_crop, crossed) plus `blocked` (text `verify_clean_plan` read there).
     - Faces are judged through the picture's own crop from the source's face scan, one sample a second across the
       span (`ingest.faces_in_view`). Presenters and interviewees are the hand marks, else the plan's and the face
       scan's. Banned stretches, marks and the licence come from the plan's ingest entry.
     - `chapter`, `film` and `repeat` search past every stretch a rule forbids to the first span that keeps them
       all, then check it again. The forbidden stretches are faces in view, presenters, banned stretches, blocks,
       0.12 s around each shot cut, and the shot of the slice either side (cutting back into it is a jump cut).
       Sources whose faces were scanned or marked come first. A `repeat` starts within its slice, at the latest at
       its end: that footage was checked.
     - After those comes a plain `repeat` from a slice's start, where the shot either side is allowed again.
     - `continue` and `lead_in` are checked the same way and fall through when they fail.
     - `continue` (and `lead_in`) now also go on from a repeat (`reused`) when it is drawn through a crop: every
       slice of the clean framing is, and then a repeat looks like any slice. The continued footage only has to lie
       in a clean window whose crop holds the slice's crop, not the window the slice was cut from.
     - `rescue` (only when nothing else keeps every rule): the farthest footage that shows no face or presenter and
       is not NonCommercial. The picture carries `risks` and the insert a warning. When even that fails, the render
       stops with a message to add sources or drop that CTA.
6. **The button is ASS, drawn on the insert only, minimal and only while the line plays** (#1227).
   - 1920×1080, lower left: x ≥ 96, never past the centre, bottom 78 px above the frame or any letterbox bar, higher
     above burned captions. It fades and rises 18 px into place, 0.1 s into the insert, and fades out 0.1 s before
     the insert ends.
   - Mid: a small red SUBSCRIBE pill (260×56, soft shadow). A cursor presses it and the pill turns into a grey
     SUBSCRIBED. There is no panel, thumbs-up or bell.
   - End: the same pill, under a small slate chip with a cyan comment bubble and "Tell us in the comments" (or
     `end.label`).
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
     - its continuity checks judge the footage either side as if the insert were not there;
     - (#1243) `cta_pictures` judges each insert's picture by the same rules (`cta.picture_checks`). A picture with
       reasons is counted in `summary.cta_pictures`, and the film is not clean.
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
- The film is longer by the inserts: their lines plus about 0.55 s (mid) and 0.8 s (end). Chapter times and captions
  in the upload package change with it, so a package made before the CTAs must be made again.
- A clean (`graphics: false`) render and a full render keep the same timing, so `make_edit_draft` still lines up.
- Reading a cloud line costs about one credit a character of the line, once (cached).
- The German films (made by re-fitting the English picture through `roughcut.run`) get the same inserts at the same
  boundaries; their lines and cards are German.
- No change to the plan's, the timeline's or the narration's own files. New files only:
  - `cta.json`, `cta/voice/*`, `cta/status.json`;
  - in the render folder: `render/cta.json`, `cta-<kind>.{mp4,json,ass}`, `narration-cta.{wav,json}`.
- A render with CTAs enabled whose lines have no voice yet fails with a message that points to `set_cta`.
