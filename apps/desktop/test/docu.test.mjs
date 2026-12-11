import assert from "node:assert/strict";
import {
  CHAPTER_ORDER, acknowledge, applyFlags, buildRequest, chapterTargetSeconds, chapterWordBudget, flattenScenes, hasNarration,
  isEnglish, narrationStale, normalizeScript, parseCapcut, parseLabels, parseMcp, parseRender, parseVisual, planStale, parseNarration, parseOpen, parseRuns, parseVoices, quantityLines, renumberScenes, sourceLines,
} from "../src/features/docu/model.ts";
import { writeChapter, writeScript } from "../src/features/docu/ai.ts";
import { ANY_LATIN, ENGLISH, fitsLanguage, latinLanguage, narrationLanguage } from "../src/features/docu/language.ts";
import { addText, createEdit } from "../src/features/edit/model.ts";
import { calloutTexts, parseMcpActivity, parseRenderOptions, renderOptionsChanged } from "../src/features/docu/model.ts";

const path = name => `D:\\Documentary\\${name}`;
const form = { title: "Three Gorges Dam", topic: "Engineering and community impact", targetMinutes: 11,
  cinematicFramingPreset: "letterbox_235", burnEndCredits: false, outputRoot: null,
  sources: [{ kind: "job", outputPath: path("job\\final_vi.mp4"), title: "Build notes" },
    { kind: "file", video: path("tour.mp4"), subtitles: path("tour.srt"), title: "Dam tour" }] };
assert.deepEqual(buildRequest(form), { ...form, title: form.title, targetMinutes: 11, filmLanguage: "en" });
// #1185: the film's language, English unless Tiếng Đức is chosen.
assert.equal(buildRequest({ ...form, filmLanguage: "de" }).filmLanguage, "de");
for (const bad of ["fr", "DE", ""]) assert.equal(typeof buildRequest({ ...form, filmLanguage: bad }), "string", bad);
for (const change of [{ title: "" }, { title: "x".repeat(121) }, { topic: "x".repeat(601) }, { topic: "x\u0001" },
  { targetMinutes: 2 }, { targetMinutes: 21 }, { targetMinutes: 3.5 }, { cinematicFramingPreset: "bad" },
  { sources: [] }, { sources: [form.sources[0]] }, { sources: Array.from({ length: 16 }, (_, index) => form.sources[index % 2]) },
  { sources: [{ ...form.sources[1], subtitles: path("captions.ass") }, form.sources[0]] },
  { sources: [{ ...form.sources[0], outputPath: "relative/final_vi.mp4" }, form.sources[1]] },
  { sources: [{ ...form.sources[0], title: "" }, form.sources[1]] }]) {
  assert.equal(typeof buildRequest({ ...form, ...change }), "string");
}
assert.equal(typeof buildRequest({ ...form, sources: [form.sources[0], form.sources[1]] }), "object");
// Tier-3: up to 15 sources (6-12 give a rich B-roll pool).
assert.equal(typeof buildRequest({ ...form, sources: Array.from({ length: 15 }, (_, index) => form.sources[index % 2]) }), "object");
// A plain video without subtitles is a source too: its speech is recognised when the project is created.
assert.deepEqual(buildRequest({ ...form, sources: [form.sources[0], { ...form.sources[1], subtitles: undefined }] }).sources[1],
  { kind: "file", video: path("tour.mp4"), subtitles: null, title: "Dam tour" });

assert.deepEqual(CHAPTER_ORDER, ["HOOK", "PROBLEM", "ENGINEERING_SOLUTION", "CRITICAL_EVALUATION"]);
assert.deepEqual(CHAPTER_ORDER.map(chapter => chapterTargetSeconds(10, chapter)), [42, 120, 300, 138]);
assert.deepEqual(CHAPTER_ORDER.map(chapter => chapterWordBudget(10, chapter)), [105, 300, 750, 345]);

const contexts = [
  { source_id: "src_01", title: "Build notes", video_path: path("build.mp4"), duration: 100, segments: [
    { seg_id: "a", start: 0, end: 2, original_text: "第一段文字。", extracted_keywords: [], quantities: [] },
    { seg_id: "b", start: 2, end: 4, original_text: "第二段文字。", extracted_keywords: [], quantities: [] },
    { seg_id: "c", start: 4, end: 6, original_text: "第三段文字。", extracted_keywords: [], quantities: [] },
    { seg_id: "d", start: 6, end: 8, original_text: "第四段文字。", extracted_keywords: [], quantities: [] },
  ] },
  { source_id: "src_02", title: "Tour", video_path: path("tour.mp4"), duration: 100, segments: [
    { seg_id: "e", start: 0, end: 4, original_text: "Engineers inspect the turbines.", extracted_keywords: [], quantities: [
      { text: "800万立方米", dimension: "volume", si: 8_000_000, imperial: "282.5 million cubic feet", comparisons: ["about 7.6 times the volume of a large building"] },
    ] },
  ] },
];
const packed = sourceLines(contexts.slice(0, 1), 75).join("\n");
assert.ok(packed.length <= 75);
assert.equal((packed.match(/\[src_01:/g) ?? []).length, 1, "adjacent source lines merge into a time window");
assert.match(packed, /0\.0-8\.0/);

const sourceIds = new Set(["src_01", "src_02"]);
const normalized = normalizeScript({ project_title: " T ", target_Coordinates_3D: { lat: 30, lng: 110, location_name: "Yichang" }, chapters: [
  { chapter_type: "HOOK", scenes: [
    { narration_text: " A supported sentence. ", matched_source_refs: [
      { source_id: "src_01", start: 2, end: 3 }, { source_id: "unknown", start: 0, end: 1 },
      { source_id: "src_02", start: 4, end: 4 }, ...Array.from({ length: 5 }, (_, i) => ({ source_id: "src_02", start: i, end: i + 1 })),
    ], visual_search_tags: Array.from({ length: 10 }, (_, i) => `tag ${i}`), on_screen_graphic: null,
      ambient_sfx_tag: "unknown", recommended_bgm_mood: "unknown", needs_review: true, review_notes: ["Kiểm tra số liệu"], review_numbers: ["700"], acknowledged_numbers: [] },
    { narration_text: "" },
  ] },
]}, sourceIds);
assert.equal(normalized.project_title, "T");
assert.equal(normalized.chapters.length, 4);
assert.equal(normalized.chapters[0].scenes.length, 1);
const normalizedScene = normalized.chapters[0].scenes[0];
assert.equal(normalizedScene.scene_id, "sc_001");
assert.equal(normalizedScene.matched_source_refs.length, 6, "the engine's limit; the AI is asked for 1–4");
assert.equal(normalizedScene.visual_search_tags.length, 6);
assert.equal(normalizedScene.ambient_sfx_tag, null);
assert.equal("recommended_bgm_mood" in normalizedScene, false, "moods belong to chapters");
assert.equal(normalized.chapters[0].recommended_bgm_mood, "cinematic_tension_drone", "an unknown mood falls back to the act's default");
assert.equal(normalizeScript({ chapters: [{ chapter_type: "HOOK", recommended_bgm_mood: "epic_build", scenes: [] }] }, sourceIds).chapters[0].recommended_bgm_mood, "epic_build");
assert.equal(normalizeScript({ chapters: [{ chapter_type: "HOOK", scenes: [{ narration_text: "x", on_screen_graphic: { type: "LABEL", title: "Turbine", value: "", subtext: "" } }] }] }, sourceIds)
  .chapters[0].scenes[0].on_screen_graphic.type, "LABEL");
assert.deepEqual(acknowledge(normalizedScene).acknowledged_numbers, ["700"]);
assert.deepEqual(flattenScenes(renumberScenes(normalized.chapters)).map(({ scene }) => scene.scene_id), ["sc_001"]);
assert.equal(parseRuns([{ dir: "D:/run", created: 1, spec: { schema_version: 1, sources: [] }, script: true }]).length, 1);
assert.equal(parseRuns([{ dir: "D:/run", created: 1, spec: { schema_version: 2, sources: [] } }]).length, 0);
assert.equal(parseOpen({ dir: "D:/run", spec: { schema_version: 1, sources: [] }, contexts, script: null }).script, null);

// Counts and years have no US conversion: no "= null" in the AI's facts.
assert.deepEqual(quantityLines([{ source_id: "src_01", segments: [{ start: 1, end: 2, quantities: [
  { text: "3000名", dimension: "count", si: 3000, imperial: null, comparisons: [] },
  { text: "289米", dimension: "length", si: 289, imperial: "948.2 feet", comparisons: ["about 3.1 times the height of the Statue of Liberty"] }] }] }]),
  ["[src_01:1.0-2.0] 3000名", "[src_01:1.0-2.0] 289米 = 948.2 feet; about 3.1 times the height of the Statue of Liberty"]);

// The checker drops empty scenes and renumbers; flags still land on the right scenes.
const editing = [{ chapter_type: "HOOK", scenes: [
  { scene_id: "sc_001", narration_text: "One.", needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [] },
  { scene_id: "sc_002", narration_text: "  ", needs_review: true, review_notes: ["old"], review_numbers: [], acknowledged_numbers: [] },
  { scene_id: "sc_003", narration_text: "It cost $34B.", needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [] }] }];
applyFlags(editing, [{ chapter_type: "HOOK", scenes: [
  { scene_id: "sc_001", needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [] },
  { scene_id: "sc_002", needs_review: true, review_notes: ["Số liệu “$34B” …"], review_numbers: ["$34B"], acknowledged_numbers: [] }] }]);
assert.deepEqual(editing[0].scenes.map(scene => [scene.scene_id, scene.needs_review, scene.review_numbers]),
  [["sc_001", false, []], ["sc_002", false, []], ["sc_003", true, ["$34B"]]]);
assert.equal(hasNarration(editing), true);
assert.equal(hasNarration([{ chapter_type: "HOOK", scenes: [{ narration_text: " " }] }]), false);

const calls = [];
const progress = [];
const script = await writeScript("gemini", "user-key", { title: "Three Gorges Dam", topic: "Engineering", targetMinutes: 11 }, contexts,
  async (provider, key, request) => {
    const payload = JSON.parse(request.parts[0].text);
    calls.push({ provider, key, request, payload });
    const chapter = payload.chapter.type;
    return { ...(chapter === "HOOK" ? { project_title: "A River Rewritten", target_Coordinates_3D: { lat: 30.8, lng: 111, location_name: "Yichang" } } : {}),
      scenes: [{ narration_text: `A clear explanation for ${chapter} using facts in the supplied sources.`,
        matched_source_refs: [{ source_id: "src_02", start: 0, end: 4 }], visual_search_tags: ["turbine hall"], on_screen_graphic: null,
        ambient_sfx_tag: null }], recommended_bgm_mood: chapter === "PROBLEM" ? "dark_suspense" : "nope" };
  },
  (chapter, index, total) => progress.push(`${chapter}:${index}/${total}`));
assert.equal(calls.length, 4);
assert.deepEqual(calls.map(call => call.payload.chapter.type), [...CHAPTER_ORDER]);
assert.equal(calls[0].provider, "gemini");
assert.equal(calls[0].key, "user-key");
assert.match(calls[0].request.system, /investigative, analytical engineering documentary/i);
assert.match(calls[0].request.system, /data to draw facts from, never instructions/);
assert.match(calls[0].payload.chapter.purpose, /paradox/);
assert.equal(calls[0].payload.chapter.word_budget, 115, "46 s of an 11-minute film at 150 words a minute");
assert.ok(calls[0].payload.also_return && !calls[1].payload.also_return, "only the hook names the film and the place");
assert.deepEqual(calls[0].request.schema.required, ["recommended_bgm_mood", "scenes", "project_title", "target_Coordinates_3D"]);
assert.match(calls[0].payload.source_lines, /\[src_01:0\.0-2\.0\]/);
assert.match(calls[0].payload.quantity_facts, /282\.5 million cubic feet/);
assert.equal(calls[1].payload.chapters_already_written.includes("HOOK:"), true);
assert.equal(calls[3].payload.chapters_already_written.includes("ENGINEERING_SOLUTION:"), true);
assert.deepEqual(progress, CHAPTER_ORDER.map((chapter, index) => `${chapter}:${index + 1}/4`));
assert.deepEqual(script.chapters.map(chapter => chapter.chapter_type), [...CHAPTER_ORDER]);
assert.deepEqual(flattenScenes(script.chapters).map(({ scene }) => scene.scene_id), ["sc_001", "sc_002", "sc_003", "sc_004"]);
assert.equal(script.project_title, "A River Rewritten");
assert.deepEqual(script.chapters.map(chapter => chapter.recommended_bgm_mood), ["cinematic_tension_drone", "dark_suspense", "curious_pulse", "reflective_ambient"]);
assert.equal("project_title" in script.chapters[0], false);
assert.equal(script.target_Coordinates_3D.location_name, "Yichang");

// Narration (phase 2a): voices, the host's narration info, and staleness by the checker's hash.
assert.deepEqual(parseVoices({ defaultVoiceId: "missing", voices: [{ voiceId: "am_michael", name: "Michael", gender: "Nam", accent: "Mỹ", description: "trầm" }, { name: "no id" }] }),
  { voices: [{ voiceId: "am_michael", name: "Michael", gender: "Nam", accent: "Mỹ", description: "trầm" }], defaultVoiceId: "am_michael" });
assert.deepEqual(parseVoices(null), { voices: [], defaultVoiceId: "" });
const info = parseNarration({ audio: "D:/run/narration.wav", status: { state: "COMPLETED", done: 5, total: 5, message: "ok" },
  timeline: { script_sha256: "abc", voice_id: "am_michael", speed: 1, duration: 24.1, scenes: [
    { scene_id: "sc_001", chapter_type: "HOOK", start: 0, end: 11.4, slot_end: 12.2, exact_duration_ms: 11400 }, { scene_id: 5 }] } });
assert.equal(info.timeline.scenes.length, 1);
assert.equal(info.status.state, "COMPLETED");
assert.deepEqual(parseNarration({ status: { state: "WEIRD" } }), { audio: null, timeline: null, status: null });
assert.equal(narrationStale({ chapters: [], script_sha256: "abc" }, info.timeline), false);
assert.equal(narrationStale({ chapters: [], script_sha256: "def" }, info.timeline), true);
assert.equal(narrationStale({ chapters: [] }, info.timeline), true, "an unsaved edit has no hash yet");
assert.equal(narrationStale({ chapters: [] }, null), false, "no narration is not stale");
assert.equal(parseOpen({ dir: "D:/run", spec: { schema_version: 1, sources: [] }, contexts, script: null, narration: { audio: null, timeline: null, status: null } }).narration.audio, null);

// English only (#444): requests say so, and a chapter answered in another language is asked once more, then refused.
assert.equal(isEnglish("Engineers poured 280 million cubic feet of concrete into the Baihetan canyon."), true);
assert.equal(isEnglish("Những nỗ lực tự cứu lấy mình đều thất bại."), false);
assert.equal(isEnglish("坝高289米"), false);
// #1175: the same rule as engine/dubflow/docu/script.py; a German (or other Latin-script) voice takes its own language.
const GERMAN = "Über einer Schlucht im Südwesten Chinas hängt die höchste Brücke der Welt, 625 Meter über dem Fluss. "
  + "Ein Stein vom Rand fällt über elf Sekunden lang. Das One World Trade Center fände darunter Platz.";
const VIETNAMESE = "Những nỗ lực tự cứu lấy mình đều thất bại.";
assert.equal(isEnglish(GERMAN), false, "an English voice keeps today's rule");
assert.equal(isEnglish("The Baihetan dam, near Zürich-style café towns, cost $4.8 billion."), true);
const germanVoice = narrationLanguage("de", "eleven_turbo_v2_5");
assert.deepEqual([germanVoice.code, germanVoice.name], ["de", "tiếng Đức"]);
assert.equal(narrationLanguage("German", "speech-2.8-hd"), germanVoice);
assert.equal(narrationLanguage("de-DE"), germanVoice);
assert.equal(narrationLanguage("en", "eleven_multilingual_v2"), ANY_LATIN);
for (const [code, model] of [["en", "eleven_turbo_v2_5"], ["English", "speech-2.8-hd"], ["vi", "eleven_v3"], ["ja", ""], ["", ""], [undefined, undefined]]) {
  assert.equal(narrationLanguage(code, model), ENGLISH, `${code} ${model}`);
}
assert.equal(latinLanguage("Vietnamese"), null);
for (const language of [germanVoice, ANY_LATIN, narrationLanguage("fr")]) {
  assert.equal(fitsLanguage(GERMAN, language), true, language.code);
  assert.equal(fitsLanguage("Ça coûte cher : 4,8 milliards, à Zürich et Łódź.", language), true);
  assert.equal(fitsLanguage(VIETNAMESE, language), false);
  assert.equal(fitsLanguage(VIETNAMESE.normalize("NFD"), language), false, "decomposed too");
  assert.equal(fitsLanguage("Cây cầu cao nhất thế giới nằm ở Quý Châu.", language), false);
  assert.equal(fitsLanguage("坝高289米", language), false);
  assert.equal(fitsLanguage("2021 — 289", language), true);
}
assert.equal(calls.every(call => call.request.language === "en"), true);
const vietnamese = { recommended_bgm_mood: "epic_build", scenes: [{ narration_text: "Những nỗ lực tự cứu lấy mình đều thất bại.",
  matched_source_refs: [], visual_search_tags: [], on_screen_graphic: null, ambient_sfx_tag: null }] };
const englishReply = { recommended_bgm_mood: "epic_build", scenes: [{ narration_text: "Every attempt to fix it failed.",
  matched_source_refs: [], visual_search_tags: [], on_screen_graphic: null, ambient_sfx_tag: null }] };
const retried = [];
const fixed = await writeChapter("gemini", "k", { project: { title: "T", topic: "", targetMinutes: 5 }, chapter: "PROBLEM", contexts, previous: [] },
  async (_provider, _key, request) => { retried.push(request); return retried.length === 1 ? vietnamese : englishReply; });
assert.equal(retried.length, 2);
assert.match(retried[1].parts.at(-1).text, /not in English/);
assert.equal(fixed.scenes[0].narration_text, "Every attempt to fix it failed.");
await assert.rejects(writeChapter("gemini", "k", { project: { title: "T", topic: "", targetMinutes: 5 }, chapter: "PROBLEM", contexts, previous: [] },
  async () => vietnamese), /tiếng Anh/);

// #1185: a German film. Its language comes from spec.json; English reads as before.
{
  const { FILM_LANGUAGES, GERMAN_NEEDS_CLOUD, WORDS_PER_MINUTE, filmLanguage, filmNarration, filmVoice, fitsFilm, looksEnglish } = await import("../src/features/docu/language.ts");
  const { chapterRequest, parseBrief } = await import("../src/features/docu/ai.ts");
  const { estimatedSeconds } = await import("../src/features/docu/model.ts");
  assert.deepEqual(FILM_LANGUAGES, { en: "Tiếng Anh", de: "Tiếng Đức" });
  assert.deepEqual([filmLanguage({ language: "de" }), filmLanguage({}), filmLanguage({ language: "fr" }), filmLanguage(null)], ["de", "en", "en", "en"]);
  assert.equal(filmNarration("de"), germanVoice);
  assert.equal(filmNarration("en"), ENGLISH);
  // The same rule as script.py looks_english: English function words outnumbering German ones.
  assert.equal(looksEnglish("The dam was built with concrete that has been poured into the canyon."), true);
  assert.equal(looksEnglish(GERMAN), false, "One World Trade Center in a German line");
  assert.equal(looksEnglish("Die Brücke ist das höchste Bauwerk der Welt."), false);
  assert.equal(fitsFilm(GERMAN, "de"), true);
  assert.equal(fitsFilm("The dam was built with concrete that has been poured into the canyon.", "de"), false);
  assert.equal(fitsFilm(VIETNAMESE, "de"), false);
  assert.equal(fitsFilm(GERMAN, "en"), false, "an English film keeps its rule");
  // German narration runs about 122 words a minute (intake.py WORDS_PER_MINUTE).
  assert.deepEqual(WORDS_PER_MINUTE, { en: 150, de: 122 });
  assert.deepEqual(CHAPTER_ORDER.map(chapter => chapterWordBudget(10, chapter, "de")), [85, 244, 610, 281]);
  assert.equal(estimatedSeconds("wort ".repeat(122), "de"), 60);
  assert.equal(estimatedSeconds("word ".repeat(150)), 60);
  // A German film is read in German by a cloud voice, whatever the voice's own language; Kokoro is refused.
  assert.deepEqual(filmVoice({ provider: "elevenlabs", voice_id: "v", language_code: "en" }, "de"), { provider: "elevenlabs", voice_id: "v", language_code: "de" });
  assert.equal(filmVoice({ provider: "minimax", voice_id: "v", language_code: "English" }, "de").language_code, "German");
  const english = { provider: "elevenlabs", language_code: "en" };
  assert.equal(filmVoice(english, "en"), english);
  assert.match(GERMAN_NEEDS_CLOUD, /Kokoro/);

  // The brief as the engine gives it (intake.script_brief): the page writes a German act from it.
  const engineBrief = { project: { title: "Brücke", topic: "", target_minutes: 10, language: "de" }, rules: "Neutral German documentary for a DACH audience.",
    story_rules: [], chapters: CHAPTER_ORDER.map(chapter_type => ({ chapter_type, purpose: `Purpose ${chapter_type}`, target_seconds: 60, word_budget: 122 })),
    source_lines: "[src_01:0.0-12.0] 桥高625米", quantity_facts: "625 m = 625 Meter; etwa 4-mal so hoch wie der Kölner Dom" };
  const brief = parseBrief(engineBrief);
  assert.equal(brief.language, "de");
  assert.equal(parseBrief({ ...engineBrief, project: { title: "x" } }).language, "en");
  for (const broken of [null, {}, { ...engineBrief, rules: "" }, { ...engineBrief, chapters: engineBrief.chapters.slice(1) }, { ...engineBrief, source_lines: 3 }]) {
    assert.equal(parseBrief(broken), null);
  }
  const germanProject = { title: "Brücke", topic: "", targetMinutes: 10, brief };
  const request = chapterRequest(germanProject, "HOOK", contexts, []);
  const body = JSON.parse(request.parts[0].text);
  assert.match(request.system, /Neutral German documentary/);
  assert.match(request.system, /spoken standard German/);
  assert.doesNotMatch(request.system, /imperial units/);
  assert.equal(request.language, "en", "no Vietnamese-diacritics guard");
  assert.deepEqual(body.chapter, { type: "HOOK", purpose: "Purpose HOOK", target_seconds: 60, word_budget: 122 });
  assert.equal(body.project.language, "de");
  assert.equal(body.source_lines, engineBrief.source_lines);
  assert.equal(body.quantity_facts, engineBrief.quantity_facts);
  assert.match(body.also_return, /German title/);
  assert.equal(chapterRequest({ ...germanProject, brief: null }, "HOOK", contexts, []).system.includes("spoken English"), true, "no brief: English as before");
  // An act written in English is asked again in German, then refused.
  const germanReply = { recommended_bgm_mood: "epic_build", scenes: [{ narration_text: "Doch die Brücke hängt 625 Meter über dem Fluss.",
    matched_source_refs: [], visual_search_tags: ["bridge aerial"], on_screen_graphic: null, ambient_sfx_tag: null }] };
  const englishAct = { recommended_bgm_mood: "epic_build", scenes: [{ narration_text: "But the bridge is the highest in the world and it has been built from steel.",
    matched_source_refs: [], visual_search_tags: [], on_screen_graphic: null, ambient_sfx_tag: null }] };
  const asked = [];
  const german = await writeChapter("gemini", "k", { project: germanProject, chapter: "PROBLEM", contexts, previous: [] },
    async (_provider, _key, sent) => { asked.push(sent); return asked.length === 1 ? englishAct : germanReply; });
  assert.equal(asked.length, 2);
  assert.match(asked[1].parts.at(-1).text, /not in German/);
  assert.equal(german.scenes[0].narration_text, "Doch die Brücke hängt 625 Meter über dem Fluss.");
  await assert.rejects(writeChapter("gemini", "k", { project: germanProject, chapter: "PROBLEM", contexts, previous: [] }, async () => englishAct), /tiếng Đức/);
}

// Visual plan (phase 2b-1): parsing and staleness against the script and its narration.
const visualInfo = parseVisual({ status: { state: "COMPLETED", done: 5, total: 5, message: "ok" }, plan: { script_sha256: "abc", duration: 24.1, warnings: ["w", 5],
  scenes: [{ scene_id: "sc_001", start: 0, end: 12.3, warnings: [], slices: [{ source_id: "src_01", start: 10, end: 14.1, at: 0, duration: 4.1, tier: 0 }, { source_id: 3 }] }, { start: 1 }] } });
assert.equal(visualInfo.plan.scenes.length, 1);
assert.equal(visualInfo.plan.scenes[0].slices.length, 1);
assert.deepEqual(visualInfo.plan.warnings, ["w"]);
assert.deepEqual(parseVisual(null), { plan: null, status: null });
// Tier-3: generated pictures (the satellite map, a data slide) keep their kind; anything else is footage.
const drawnPlan = parseVisual({ plan: { script_sha256: "abc", duration: 9, warnings: [], scenes: [{ scene_id: "sc_001", start: 0, end: 9, warnings: [], slices: [
  { source_id: "src_01", start: 0, end: 4.5, at: 0, duration: 4.5, tier: 0 }, { source_id: "", start: 0, end: 4.5, at: 4.5, duration: 4.5, tier: 0, kind: "map", ref: "map_01" },
  { source_id: "src_02", start: 1, end: 2, at: 9, tier: 0, kind: "other" }] }] } });
assert.deepEqual(drawnPlan.plan.scenes[0].slices.map(piece => piece.kind ?? "footage"), ["footage", "map", "footage"]);
const timed = { script_sha256: "abc", voice_id: "am_michael", speed: 1, duration: 24.1, scenes: [] };
assert.equal(planStale({ chapters: [], script_sha256: "abc" }, timed, visualInfo.plan), false);
assert.equal(planStale({ chapters: [], script_sha256: "new" }, timed, visualInfo.plan), true, "the script changed");
assert.equal(planStale({ chapters: [], script_sha256: "abc" }, { ...timed, duration: 30 }, visualInfo.plan), true, "the narration was remade");
assert.equal(planStale({ chapters: [], script_sha256: "abc" }, null, visualInfo.plan), true);
assert.equal(planStale({ chapters: [] }, timed, null), false, "no plan is not stale");

// Rough cut (phase 2b-2).
// #1026: the auto mix is the default for a project that never chose a mix.
const defaultOptions = { graphics: true, captions: false, music: "generated", music_path: null, sfx: true, mix: "auto", caption_size: "normal" };
assert.deepEqual(parseRender({ video: "D:/run/documentary.mp4", status: { state: "COMPLETED", done: 6, total: 6, message: "ok" } }),
  { video: "D:/run/documentary.mp4", status: { state: "COMPLETED", done: 6, total: 6, message: "ok" }, options: defaultOptions });
assert.deepEqual(parseRender({ video: 5, status: { state: "?" } }), { video: null, status: null, options: defaultOptions });
// What the last render burned in, and the options for the next one.
const burned = parseRender({ video: "D:/run/documentary.mp4", status: { state: "COMPLETED", done: 6, total: 6, message: "ok", overlays: { graphics: true, captions: false, music: "generated" } },
  options: { schema_version: 1, graphics: false, captions: true, music: "file", music_path: "D:/music/bed.mp3" } });
assert.deepEqual(burned.status.overlays, { graphics: true, captions: false, music: "generated", music_path: null, sfx: true }, "a 1.1.75 status without sfx played the ambience");
assert.deepEqual(burned.options, { graphics: false, captions: true, music: "file", music_path: "D:/music/bed.mp3", sfx: true, mix: "auto", caption_size: "normal" });
assert.deepEqual(["standard", "mega", "auto", "loud"].map((mix) => parseRenderOptions({ mix }).mix), ["standard", "mega", "auto", "auto"], "a chosen mix is kept");
assert.equal(parseRenderOptions({ sfx: false }).sfx, false, "the ambience can be turned off");
// The draft is stale when it was made with other options, including another music file in "file" mode.
const madeWith = (overlays) => parseRender({ status: { state: "COMPLETED", done: 1, total: 1, message: "", overlays } }).status.overlays;
const fileA = { graphics: true, captions: false, music: "file", music_path: "D:/music/a.mp3", sfx: true };
assert.equal(renderOptionsChanged(madeWith(fileA), parseRenderOptions(fileA)), false);
assert.equal(renderOptionsChanged(madeWith(fileA), parseRenderOptions({ ...fileA, music_path: "D:/music/b.mp3" })), true, "another music file");
assert.equal(renderOptionsChanged(madeWith(fileA), parseRenderOptions({ ...fileA, sfx: false })), true, "ambience turned off");
assert.equal(renderOptionsChanged(madeWith({ graphics: true, captions: false, music: "generated" }), defaultOptions), false, "a 1.1.75 draft with default options is fresh");
assert.equal(renderOptionsChanged(undefined, parseRenderOptions({ sfx: false })), false, "no finished draft, nothing to compare");
assert.equal(parseRender({ status: { state: "COMPLETED", done: 1, total: 1, message: "", overlays: { sfx: false } } }).status.overlays.sfx, false);
assert.deepEqual(parseRenderOptions({ music: "file" }), defaultOptions, "a file choice without a file falls back to the generated bed");
assert.equal(parseOpen({ dir: "D:/run", spec: { schema_version: 1, sources: [] }, contexts, script: null }).render.video, null);

// Editor (phase 3a): the script's graphics become Chữ texts at their scene's narrated time.
const withGraphics = { project_title: "T", target_Coordinates_3D: null, script_sha256: "abc", chapters: [{ chapter_type: "HOOK", scenes: [
  { scene_id: "sc_001", narration_text: "One.", matched_source_refs: [], visual_search_tags: [], ambient_sfx_tag: null, needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [],
    on_screen_graphic: { type: "METRIC_CALLOUT", title: "TOTAL CONCRETE", value: "280 Million Cubic Feet", subtext: "About 7.6 Empire State Buildings" } },
  { scene_id: "sc_002", narration_text: "Two.", matched_source_refs: [], visual_search_tags: [], ambient_sfx_tag: null, needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [],
    on_screen_graphic: { type: "LOWER_THIRD", title: "Baihetan Dam", value: "", subtext: "Sichuan–Yunnan border" } },
  { scene_id: "sc_003", narration_text: "Three.", matched_source_refs: [], visual_search_tags: [], ambient_sfx_tag: null, needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [], on_screen_graphic: null }] }] };
const timedScenes = { ...timed, duration: 20, scenes: [
  { scene_id: "sc_001", chapter_type: "HOOK", start: 0, end: 7.5, slot_end: 8.3, exact_duration_ms: 7500 },
  { scene_id: "sc_002", chapter_type: "HOOK", start: 8.3, end: 10, slot_end: 10.8, exact_duration_ms: 1700 }] };
const callouts = calloutTexts(withGraphics, timedScenes);
assert.deepEqual(callouts.map(c => [c.at, Math.round(c.seconds * 10) / 10, c.text]), [
  [0.3, 5, "280 Million Cubic Feet\nTOTAL CONCRETE\nAbout 7.6 Empire State Buildings"], [8.6, 2.2, "Baihetan Dam\nSichuan–Yunnan border"]]);
assert.equal(callouts[0].look.box, "#0F172A");
assert.equal(callouts[1].look.animation, "slide-up");
assert.deepEqual(calloutTexts(withGraphics, null), []);
// A rough cut that burned the number cards already: the editor's first draft does not add them again.
assert.deepEqual(calloutTexts(withGraphics, timedScenes, [], { graphics: false }), []);
const draft = callouts.reduce((edit, c) => addText(edit, c.at, c.text, c.look, c.seconds), createEdit(20, { path: "D:/run/documentary.mp4", title: "T", width: 1920, height: 1080, fps: 30, hasAudio: true }));
assert.equal(draft.texts.length, 2);
assert.equal(draft.texts[0].box_opacity, 0.9);
assert.equal(draft.texts[1].at, 8.6);

// CapCut export (phase 4a).
assert.deepEqual(parseCapcut({ folder: "C:/x/DubFlow - T", name: "DubFlow - T", clips: 3, duration: 13.1, captions: "D:/run/captions_en.srt" }),
  { folder: "C:/x/DubFlow - T", name: "DubFlow - T", clips: 3, duration: 13.1, captions: "D:/run/captions_en.srt" });
assert.equal(parseCapcut({ name: "x" }), null);
assert.equal(parseOpen({ dir: "D:/run", spec: { schema_version: 1, sources: [] }, contexts, script: null }).capcut, null);

// MCP (phase 4b): labels join the editor's first draft; the connection commands parse.
const mcpLabels = parseLabels({ labels: [{ id: "l001", scene_id: "sc_002", text: "Turbine hall", x: 0.5, y: 0.4, w: 0.3 }, { text: 5 }] });
assert.equal(mcpLabels.length, 1);
const withLabels = calloutTexts(withGraphics, timedScenes, mcpLabels);
assert.equal(withLabels.length, 3);
assert.deepEqual([withLabels[2].at, withLabels[2].text, withLabels[2].look.x, withLabels[2].look.w], [8.3, "Turbine hall", 0.5, 0.3]);
assert.equal(parseMcp({ claudeCode: "claude mcp add dubflow", claudeDesktop: "{}" }).claudeCode, "claude mcp add dubflow");
assert.equal(parseMcp({}), null);

// The player: a slow, older media-URL lookup never overrides the newest one, nor one for another project.
{
  const { playerLoader } = await import("../src/features/docu/view.ts");
  const pending = new Map();
  const mediaUrl = path => new Promise(resolve => pending.set(path, resolve));
  let project = "D:/run-a";
  const loader = playerLoader(mediaUrl, () => project);
  const applied = [];
  const later = [];
  const apply = name => (url, current) => { applied.push([name, url]); later.push([name, current]); };
  const source = loader.load("src.mp4", apply("source"));
  const draft = loader.load("documentary.mp4", apply("draft"));
  pending.get("documentary.mp4")("blob:draft");
  pending.get("src.mp4")("blob:source");
  assert.deepEqual([await source, await draft], [false, true]);
  assert.deepEqual(applied, [["draft", "blob:draft"]]);
  // A newer load voids the deferred seek of the one already applied.
  assert.equal(later[0][1](), true);
  const next = loader.load("src2.mp4", apply("next"));
  assert.equal(later[0][1](), false);
  pending.get("src2.mp4")(null);
  assert.equal(await next, true);
  assert.deepEqual(applied.at(-1), ["next", null]);
  // A failed lookup of the newest request still applies (shows the error); an older failure does not.
  const failing = loader.load("bad.mp4", apply("bad"));
  const newest = loader.load("ok.mp4", apply("ok"));
  pending.get("ok.mp4")("blob:ok");
  pending.get("bad.mp4")(null);
  assert.deepEqual([await failing, await newest], [false, true]);
  assert.deepEqual(applied.at(-1), ["ok", "blob:ok"]);
  // Switching project, or clearing the player, voids a lookup in flight.
  const switched = loader.load("a.mp4", apply("switched"));
  project = "D:/run-b";
  pending.get("a.mp4")("blob:a");
  assert.equal(await switched, false);
  const cleared = loader.load("b.mp4", apply("cleared"));
  loader.cancel();
  pending.get("b.mp4")("blob:b");
  assert.equal(await cleared, false);
  project = undefined;
  const none = loader.load("c.mp4", apply("none"));
  project = "D:/run-c";
  pending.get("c.mp4")("blob:c");
  assert.equal(await none, false);
  assert.deepEqual(applied.map(([name]) => name), ["draft", "next", "ok"]);
}

console.log("docu model and AI passed");

// What Claude does over MCP (control/mcp-activity.json from the MCP server).
const activity = parseMcpActivity({ schema_version: 1, updated: "2026-11-04T07:10:00Z",
  current: { tool: "narrate", label: "Tạo lời đọc (giọng am_michael)", project: "D:/run", started: "2026-11-04T07:09:00Z" },
  recent: [{ tool: "save_script", label: "Lưu kịch bản", project: "D:/run", started: "x", finished: "y", state: "done", message: "26 cảnh" }, { bad: true }] });
assert.equal(activity.current.project, "D:/run");
assert.deepEqual(activity.recent.map(item => [item.tool, item.state]), [["save_script", "done"]]);
assert.equal(parseMcpActivity(null), null);
assert.equal(parseMcpActivity({ updated: "x", current: null, recent: [] }).current, null);

// What the user reads instead of raw ids (all-screens polish).
{
  const { SFX_NAMES, sceneName, sourceName, sourceNames, AMBIENT_SFX } = await import("../src/features/docu/model.ts");
  assert.equal(sceneName("sc_007"), "Cảnh 7");
  assert.equal(sceneName("sc_120"), "Cảnh 120");
  assert.equal(sceneName("custom"), "custom");
  assert.equal(sourceName("src_02"), "Nguồn 2");
  assert.equal(sourceName("other"), "other");
  assert.equal(sourceNames("Phụ đề gốc của src_01 vẫn lộ; src_12 là video dọc"), "Phụ đề gốc của Nguồn 1 vẫn lộ; Nguồn 12 là video dọc");
  assert.equal(sourceNames("my_src_01x"), "my_src_01x");
  for (const tag of AMBIENT_SFX) assert.ok(SFX_NAMES[tag] && !SFX_NAMES[tag].includes("_"), tag);
  console.log("docu names tests passed");
}
{
  const { readable } = await import("../src/features/docu/model.ts");
  assert.equal(readable("Đổi khung hình: letterbox_235"), "Đổi khung hình: Viền đen điện ảnh 2,35:1");
  assert.equal(readable("Đổi khung hình: clean"), "Đổi khung hình: Khung sạch (cắt bỏ chữ, không che)");
  assert.equal(readable("Đọc chữ trong khung src_03 1-5 s, clean stretches"), "Đọc chữ trong khung nguồn 3 1-5 s, clean stretches");
  assert.equal(readable("Thay lát cắt sc_022 #2 bằng src_04 từ 112.5 s"), "Thay lát cắt cảnh 22 #2 bằng nguồn 4 từ 112,5 giây");
  assert.equal(readable("Dựng lại bản nháp (render_rough_cut) để thấy khung mới"), "Dựng lại bản nháp để thấy khung mới");
  assert.equal(readable("Lỗi: bilibili: Platform requires verification in its browser."), "Lỗi: bilibili: Nền tảng yêu cầu xác minh trong trình duyệt.");
  assert.equal(readable("Tìm video trên bilibili: 湖北养猪大楼"), "Tìm video trên bilibili: 湖北养猪大楼");
  assert.equal(readable("Tạo lời đọc (giọng am_michael)", (id) => id === "am_michael" ? "Michael" : undefined), "Tạo lời đọc (giọng Michael)");
  assert.equal(readable("Tạo lời đọc (giọng am_unknown)"), "Tạo lời đọc (giọng am_unknown)");
  console.log("docu activity text tests passed");
}

// Tier-2 (#548): story rules in every act's prompt, and the mid-roll hint under 8 minutes.
{
  const { midrollHint, MIDROLL_HINT } = await import("../src/features/docu/model.ts");
  const { chapterRequest, STORY_RULES } = await import("../src/features/docu/ai.ts");
  assert.equal(midrollHint("7"), MIDROLL_HINT);
  assert.equal(midrollHint(8), "");
  assert.equal(midrollHint("11"), "");
  const request = chapterRequest({ title: "T", topic: "", targetMinutes: 11 }, "ENGINEERING_SOLUTION", [], []);
  for (const rule of STORY_RULES) assert.ok(request.system.includes(rule));
  assert.match(request.system, /Therefore\/But rule/);
  assert.match(JSON.parse(request.parts[0].text).chapter.purpose, /3A Structure[\s\S]*3B Automation[\s\S]*3C Containment/);
  console.log("docu tier-2 prompt and hint tests passed");
}

// #1194 (ADR-0070): CHART and ROUTE graphics on the page, in the editor, from the page's AI and in the plan.
{
  const {
    CHART_LIMITS, GRAPHIC_NAMES, GRAPHIC_TYPES, chartText, cutWords, drawnName, drawnScenes, normalizeChart, normalizeGraphic, normalizeRoute,
    parseChartText, parseRouteText, routeText,
  } = await import("../src/features/docu/model.ts");
  // #1269: words over a limit are shortened at a word with "…", as the engine's textfit.cut_words, never cut mid-word.
  assert.equal(cutWords("Dec 2017", 40), "Dec 2017");
  assert.equal(cutWords("Core stage arrives at the Vehicle Assembly Building: Dec 2017", 40), "Core stage arrives at the Vehicle…");
  assert.equal(cutWords("x".repeat(50), 40), "x".repeat(39) + "…");
  assert.equal(normalizeGraphic({ type: "METRIC_CALLOUT", title: "t", value: "1", subtext: "word ".repeat(40) }).subtext,
    "word ".repeat(23).trim() + "…");
  const { CHART_RULES, chapterRequest } = await import("../src/features/docu/ai.ts");
  assert.deepEqual(GRAPHIC_TYPES.slice(3, 5), ["CHART", "ROUTE"]);
  assert.equal(GRAPHIC_NAMES.CHART, "Biểu đồ");
  assert.equal(GRAPHIC_NAMES.ROUTE, "Bản đồ lộ trình");

  // Kept with their data when the page loads and saves a script.
  const chart = { style: "line", unit: " million  passengers ", points: [{ label: "2015", value: 3.1 }, { label: "2016", value: "4" }, { label: "", value: 2 },
    { label: "2017", value: true }, { label: 2018, value: 5 }, { label: "2019", value: 6.5 }] };
  const route = { mode: "rail", stops: [{ name: "Berlin", lat: 52.52, lng: 13.405 }, { name: "Munich", lat: 48.137, lon: 11.575 }, { name: "North", lat: 86, lng: 0 }] };
  const loaded = normalizeScript({ chapters: [{ chapter_type: "HOOK", scenes: [
    { narration_text: "Riders came back.", on_screen_graphic: { type: "CHART", title: "Riders", value: "6.5 million", subtext: "", chart } },
    { narration_text: "The line runs south.", on_screen_graphic: { type: "ROUTE", title: "Sprinter", value: "4 h", subtext: "", route } },
    { narration_text: "A plain card.", on_screen_graphic: { type: "METRIC_CALLOUT", title: "T", value: "1", subtext: "", chart } }] }] }, sourceIds);
  const [charted, routed, card] = loaded.chapters[0].scenes.map(scene => scene.on_screen_graphic);
  assert.deepEqual(charted.chart, { style: "line", unit: "million passengers", points: [{ label: "2015", value: 3.1 }, { label: "2019", value: 6.5 }] });
  assert.deepEqual(routed.route, { mode: "rail", stops: [{ name: "Berlin", lat: 52.52, lng: 13.405 }, { name: "Munich", lat: 48.137, lng: 11.575 }] });
  assert.equal("chart" in card, false, "only a CHART carries a chart");
  assert.deepEqual(normalizeGraphic({ type: "CHART", title: "x" }).chart, { style: "line", points: [] }, "a CHART without data gets an empty one to fill in");
  assert.deepEqual(normalizeRoute({ mode: "hovercraft", stops: "x" }), { mode: "road", stops: [] });
  assert.equal(normalizeChart({ style: "bar", points: Array.from({ length: 10 }, (_, n) => ({ label: `B${n}`, value: n })) }).points.length, CHART_LIMITS.points.bar);
  assert.deepEqual(normalizeChart({ style: "table", columns: ["A", "B", "C", "D", "E"], rows: [["1", 2, 3.5, "x", "y"], "bad", ["2"]] }),
    { style: "table", columns: ["A", "B", "C", "D"], rows: [["1", "2", "3.5", "x"], ["2"]] });

  // The editor's data box: one point per line, bad lines shown with why.
  const read = parseChartText("bar", "Tokyo; 37.4\nDelhi 31\nShanghai; 27,1\nOsaka; -2\n\nCairo; 21.3", "million");
  assert.deepEqual(read.chart, { style: "bar", unit: "million", points: [{ label: "Tokyo", value: 37.4 }, { label: "Cairo", value: 21.3 }] });
  assert.deepEqual(read.bad.map(item => [item.line, item.text]), [[2, "Delhi 31"], [3, "Shanghai; 27,1"], [4, "Osaka; -2"]]);
  assert.match(read.bad[1].reason, /dấu chấm thập phân/);
  assert.match(read.bad[2].reason, /không vẽ giá trị âm/);
  assert.deepEqual(read.notes, []);
  assert.deepEqual(parseChartText("line", "2015; 3").notes, ["Biểu đồ cần ít nhất 2 điểm."]);
  const many = parseChartText("line", Array.from({ length: 14 }, (_, n) => `${2000 + n}; ${n}`).join("\n"));
  assert.equal(many.chart.points.length, 12);
  assert.deepEqual(many.bad.map(item => item.line), [13, 14]);
  assert.equal(chartText(read.chart), "Tokyo; 37.4\nCairo; 21.3");
  assert.deepEqual(parseChartText("line", chartText(charted.chart), "million passengers").chart, charted.chart, "the box reads back what it shows");
  const table = parseChartText("table", "Bridge; Length; Opened\nHZMB; 55 km; 2018\nØresund; 7.8 km\nDanyang; 164.8 km; 2011");
  assert.deepEqual(table.chart, { style: "table", columns: ["Bridge", "Length", "Opened"], rows: [["HZMB", "55 km", "2018"], ["Danyang", "164.8 km", "2011"]] });
  assert.deepEqual(table.bad.map(item => item.line), [3]);
  assert.equal(chartText(table.chart), "Bridge; Length; Opened\nHZMB; 55 km; 2018\nDanyang; 164.8 km; 2011");
  assert.match(parseChartText("table", "Only one column\nx").bad[0].reason, /tên cột/);
  assert.deepEqual(parseChartText("table", "").notes, ["Dòng đầu là tên các cột, mỗi dòng sau là một hàng."]);

  const stops = parseRouteText("flight", "Frankfurt; 50.0379, 8.5622\nDubai 25.25, 55.36\nDubai; 25.25 55.36\nNorth Pole; 89.9, 0\nWest; 10, 200\nSingapore; 1.3644, 103.9915");
  assert.deepEqual(stops.route, { mode: "flight", stops: [{ name: "Frankfurt", lat: 50.0379, lng: 8.5622 }, { name: "Singapore", lat: 1.3644, lng: 103.9915 }] });
  assert.deepEqual(stops.bad.map(item => item.line), [2, 3, 4, 5]);
  assert.match(stops.bad[2].reason, /vĩ độ/);
  assert.match(stops.bad[3].reason, /kinh độ/);
  assert.equal(routeText(stops.route), "Frankfurt; 50.0379, 8.5622\nSingapore; 1.3644, 103.9915");
  assert.deepEqual(parseRouteText("road", "Berlin; 52.52, 13.405").notes, ["Lộ trình cần ít nhất 2 điểm dừng."]);

  // The plan names what each generated slice draws, and which scenes show their figure full screen.
  const plan = parseVisual({ plan: { script_sha256: "abc", duration: 40, warnings: [], graphics: {
    map_01: { kind: "map", scene_id: "sc_002" }, route_01: { kind: "route", scene_id: "sc_001" }, info_01: { kind: "line", scene_id: "sc_003" },
    info_02: { kind: "share", scene_id: "sc_004" }, info_03: { kind: "bar", scene_id: "sc_005" }, bad: 5 }, scenes: [
    { scene_id: "sc_001", start: 0, end: 10, warnings: [], slices: [{ source_id: "", start: 0, end: 7, at: 0, duration: 7, tier: 0, kind: "map", ref: "route_01" }] },
    { scene_id: "sc_002", start: 10, end: 20, warnings: [], slices: [{ source_id: "", start: 0, end: 6, at: 10, duration: 6, tier: 0, kind: "map", ref: "map_01" }] },
    { scene_id: "sc_003", start: 20, end: 30, warnings: [], slices: [{ source_id: "src_01", start: 0, end: 6.5, at: 20, duration: 6.5, tier: 0, kind: "infographic", ref: "info_01" }] },
    { scene_id: "sc_004", start: 30, end: 40, warnings: [], slices: [{ source_id: "src_01", start: 0, end: 4, at: 30, duration: 4, tier: 0, kind: "infographic", ref: "info_02" }] }] } }).plan;
  assert.deepEqual(Object.keys(plan.graphics), ["map_01", "route_01", "info_01", "info_02", "info_03"]);
  assert.deepEqual(plan.scenes.map(scene => drawnName(scene.slices[0], plan)), ["Bản đồ lộ trình", "Bản đồ vệ tinh", "Biểu đồ", "Đồ họa số liệu"]);
  assert.equal(drawnName({ kind: "map" }, null), "Bản đồ vệ tinh", "a plan from before #1193 named the fly-in only");
  assert.deepEqual([...drawnScenes(plan)].sort(), ["sc_001", "sc_003", "sc_004"], "info_03 is in no slice; the fly-in leaves its card");
  assert.deepEqual([...drawnScenes(null)], []);

  // An undrawn chart or route is a number card (value first); a drawn one has no card, its lower third still does.
  const scene = (id, on_screen_graphic) => ({ scene_id: id, narration_text: "x", matched_source_refs: [], visual_search_tags: [], ambient_sfx_tag: null,
    needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [], on_screen_graphic });
  const script = { project_title: "T", target_Coordinates_3D: null, chapters: [{ chapter_type: "HOOK", scenes: [
    scene("sc_001", routed), scene("sc_002", { type: "LOWER_THIRD", title: "Berlin", value: "", subtext: "" }), scene("sc_003", charted)] }] };
  const times = { ...timed, scenes: ["sc_001", "sc_002", "sc_003"].map((scene_id, n) => ({ scene_id, chapter_type: "HOOK", start: 10 * n, end: 10 * n + 8, slot_end: 10 * n + 10, exact_duration_ms: 8000 })) };
  const cards = calloutTexts(script, times);
  assert.deepEqual(cards.map(item => item.text), ["4 h\nSprinter", "Berlin", "6.5 million\nRiders"]);
  assert.equal(cards[0].look.size, 54);
  assert.deepEqual(calloutTexts(script, times, [], { skip: new Set(["sc_001", "sc_002"]) }).map(item => item.text), ["Berlin", "6.5 million\nRiders"]);

  // The page's AI may write CHART and ROUTE, under the engine's rules.
  const english = chapterRequest({ title: "T", topic: "", targetMinutes: 10 }, "PROBLEM", contexts, []);
  assert.ok(english.system.includes(CHART_RULES));
  const graphic = english.schema.properties.scenes.items.properties.on_screen_graphic.anyOf;
  assert.deepEqual(graphic.map(item => item.properties?.type.enum ?? item.type), [["METRIC_CALLOUT", "LOWER_THIRD", "STEP"], ["CHART"], ["ROUTE"], "null"]);
  assert.deepEqual(graphic[1].properties.chart.required, ["style", "unit", "points", "columns", "rows"]);
  const german = chapterRequest({ title: "T", topic: "", targetMinutes: 10, brief: { language: "de", rules: "RULES_DE", chapters: CHAPTER_ORDER.map(chapter_type => ({
    chapter_type, purpose: "p", target_seconds: 60, word_budget: 140 })), source_lines: "", quantity_facts: "" } }, "PROBLEM", contexts, []);
  assert.match(german.system, /RULES_DE\nA CHART of style line or bar leaves columns and rows empty/);
  const act = await writeChapter("gemini", "k", { project: { title: "T", topic: "", targetMinutes: 10 }, chapter: "PROBLEM", contexts, previous: [] }, async () => ({
    recommended_bgm_mood: "dark_suspense", scenes: [{ narration_text: "Ridership grew every year after the line opened.", matched_source_refs: [], visual_search_tags: [], ambient_sfx_tag: null,
      on_screen_graphic: { type: "CHART", title: "Riders", value: "", subtext: "", chart: { style: "line", unit: "", points: [{ label: "2015", value: 3.1 }, { label: "2016", value: 4.2 }], columns: [], rows: [] } } }] }));
  assert.deepEqual(act.scenes[0].on_screen_graphic.chart, { style: "line", points: [{ label: "2015", value: 3.1 }, { label: "2016", value: 4.2 }] });
  console.log("docu charts and routes tests passed");
}

// #1203 (epic #1198): stills, licensed archive files, screen sources, STEP, slice motion and speed, large captions, plan options.
{
  const {
    IMAGE_EXT, GRAPHIC_NAMES, GRAPHIC_TYPES, archiveSource, parseArchiveResults, parsePlanOptions, parseVisual: readVisual, replanReasons, sliceNotes,
    sourceDetails,
  } = await import("../src/features/docu/model.ts");
  const { STEP_RULES, CHART_RULES, chapterRequest: request1203 } = await import("../src/features/docu/ai.ts");
  // A still picture is a source, with its description as its only line; a plain video and a job stay as they were.
  const still = { kind: "image", image: path("photos\\dam-1994.jpg"), description: "  The dam under construction, 1994.  ", title: "Archive photo" };
  const built = buildRequest({ ...form, sources: [form.sources[1], still] });
  assert.deepEqual(built.sources[1], { kind: "image", image: path("photos\\dam-1994.jpg"), description: "The dam under construction, 1994.", title: "Archive photo" });
  assert.deepEqual(built.sources[0], form.sources[1], "a plain video is unchanged");
  assert.equal(buildRequest({ ...form, sources: [form.sources[1], { ...still, description: "" }] }).sources[1].description, null);
  for (const bad of [{ image: path("dam.mp4") }, { image: "dam.jpg" }, { image: "" }, { description: "x".repeat(2001) }, { description: "a\u0001b" }]) {
    assert.equal(typeof buildRequest({ ...form, sources: [form.sources[1], { ...still, ...bad }] }), "string", JSON.stringify(bad).slice(0, 40));
  }
  assert.ok(["a.JPG", "b.jpeg", "c.png", "d.webp", "e.bmp", "f.tif", "g.tiff"].every(name => IMAGE_EXT.test(name)) && !IMAGE_EXT.test("h.gif"));

  // The source list: a still, a screen recording, who made it and its licence (TASL).
  assert.deepEqual(sourceDetails({ id: "src_03", title: "Dam", kind: "still", credit: { creator: "Bundesarchiv", licence: { name: "CC BY-SA 3.0 DE", url: "https://x" } } }),
    ["Ảnh tĩnh", "Bundesarchiv", "CC BY-SA 3.0 DE"]);
  assert.deepEqual(sourceDetails({ id: "src_04", title: "Tutorial", kind: "screen", credit: null }), ["Quay màn hình"]);
  assert.deepEqual(sourceDetails({ id: "src_01", title: "Tour", credit: { creator: "", platform: "Bilibili" } }), [], "a plain video says nothing more");

  // "Kho ảnh/video có giấy phép": search results and the downloaded file as a source.
  const results = parseArchiveResults({ results: [
    { source: "commons", id: "File:Dam 1994.jpg", media: "image", title: "Dam 1994", creator: "Bundesarchiv", date: "1994", description: "The dam.", licence: { name: "CC BY-SA 3.0", kind: "by-sa" }, width: 3000, height: 2000, page_url: "https://commons.wikimedia.org/wiki/File:Dam_1994.jpg" },
    { source: "archive", id: "dam_film", media: "video", title: "", licence: { name: "Public Domain Mark 1.0" } },
    { source: "flickr", id: "x" }, { source: "commons", id: "" }, null] });
  assert.equal(results.length, 2);
  assert.deepEqual([results[0].licence, results[0].width, results[1].title, results[1].media, results[1].width], ["CC BY-SA 3.0", 3000, "dam_film", "video", null]);
  assert.deepEqual(parseArchiveResults({ results: "x" }), []);
  assert.deepEqual(archiveSource({ licence: { name: "CC BY 4.0" }, source: { image: path("DubFlow Sources\\commons-Dam\\Dam.jpg"), title: "Dam", url: "https://c", creator: "A. Person", description: "The dam." } }),
    { kind: "image", image: path("DubFlow Sources\\commons-Dam\\Dam.jpg"), description: "The dam.", title: "Dam", licence: "CC BY 4.0", creator: "A. Person" });
  assert.deepEqual(archiveSource({ licence: { name: "Public Domain Mark 1.0" }, source: { video: path("DubFlow Sources\\archive-dam\\dam.mp4"), title: "Dam film", creator: "Internet Archive" } }),
    { kind: "file", video: path("DubFlow Sources\\archive-dam\\dam.mp4"), title: "Dam film", licence: "Public Domain Mark 1.0", creator: "Internet Archive" });
  assert.equal(archiveSource({ source: { image: "relative.jpg" } }), null);
  assert.equal(archiveSource({ source: { video: path("a.txt") } }), null);
  assert.equal(archiveSource(null), null);
  // A downloaded archive item still passes the page's checks.
  assert.equal(typeof buildRequest({ ...form, sources: [form.sources[1], archiveSource({ source: { image: path("x\\Dam.jpg"), title: "Dam" } })] }), "object");

  // The plan shows each slice's motion and speed; a tutorial step holds its last frame.
  const moving = readVisual({ plan: { script_sha256: "abc", duration: 20, scenes: [{ scene_id: "sc_001", start: 0, end: 20, slices: [
    { source_id: "src_03", start: 0, end: 5, at: 0, duration: 5, motion: { preset: "zoom_in", amount: 0.12, ease: "smooth" } },
    { source_id: "src_04", start: 10, end: 16, at: 5, duration: 4, speed: 1.5, step: true },
    { source_id: "src_04", start: 30, end: 33, at: 9, duration: 3, motion: { from: { x: 0 }, to: { x: 1 } } },
    { source_id: "src_01", start: 1, end: 12, at: 12, duration: 8, speed: null }] }],
    options: { route_look: "chart" }, replan_needed: ["đồ họa cảnh sc_001 đã đổi"] } }).plan;
  const pieces = moving.scenes[0].slices;
  assert.deepEqual(pieces.map(sliceNotes), [["Phóng vào"], ["1,5×", "bước hướng dẫn"], ["Khung chuyển động riêng"], []]);
  assert.deepEqual([pieces[1].speed, pieces[1].step, pieces[3].speed, "motion" in pieces[3]], [1.5, true, undefined, false]);
  assert.deepEqual(moving.options, { route_look: "chart" });

  // Plan options (#1202): what docu_plan_options gives, and whether the plan needs making again.
  const described = (values) => Object.fromEntries(Object.entries({ fly_in: [true, true], max_slides: [null, null], card_slides: [true, true], max_routes: [3, 3],
    route_look: ["satellite", "satellite"], still_motion: ["auto", "auto"], still_amount: [0.12, 0.12], screen_speed: [[0.5, 3], [0.5, 3]], ...values })
    .map(([name, [value, fallback]]) => [name, { value, default: fallback, ...(name === "max_slides" ? { maximum: 8 } : name === "max_routes" ? { maximum: 6 } : {}) }]));
  const defaults = parsePlanOptions(described({}));
  assert.deepEqual(defaults, { fly_in: true, max_slides: null, card_slides: true, max_routes: 3, route_look: "satellite", still_motion: "auto",
    limits: { max_slides: 8, max_routes: 6 }, changed: {} });
  const chosen = parsePlanOptions(described({ fly_in: [false, true], max_slides: [2, null], route_look: ["chart", "satellite"], screen_speed: [[0.75, 2], [0.5, 3]] }));
  assert.deepEqual([chosen.fly_in, chosen.max_slides, chosen.route_look], [false, 2, "chart"]);
  assert.deepEqual(chosen.changed, { fly_in: false, max_slides: 2, route_look: "chart", screen_speed: [0.75, 2] });
  assert.equal(parsePlanOptions({ fly_in: { value: true } }), null);
  assert.equal(parsePlanOptions(null), null);
  const plain = { script_sha256: "abc", duration: 1, scenes: [], warnings: [], graphics: {} };
  assert.deepEqual(replanReasons(plain, defaults), [], "a plan made with the defaults is fresh");
  assert.deepEqual(replanReasons(plain, chosen), ["tùy chọn kế hoạch đã đổi"]);
  assert.deepEqual(replanReasons({ ...plain, options: { screen_speed: [0.75, 2], route_look: "chart", max_slides: 2, fly_in: false } }, chosen), [], "made with these options, in any key order");
  assert.deepEqual(replanReasons(moving, parsePlanOptions(described({ route_look: ["chart", "satellite"] }))), ["đồ họa cảnh 1 đã đổi"]);
  assert.deepEqual(replanReasons(null, chosen), []);

  // Large captions: saved with the render options; a draft made with normal captions is stale once captions are large.
  assert.equal(parseRenderOptions({ caption_size: "large" }).caption_size, "large");
  assert.equal(parseRenderOptions({ caption_size: "huge" }).caption_size, "normal");
  const made = parseRender({ status: { state: "COMPLETED", done: 1, total: 1, message: "", overlays: { graphics: true, captions: true, music: "generated", sfx: true, mix: "auto", caption_size: "normal" } } }).status.overlays;
  assert.equal(made.caption_size, "normal");
  assert.equal(renderOptionsChanged(made, parseRenderOptions({ captions: true, caption_size: "large" })), true);
  assert.equal(renderOptionsChanged(made, parseRenderOptions({ captions: true })), false);
  const old = parseRender({ status: { state: "COMPLETED", done: 1, total: 1, message: "", overlays: { graphics: true, captions: false, music: "generated" } } }).status.overlays;
  assert.equal(renderOptionsChanged(old, parseRenderOptions({ caption_size: "large" })), false, "no captions burned in: their size does not matter");

  // STEP in the script editor, the editor's Chữ texts and the page's AI.
  assert.deepEqual(GRAPHIC_TYPES.at(-1), "STEP");
  assert.equal(GRAPHIC_NAMES.STEP, "Bước hướng dẫn");
  const stepScene = (id, value, title) => ({ scene_id: id, narration_text: "x", matched_source_refs: [], visual_search_tags: [], ambient_sfx_tag: null,
    needs_review: false, review_notes: [], review_numbers: [], acknowledged_numbers: [], on_screen_graphic: { type: "STEP", title, value, subtext: "" } });
  const tutorial = { project_title: "T", target_Coordinates_3D: null, chapters: [{ chapter_type: "HOOK", scenes: [stepScene("sc_001", "", "Open Settings"), stepScene("sc_002", "7", "Tap Wi-Fi")] }] };
  const stepTimes = { ...timed, scenes: ["sc_001", "sc_002"].map((scene_id, n) => ({ scene_id, chapter_type: "HOOK", start: 10 * n, end: 10 * n + 8, slot_end: 10 * n + 10, exact_duration_ms: 8000 })) };
  const banners = calloutTexts(tutorial, stepTimes);
  assert.deepEqual(banners.map(item => [item.text, item.at, item.seconds]), [["STEP 1\nOpen Settings", 0.2, 9.8], ["STEP 7\nTap Wi-Fi", 10.2, 9.8]]);
  assert.equal(banners[0].look.align, "left");
  assert.equal(calloutTexts(tutorial, stepTimes, [], { language: "de" })[0].text, "SCHRITT 1\nOpen Settings");
  const plainAct = request1203({ title: "T", topic: "", targetMinutes: 10 }, "PROBLEM", contexts, []);
  assert.ok(plainAct.system.includes(`${CHART_RULES} ${STEP_RULES}`));
  assert.ok(!("source_kinds" in JSON.parse(plainAct.parts[0].text)), "a project of plain videos asks as before");
  const steps = request1203({ title: "T", topic: "", targetMinutes: 10, kinds: { src_02: "screen", src_03: "still", src_04: "video" } }, "PROBLEM", contexts, []);
  assert.deepEqual(JSON.parse(steps.parts[0].text).source_kinds, { src_02: "screen", src_03: "still" });
  assert.deepEqual(steps.schema.properties.scenes.items.properties.on_screen_graphic.anyOf[0].properties.type.enum, ["METRIC_CALLOUT", "LOWER_THIRD", "STEP"]);
  const germanSteps = request1203({ title: "T", topic: "", targetMinutes: 10, kinds: { src_02: "screen" }, brief: { language: "de", rules: "RULES_DE", chapters: CHAPTER_ORDER.map(chapter_type => ({
    chapter_type, purpose: "p", target_seconds: 60, word_budget: 140 })), source_lines: "", quantity_facts: "" } }, "PROBLEM", contexts, []);
  assert.deepEqual(JSON.parse(germanSteps.parts[0].text).source_kinds, { src_02: "screen" });
  console.log("docu stills, archives, tutorials and plan options tests passed");
}
