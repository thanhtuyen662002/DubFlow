# ADR-0070: Route maps and charts from data in documentaries

Status: Accepted. Issue #1192 (epic #1191). Extends ADR-0049 (documentary projects, the script format and the Tier-3
generated pictures) and ADR-0069 (a German film's words on the picture).

## Context

DubFlow documentaries show two kinds of generated pictures besides footage: the satellite fly-in at the script's
coordinates and up to 4 data slides, each drawn from a single number card (compare, share, scale, figure). Films on
transport, infrastructure and economics need more:

- a series of figures from the sources, such as passengers over the years, costs of several projects or the specs of
  three bridges, drawn as a chart;
- a journey through named places, such as a rail line, a pipeline or a shipping route, drawn as a map;
- in a 10-minute film with many figures, more than 4 slides.

A scene's `on_screen_graphic` only held a type, a title, a value and a subtext, so a series of values or a list of
stops had nowhere to go. The desktop page and the editor dropped anything else.

## Decision

1. **Two graphic types that carry data** (`script.GRAPHIC_TYPES`, `charts.py`). Both keep `title`, `value` and
   `subtext`.
   - `CHART` adds `chart`:
     - `style` is `line`, `bar` or `table`.
     - `unit` is optional, up to 24 characters. A unit starting with `$` goes before the number (`$2.8 billion`); `%` follows it
       (`58%`, German `58 %`); any other unit follows after a space (`12.5 million passengers`, `12,5 Mio. Fahrgäste`).
     - `line` and `bar` take `points: [{label, value}]`. Each label is text of up to 24 characters; each value is a
       number. A line has 2–12 points, bars 2–8; bars take values of 0 or more.
     - `table` takes `columns` (2–4 names of up to 24 characters) and `rows` (2–6, one cell of up to 32 characters per
       column; a number is kept as written).
   - `ROUTE` adds `route`:
     - `mode` is `road`, `rail`, `ship`, `flight` or `walk`; anything else reads as `road`.
     - `stops` are 2–8 `{name, lat, lng}` in travel order (`lon` is read too). A name has up to 40 characters,
       latitudes run ±85 and longitudes ±180, and coordinates keep 5 decimals.
     - A stop repeating the one before it is dropped.
     - The route must fit one Web Mercator view: no leg longer than 180° of longitude, which would cross the 180°
       meridian. Every stop must fit within 1180 × 520 pixels at some zoom from 2 to 15 (`charts.route_zoom`).
2. **Repaired, not refused.** As ADR-0049 says, only an unusable draft is an error.
   - Points, rows or stops that cannot be used are dropped, and the extra ones are cut. The scene gets a review note
     for each.
   - A chart or route with too little left loses its data. Its title and value stay as a number card
     ("đã chuyển thành thẻ số liệu"); without them the graphic is dropped ("đã bỏ đồ họa này").
   - A `CHART` or `ROUTE` with data and no title is kept.
3. **Numbers.**
   - Each chart value is checked by `units.unverified` like the narration, with its unit in the film's number format
     (`charts.figures`: `289 meters`, `12,5 Mio. Fahrgäste`). So is each table cell.
   - A flagged value marks the scene `needs_review` and can be acknowledged.
   - Point labels (years, names) and a route's coordinates are not figures. The brief asks for real coordinates; no
     geocoding service is called.
4. **Chart slides** (`chartslides.py`, drawn in the data slides' blueprint look by libass).
   - **Header:** `DATA // TREND`, `OVERVIEW` or `SPECS`; in German `DATEN // VERLAUF`, `ÜBERSICHT`, `ECKDATEN`.
   - **Value and subtext:** the chart's value in amber at the top right when there is also a title. A title longer
     than 30 characters beside a value is set at 44 instead of 56. The subtext is at the bottom left.
   - **Unit:** the unit's words over the axis; only `$` and `%` stay beside the numbers.
   - **Line:**
     - Round ticks (at most 7), from zero when the values are of one sign and the nearest is within half of the
       farthest, else around the values with 8 % room.
     - The line draws itself at an even speed (`graphics.pen`), and each point pops in as it is reached. The last
       point is amber, with a pulse.
     - Every value is labelled up to 6 points; past that the first, the highest and the last. With more than 8
       points every other x label is shown.
     - The area under the line fades in at the end.
   - **Bar:** bars grow one after the other with their values counting up; the largest is amber. Bars stand when
     every label has at most 8 characters, and lie with the labels at the left otherwise.
   - **Table:** the header row, then the rows sliding in one after the other. A column whose cells all start with a
     figure is aligned right.
5. **More slides, the script's charts first** (`infographic.select`, `placement`).
   - A film shows 4 slides up to 5 minutes of narration (its scenes' slots added up), then one more for every full
     75 s, at most 10. At most half of them, and at least 2, are in one act.
   - The script's charts come first, in narration order. One is drawn in any scene with a slot of at least 5 s except
     the fly-in's, side by side with another chart if the script puts them there. It lasts 5–7.5 s (6.5 s when the
     slot allows).
   - Slides from number cards fill the rest as before: 3.5–4.5 s, best first, never next to another slide or the map.
   - A film of 5 minutes or less gets exactly the slides it got before.
6. **Fallback.** A `CHART` that no slide draws (a short slot, the cap reached, a cut edit) shows its number card, as a
   card whose slide was cut does since #1173. So does a `ROUTE` until route maps are drawn (#1193).
7. **Writers.**
   - `get_script_brief` lists `CHART` and `ROUTE` in `graphic_types` and describes them in `format.on_screen_graphic`.
     Its rules (`intake.CHART_RULES`, in the English and German rules) say when to use them and with which limits.
   - The MCP descriptions of `get_script_brief`, `save_script` and `plan_visuals` say the same.

## Compatibility

- No durable schema version changes. `chart` and `route` are optional keys of a graphic of the two new types; every
  earlier script has neither type (an unknown type was saved as `METRIC_CALLOUT`), so it reads, checks and hashes as
  before.
- A plan's slide graphics keep the `infographic` slice kind and `info_NN` refs; a chart slide's graphic has `kind`
  `line`, `bar` or `table` and the chart's data. Plans and render receipts of earlier films are unchanged.
- The desktop page drops a graphic type it does not know when it saves a script. #1194 teaches it `CHART` and `ROUTE`
  in the same release.

## Consequences

- A film can show figures from the sources as a line, bars or a table, and gets more data slides as it gets longer.
- Charts are only as good as the figures the writer copies from the sources; the number check flags the rest, as it
  does for narration.
