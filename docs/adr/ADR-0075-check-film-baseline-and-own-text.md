# ADR-0075: check_film against an already-checked baseline; the film's own text

Status: Accepted. Issue #1233. Builds on ADR-0062 (the film check), ADR-0072 decision 6 (partial checks) and ADR-0073
(CTA inserts).

## Context

The season-2 Mega Project films (2026-12-11) take about 11 h per film for both languages. 70–80 % of the English time
goes into QA rounds: render → `check_film` → fix → re-render → re-check. Two of those checks repeat work an earlier
check already did:

- **The German version.** The German project is a copy of the English one. It keeps the picture plan: the same
  slices, sources, in/out points, crops and framings. What differs:
  - the German narration;
  - the burned words: number cards, lower thirds, the map HUD, data-slide headers, the CTA card;
  - its CTA inserts, which shift every later frame.

  DE 09 still got a full check: 1 h 29 min, although every footage slice had been checked on the English film.
- **The final render.** It follows a checked `qa` render that has graphics off and the same footage. Its full check
  took 85 min alone, and 5–7 h with the CPU shared.

`only_changed` (ADR-0072) compares only with the same project's newest check, by plan entries. It has no idea of
another project, and nothing in it maps times across CTA inserts.

Two more faults cost time by hand on every film:

- **Our own words come back as suspects.** The number cards, lower thirds and the CTA button come back as `unsure`
  or `overlay` reads. `_intended` matches words only, and the OCR often misreads them ("0,05 mm", the lower third
  "Zheduo Mountain climb", the SUBSCRIBE button).
- **English words on German films.** The German films run with the engine language `en`, and a render script
  replaces the engine's fixed words. When that script missed one, nothing said so: DE 06–09 shipped
  "DATA  //  OVERVIEW" on their bar charts. The same films draw the CTA button in English (the receipt says
  `cta.language: "en"`).

## Decision

1. **`check_film {baseline: {project?, render?}}`** checks a render against another render that has already been
   checked:
   - another project: the English film of a German version;
   - another render of the same project: `qa` for the final render.

   `project` defaults to this project. A project from another DubFlow Output folder is checked like any project
   argument, against the folders the session chose (`list_projects {root}`). `render` defaults to documentary.mp4.
   The baseline's own video is never read. What is used:
   - its receipt: the plan, options and CTA record;
   - its `check.json`.
2. **Slices are paired in film order, and frames map exactly.**
   - `owntext.film_slices` gives each slice its narration frames, the way `roughcut.run` does: from the rounded slice
     starts (`frame_counts`).
   - It also gives each slice its film frames: the narration frames moved on by every CTA insert at or before its first
     frame (`frame` and `frames` of the receipt's `cta.inserts`).
   - A slice is unchanged when the two films match on what its picture is made from. That is:
     - the plan entry: kind, ref, source, in/out, narration time, crop, speed, motion, cover, reused;
     - its frame count;
     - its source's framing;
     - its video's file name and size.
   - An unchanged slice's stretch of the baseline film maps to this film by a whole number of frames. Neighbours with
     the same offset form one segment.
3. **What is read again.**
   - With every frame check:
     - slices whose picture differs;
     - every map and data slide;
     - every CTA insert of this film;
     - each joint between two unchanged slices whose offsets differ (a CTA insert between them in one of the films).
   - With the text checks only (`text`, `read`): every span where either film draws words over a picture that is the
     same. That means cards, hero cards, lower thirds, STEP banners, burned captions, labels and CTA cards. The
     baseline's spans are mapped into this film first.
   - The windows, edges and merging are those of ADR-0072. Blur is judged again only on the slices whose picture is
     read again.
   - `slices: [{scene_id, index}]` adds chosen slices. `only_changed` is ignored when a baseline is given.
4. **Carried findings.**
   - Findings outside the re-read spans are the baseline's, moved by their segment's offset (`filmqa.carried`):
     - a finding shorter than 0.5 s goes by its middle;
     - a longer one is cut at the segment edges;
     - findings outside every segment are dropped.
   - Dict findings (readings, bars, blur) say `inherited: true`. The result's `baseline.inherited` lists the spans whose
     findings all come from the baseline.
   - The baseline's film sharpness is the norm for blur.
   - The merged report is this film's `check.json`, with a `basis`, so a later `only_changed` compares with it.
     Continuity is read from this film's plan, as always.
5. **A full check runs instead, with `full_because`,** when the baseline cannot stand for this film:
   - no receipt or plan;
   - no `check.json`;
   - a chosen check is missing from it;
   - its render was saved again after its check;
   - its check's `basis` saw another plan than its receipt;
   - the slice count differs;
   - the framing preset, Ken Burns strength or letterbox differs;
   - the re-read spans would cover more than 60 % of the film.

   A malformed baseline is refused, and so is the film's own render. Use `only_changed` for that.
6. **The film's own text** (every check mode).
   - `owntext.items` lists where a render drew words, at film times:
     - the overlay events the render drew (`overlays.all_events` with the receipt's options, moved past the inserts);
     - label boxes over their slices;
     - the CTA button and comment chip (`cta._geometry`);
     - each map and data slide, as a whole frame.
   - A box is estimated from the style's font size and the text's length, with a 2 % margin.
   - A reading is classed `intended` with `own: <kind>` when at least half its box lies inside such a box while that
     text is on screen, however the OCR misread it.
   - When the narration timeline is no longer the one the plan was made from, the events' times are unknown. Each
     scene with a graphic is then re-read whole and gets no box.
7. **English words on a German film.**
   - A film is German when:
     - `language: "de"` is given;
     - or the project's language is `de`;
     - or the narration's commonest function words are German (at least 20, and twice the English ones).
   - On a German film:
     - each map and data slide is read once, 60 % of the way in (`slide_reads`);
     - `english_text` lists the engine's English words in the film's own text.
   - The vocabulary is built from the engine's own word pairs (map HUD, route legend, data-slide headers, CTA labels,
     STEP), as the English words of four letters or more that have no place in the German forms. Matching:
     - whole words, a word with one misread letter, or words run together;
     - "Trend", "Chart" and "Line" are German too, so they count only beside another word.
   - The receipt adds what it already tells: a CTA drawn in a language other than `de`, and the end card's "Footage".
   - Any finding makes the film not clean. `language` reports the film's language and where it came from.

## Consequences

- **A German version's check reads:**
  - its CTA inserts, maps and data slides;
  - the slices it changed;
  - the joints around inserts that moved;
  - with the text checks, its cards and lower thirds.

  On a 16-minute Mega Project film that is about 15–25 % of the film for the text checks and 5–10 % for the picture
  checks. Expect about 15–25 min instead of 89 min alone.
- **A final render against its `qa` render reads about the same:**
  - the CTA inserts (when `qa` had none or had them elsewhere);
  - maps and data slides;
  - joints;
  - the cards and lower thirds that `qa` did not draw.

  Expect about 15–20 min instead of 85 min.
- **What a carried check takes on trust.** It assumes that an unchanged slice renders to the same frames in both
  films. A different encoder, or a source file replaced with the same name and size, is not seen.
- **What a card hides.** Cards drawn over carried footage do not re-run bars and blur under them. A card can only hide
  such a fault, never add one.
- **Fewer suspects to look at.** Own-text readings no longer come back as `overlay` or `unsure`, so only real burned
  text remains.
- **Misplaced own text.** A box is an estimate. A source's own text inside a card box, while the card shows, is classed
  as the film's own. Cards are opaque slate boxes, so such text is hidden anyway.
- **German films can now fail the check.** Every German film made with the engine language `en` and a CTA reports its
  CTA button (SUBSCRIBE / SUBSCRIBED) until the CTA is drawn in German.
- **No durable schema changes.** `check.json` gains:
  - `language`;
  - `english_text`;
  - `slide_reads`;
  - `inherited` on carried findings;
  - after a baseline check, `partial.baseline`, `partial.inherited` and `partial.picture_spans`.
