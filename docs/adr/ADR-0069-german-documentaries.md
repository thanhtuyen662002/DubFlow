# ADR-0069: German documentaries (a project's film language)

Status: Accepted. Issue #1183 (epic #1182). Extends ADR-0049 (documentary projects), #1175 (narration in the voice's
language) and ADR-0066 (cloud voice key plan).

## Context

The owner makes German versions of the Mega Project films for a DACH channel. Until now every documentary was written
for an American audience:

- `get_script_brief` asked for English at 150 words a minute and gave US conversions (feet, acres, dollars) and US
  landmarks (Empire State Building, Statue of Liberty).
- `save_script` read numbers in English format: "1.200 Arbeiter" and "2,8 Milliarden Euro" were misread or missed,
  and a German line was flagged as "not English".
- #1175 let a German cloud voice read a German script, but the voice read "289" and "2,8 Mrd. €" as it guessed, and
  the captions file was `captions_en.srt`, wrapped with English rules.

The German films were made with sandbox scripts beside DubFlow: numbers spelled out by hand, German captions rebuilt
from the timeline, a hand-kept euro rate and DACH landmarks in a profile note. Those workarounds are the scope here.

## Decision

1. **The film language is part of the project.**
   - `spec.json` takes an optional `"language"`: `"en"` or `"de"`. A spec without it is English, so every earlier
     project reads as before and an English spec never gets the key.
   - `create_project` (`film_language`, MCP `language`) sets it; `set_film_language` (`project.set_language`)
     switches an existing project. Switching keeps the script; the next `save_script` checks it in the new language.
   - `project.captions_name(language)` names the captions file: `captions_en.srt`, `captions_de.srt`.
2. **German brief** (`intake.script_brief` for `de`).
   - 122 words a minute (the measured pace of the German cloud voice), `PURPOSE_DE`, `RULES_DE`, `STORY_RULES_DE`:
     sachlich tone, metric units, °C, tonnes and euros, DACH comparisons, a neutral open question at the end.
   - `visual_search_tags` stay English: they are searched in the sources' metadata and the footage tools.
   - Each quantity fact is worded from the source line itself (`units.describe(q, "de")`): metric value, euros and
     up to two DACH comparisons, e.g. `289米 = 289 Meter; etwa 1,8-mal die Höhe des Kölner Doms`.
3. **Exchange rate.** `units.EUR_PER_CNY = 1 / 8.2`, dated `EUR_PER_CNY_DATE = "2026-12"`, written into each euro fact
   (`1 € ≈ 8,2 Yuan, Stand 2026-12`). Euros are compared with the sources in dollars (`EUR_PER_USD`), so the same
   tolerance applies as to a converted yuan figure. The rate is changed in code, with its date, never guessed.
4. **German number checks** (`units.unverified(..., language="de")`).
   - `units.extract_de` reads German format (1.200; 2,8; Mio./Mrd.), "-mal" ratios, minus signs, years and counts of
     a DACH landmark ("3.200 Fußballfelder"). Ordinals ("am 3. Oktober") and decades ("1990er-Jahre") are not
     quantities.
   - `BENCHMARKS_DE` (Kölner Dom, Berliner Fernsehturm, Zugspitze, Fußballfeld, Saarland, Bodensee, Gotthard-Basistunnel,
     Olympiabecken, Eiffelturm, Blauwal, Elefant) are the DACH landmarks; a comparison with one is checked against
     the source like an English benchmark.
   - `script.check` for `de`: German stock phrases (`_CLICHES_DE`), German ending labels ("Fazit:"), US units left in
     the text (`units.us_units`: Fuß, Kubikfuß, Meilen, Pfund, °F…), and a line that is not German. English and German
     are both plain Latin letters, so `script.looks_english` compares function words of each language.
5. **Spoken numbers** (`german.py`).
   - `german.spoken(text)` turns figures into German words for the voice only: cardinals and years
     ("zweitausendeinundzwanzig"), ordinals before months and nouns ("am dritten Oktober"), decimals
     ("zwei Komma acht"), scales and units ("Milliarden Kubikmeter", "Grad Celsius"), ranges ("drei bis fünf"),
     compounds ("vierundzwanzigstöckige"), %, € and $.
   - `narration.Piece.spoken` holds it; `Piece.said` is what is synthesised and cached. English pieces leave it empty,
     so English cache keys and audio are unchanged.
   - The captions show the figures as written ("289 Meter"), the voice says the words.
6. **German sentences and captions.** `narration.sentences(text, "de")` keeps German abbreviations (z. B., Dr., Mio.,
   Mrd.) and ordinals inside a sentence. `captions_de.srt` uses the same two 42-character lines, and neither a line
   nor a caption ends on an article, preposition, conjunction or auxiliary (`german.WEAK`).
7. **Voices.** Kokoro speaks English only, so a German film is refused on Kokoro (`intake.narrate`, the CLI) with a
   message to use a cloud voice (ElevenLabs or Vibi.pro, `language_code` de). With a cloud voice the script is checked
   against the film's language (German) instead of the voice's language code.

8. **Words on the picture and in the package** (#1184).
   - The plan marks a German film's map and data slides `"language": "de"`. English ones get no key, so their
     render receipts are unchanged, and a switched project draws them again.
   - **Map HUD:** SATELLITENBILD // ESRI WORLD IMAGERY, VEKTORKARTE // OFFLINE, ZIEL ERFASST, "Koordinaten laut
     Quellen" and HÖHE 12,3 KM. The readout uses a decimal comma and O for east (`30,3907° N, 114,8946° O`). The Esri
     credit stays as Esri asks for it. The map scene is also found from German words ("liegt", "Provinz", "Hektar").
   - **Data slides:**
     - `infographic.classify(..., "de")` reads German cards: "Kosten 238 €, Preis 168 €", "58 %", "etwa 112
       Fußballfelder", "2,8 Mrd. €".
     - The header reads DATEN // VERGLEICH, ANTEIL, GRÖSSENORDNUNG or KENNZAHL.
     - Numbers count up in German format (`graphics.count_up(german=True)`).
     - "etwa" and "rund" become "≈".
     - Titles keep their German capitals.
   - **Number cards:** a card naming a DACH landmark (Kölner Dom, Fußballfelder…) gets the hero callout, like a US
     landmark.
   - **Captions:** the burned captions, the edit draft's Phụ đề track (`t-de`, "Phụ đề tiếng Đức") and the CapCut
     record all use the film's captions file (`project.captions_name`).
   - **Upload package:**
     - `04_captions_de.srt`; a captions file of the other language left from an earlier package is removed, so the
       folder holds one track.
     - The description reads KAPITEL, DIE WICHTIGSTEN ZAHLEN and BILDMATERIAL, with German chapter names (Der
       Auftakt, Das Problem, Die Technik, Die Bilanz) and a German closing line.
     - `description.txt` and the end card say "Bildmaterial".

9. **The desktop page** (#1185).
   - **Tạo dự án** has a "Ngôn ngữ phim" select: Tiếng Anh (default) or Tiếng Đức. `docu_create` takes
     `filmLanguage` ("en" or "de", anything else is refused) and writes `"language": "de"` into spec.json only for
     German. The open project shows its language.
   - **Viết kịch bản bằng AI:** a German project is written from the engine's script brief: the new `brief` command
     of `python -m engine.dubflow.docu`, through `docu_brief`, is `intake.script_brief`, the brief MCP's
     `get_script_brief` gives Claude. Its rules, each act's purpose, target seconds and word budget, the source lines
     and the German quantity facts go into each act's request. An act is German when it fits German letters and does
     not look English (`looksEnglish`, the same rule as `script.looks_english`). Otherwise it is asked once more in
     German, then refused with "AI chưa viết lời đọc bằng tiếng Đức". English projects keep their prompt unchanged.
   - **Length estimates** use 122 words a minute for German and 150 for English (`WORDS_PER_MINUTE`).
   - **Narration:** a German project needs a cloud voice. With Kokoro the button is off and the note gives the
     engine's message (`GERMAN_NEEDS_CLOUD`). With a cloud voice, `language_code` is sent as de for ElevenLabs or
     German for MiniMax, whatever the voice's own language.
   - **Editor and CapCut:** the editor (`edit.rs`) opens the film's captions file (`docu::captions_file`, which reads
     spec.json). The CapCut note names `captions_de.srt` for a German film.

### Amendment (#1281): the project's own voice

An agent narrated the Mega Project's German films DE 06–10 with Warren, the English profile's voice (`language_code`
en). The app had that profile active, and `narrate` read whichever profile was active. Nothing refused it, because:
- a German film reads German whatever the voice says;
- German text passes the English letter check.

The CTA lines are read in the narration's own voice, so they followed it.

- **The project's profile.** A project keeps its own settings profile in `.dubflow-work/film_voice.json`: the profile
  id and name, its cloud voice as last seen, who bound it, and the voice narrate last handed on. It is set by:
  - `create_project`: `profile`, default the active profile;
  - `set_film_language`: `profile`. Without one it keeps the project's profile while that voice speaks the new language,
    else takes the active profile when its voice does, else keeps the profile and answers `voice_warning`;
  - `narrate`: `profile`.

  A project made before this has no profile file. Its first narrate binds the active profile.
- **Narrate reads that profile.**
  - `tool_voice` reads the project profile's cloud voice switch and settings.
  - The inbox request names the profile (`profile`, allowed for `docu_narrate` only).
  - The app reads that profile's stored settings (`profiles.settingsFor`), as it already did for a queued video of another
    profile, instead of the active one.
  - A deleted profile is refused until `profile` names another.
- **The voice must speak the film's language** (`filmvoice.problem`). Narrate refuses when:
  - a non-English film is given a voice whose own language is another one (an English voice on a German film; an
    ElevenLabs Multilingual voice reads the text's own language and passes);
  - the script is plainly in English or German (at least 12 short function words of one language, 4 times as many as
    of the other) and the voice reads the other one.

  The MCP server checks this before the request reaches the app, and the engine checks it again for a narration the
  app starts. A German voice on an English project with a German script (#1175) still passes. The page keeps its rule
  of sending `language_code` de for a German film; the person narrating there sees the voice they chose.
- **Reports.**
  - `inspect_timeline_state` and `check_film` give `narration_voice` and `project_voice`. `narration_voice` is the
    timeline's voice, with a cloud narration's `vibi_voice.json`: name, id, provider, model and language.
  - They give `voice_findings` when the narration is in English on a German film (or in German on an English one), or
    is not the project profile's voice.
  - A finding leaves check_film's summary unclean (`summary.voice`).

## Compatibility

- No durable schema version changes: `"language"` is an optional key that only a German project has. A German spec
  is refused by an earlier DubFlow (`load_spec` checks its fields exactly), which is right: an earlier version would
  check and narrate it as English.
- English projects, briefs, checks, narration cache keys and `captions_en.srt` are byte-for-byte as before.
- An earlier page sends no `filmLanguage`. `docu_create` reads a missing value as English.
- `film_voice.json` (#1281) is new and optional; an earlier DubFlow ignores it. An earlier app refuses a narration
  request that names `profile` (an unknown envelope field) with a reason, so it is never read in the wrong voice.

## Consequences

- A German film is made with DubFlow's own brief, checks, narration and captions, without the sandbox scripts.
- A new film language needs its own number reader, spoken-number rules, landmarks and caption rules; `LANGUAGES` is
  the list of what is supported.
