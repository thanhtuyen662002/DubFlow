// Vibi.pro voices (#632): the chosen voice, its parameters and where it is used.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  MEGA_PROJECTS, MEGA_RANGES, SERVICE_SOURCES, defaultSettings, dubbingVoice, loadChoice, normalizeSettings, parseVoicePage, saveChoice,
  serviceOf, settingsAdvice, settingsFor, settingsSummary, sourceInfo, vietnameseAdvice, voiceTraits, withMegaProjects,
  keyState, keysTotal, parseKeyChecks, promoteCheck, keyPlan, KEY_CHOICES, toolVoice, useVoice, VIBI_USES,
} from "../src/features/vibi/model.ts";
import { creditsArgs, creditsReport, parseCreditsRequests } from "../src/features/vibi/credits.ts";
import { parseAgentRuns, RUN_KEYS, runCommand, startedReport, withSpeed } from "../src/features/vibi/agent_runs.ts";

// Oscar's Mega Projects recipe is the ElevenLabs default and sits inside its own ranges.
const fresh = defaultSettings("elevenlabs", { voice_id: "VR6AewLTigWG4xSOukaG", name: "Arnold", preview_url: "https://x/a.mp3" });
assert.equal(fresh.model_id, "eleven_turbo_v2_5");
for (const key of ["stability", "similarity_boost", "style"]) {
  assert.ok(MEGA_RANGES[key][0] <= MEGA_PROJECTS[key] && MEGA_PROJECTS[key] <= MEGA_RANGES[key][1], key);
  assert.equal(fresh[key], MEGA_PROJECTS[key]);
}
assert.equal(defaultSettings("minimax").model_id, "speech-2.8-hd");

// Every value is clamped into its provider's range; a bad voice id is refused.
const wild = normalizeSettings({ provider: "elevenlabs", voice_id: "abc", stability: 4, similarity_boost: -1, style: 0.155555, speed: 3, use_speaker_boost: false });
assert.deepEqual([wild.stability, wild.similarity_boost, wild.style, wild.speed, wild.use_speaker_boost], [1, 0, 0.156, 1.2, false]);
const minimax = normalizeSettings({ provider: "minimax", voice_id: "English_ManWithDeepVoice", speed: 3, pitch: -20.4, vol: 50 });
assert.deepEqual([minimax.speed, minimax.pitch, minimax.vol], [2, -12, 10]);
for (const bad of [null, {}, { provider: "openai", voice_id: "a" }, { provider: "elevenlabs", voice_id: "../x" }, { provider: "elevenlabs", voice_id: "" }]) {
  assert.equal(normalizeSettings(bad), null);
}

// The preset only touches ElevenLabs settings; the language follows where the voice speaks.
const tuned = withMegaProjects({ ...fresh, stability: 0.9, model_id: "eleven_multilingual_v2" });
assert.equal(tuned.stability, 0.45);
assert.equal(tuned.model_id, "eleven_turbo_v2_5");
assert.deepEqual(withMegaProjects(minimax), minimax);
assert.equal(settingsFor(fresh, "documentary").language_code, "en");
assert.equal(settingsFor(fresh, "dubbing").language_code, "vi");
assert.equal(settingsFor(minimax, "dubbing").language_code, "Vietnamese");
assert.equal("preview_url" in settingsFor(fresh, "dubbing"), false);
// #1175: documentary narration reads the voice's own Latin-script language_code (ISO code for ElevenLabs, English name for
// MiniMax), else English; every other use still reads Vietnamese.
const german = normalizeSettings({ ...fresh, language_code: "de" });
assert.equal(german.language_code, "de");
assert.equal(settingsFor(german, "documentary").language_code, "de");
assert.equal(settingsFor(german, "dubbing").language_code, "vi");
assert.equal(settingsFor({ ...german, language_code: "German" }, "documentary").language_code, "de");
assert.equal(settingsFor({ ...minimax, language_code: "de" }, "documentary").language_code, "German");
assert.equal(settingsFor({ ...minimax, language_code: "German" }, "product").language_code, "Vietnamese");
for (const code of ["vi", "Vietnamese", "zh", "ja", "en"]) {
  assert.equal(settingsFor({ ...fresh, language_code: code }, "documentary").language_code, "en", code);
  assert.equal(settingsFor({ ...minimax, language_code: code }, "documentary").language_code, "English", code);
}

assert.equal(settingsSummary(fresh), "Arnold · ElevenLabs Turbo v2.5 · ổn định 45 % · rõ 78 % · kịch tính 15 %");
assert.ok(settingsSummary(minimax).includes("MiniMax Speech 2.8 HD"));
assert.equal(settingsAdvice(fresh).length, 0);
assert.equal(settingsAdvice({ ...fresh, stability: 0.8, similarity_boost: 0.5, style: 0.5 }).length, 3);

// Stored choice: the switches never stay on without a voice; the dubbing gets the voice only when both are on.
const store = new Map();
const storage = { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
const NO_USE = { dubbing: false, documentary: false, product: false, compilation: false, package: false };
assert.deepEqual(loadChoice(storage), { settings: null, use: NO_USE, key_choice: "auto" });
saveChoice({ settings: null, use: { dubbing: true, documentary: true, product: true } }, storage);
assert.deepEqual(loadChoice(storage).use, NO_USE);
saveChoice({ settings: fresh, use: { dubbing: true, documentary: false } }, storage);
const choice = loadChoice(storage);
assert.equal(choice.settings.voice_name, "Arnold");
assert.equal(dubbingVoice(choice, true).language_code, "vi");
assert.equal(dubbingVoice(choice, false), null);
assert.equal(dubbingVoice({ ...choice, use: { dubbing: false, documentary: true } }, true), null);

// Voice pages from the host: only HTTPS previews, bounded fields.
const page = parseVoicePage({ voices: [
  { provider: "elevenlabs", voice_id: "a", name: "Arnold", gender: "male", age: "middle aged", accent: "american", languages: ["en", "vi"], preview_url: "https://x/a.mp3" },
  { voice_id: "b", name: "B", preview_url: "http://x/b.mp3" }, { name: "no id" }], has_more: true, total: 40 });
assert.equal(page.voices.length, 2);
assert.equal(page.voices[1].preview_url, "");
assert.deepEqual([page.hasMore, page.total], [true, 40]);
assert.equal(voiceTraits(page.voices[0]), "Nam · trung niên · american · tiếng en, vi");

// The host and engine agree on the preset (engine/dubflow/tts/vibi.py).
const engine = readFileSync(new URL("../../../engine/dubflow/tts/vibi.py", import.meta.url), "utf8");
assert.ok(engine.includes(`"model_id": "${MEGA_PROJECTS.model_id}", "stability": ${MEGA_PROJECTS.stability}, "similarity_boost": ${MEGA_PROJECTS.similarity_boost}`));

// ElevenLabs with the user's own ElevenLabs key: the service travels with the voice; a Vibi voice is sent as it always was.
const direct = defaultSettings("elevenlabs", { voice_id: "VR6AewLTigWG4xSOukaG", name: "Arnold", preview_url: "https://x/a.mp3", owner_id: "ab12cd34" }, "elevenlabs");
assert.deepEqual([direct.service, direct.owner_id, direct.model_id], ["elevenlabs", "ab12cd34", "eleven_turbo_v2_5"]);
assert.equal("service" in fresh, false, "a Vibi voice has no service field");
assert.deepEqual(Object.keys(settingsFor(fresh, "dubbing")).filter((key) => key === "service" || key === "owner_id"), []);
const sent = settingsFor(direct, "dubbing");
assert.deepEqual([sent.service, sent.owner_id, sent.language_code], ["elevenlabs", "ab12cd34", "vi"]);
assert.equal(normalizeSettings({ ...direct }).service, "elevenlabs");
assert.equal(normalizeSettings({ ...fresh, service: "vibi" }).service, undefined);
for (const bad of [{ service: "elevenlabs", provider: "minimax", voice_id: "a" }, { ...direct, service: "openai" }]) assert.equal(normalizeSettings(bad), null);
assert.equal(normalizeSettings({ ...direct, owner_id: "../x" }).owner_id, undefined);
assert.equal(normalizeSettings({ ...fresh, owner_id: "ab12cd34" }).owner_id, "ab12cd34", "an ElevenLabs voice keeps its owner through Vibi.pro (#1146)");
assert.equal(normalizeSettings({ ...minimax, owner_id: "ab12cd34" }).owner_id, undefined, "owners are ElevenLabs' own");
assert.deepEqual([settingsFor({ ...fresh, owner_id: "ab12cd34" }, "dubbing").owner_id, settingsFor({ ...fresh, owner_id: "ab12cd34" }, "dubbing").service],
  ["ab12cd34", undefined], "a Vibi voice is sent as it was, with its owner");
assert.equal(defaultSettings("minimax", undefined, "elevenlabs").service, undefined, "MiniMax only comes through Vibi.pro");
assert.equal(settingsSummary(direct), "Arnold · ElevenLabs (khóa riêng) Turbo v2.5 · ổn định 45 % · rõ 78 % · kịch tính 15 %");
assert.deepEqual([serviceOf(direct), serviceOf(fresh), serviceOf(null)], ["elevenlabs", "vibi", "vibi"]);
assert.deepEqual(Object.keys(SERVICE_SOURCES.elevenlabs), ["shared", "default", "mine"]);
assert.equal(sourceInfo("elevenlabs", "system").label, "Thư viện", "a source another service lacks falls back to the first");
assert.equal(sourceInfo("vibi", "cloned").provider, "minimax");
assert.ok(vietnameseAdvice({ ...direct, model_id: "eleven_multilingual_v2" }, "dubbing").includes("không có tiếng Việt"));
assert.equal(vietnameseAdvice({ ...direct, model_id: "eleven_multilingual_v2" }, "documentary"), null);
assert.equal(vietnameseAdvice(direct, "dubbing"), null);
saveChoice({ settings: direct, use: { dubbing: true, documentary: false } }, storage);
assert.equal(loadChoice(storage).settings.service, "elevenlabs");
assert.equal(dubbingVoice(loadChoice(storage), true).service, "elevenlabs");
const owned = parseVoicePage({ voices: [{ voice_id: "a", owner_id: "ab12" }, { voice_id: "b", owner_id: "../x" }] });
assert.equal(owned.voices[0].owner_id, "ab12");
assert.equal("owner_id" in owned.voices[1], false);
// The host, the engine and the dubbing worker carry the ElevenLabs key in one variable of its own.
const host = readFileSync(new URL("../src-tauri/src/vibi.rs", import.meta.url), "utf8");
const worker = readFileSync(new URL("../../../engine/dubflow/worker/production_job.py", import.meta.url), "utf8");
assert.ok(engine.includes(`"elevenlabs": "DUBFLOW_ELEVENLABS_KEY"`));
assert.ok(host.includes(`ELEVENLABS_KEY_ENV: &str = "DUBFLOW_ELEVENLABS_KEY"`));
assert.ok(worker.includes(`ELEVENLABS_KEY_ENV = "DUBFLOW_ELEVENLABS_KEY"`));
// Several keys per service (#1042): each row's state, the total, a reorder without a new check.
const checks = parseKeyChecks([
  { index: 0, masked: "…aaaa", ok: true, credit_balance: 40000, limit: 100000, resets_at: Date.UTC(2026, 11, 10) / 1000, email: "a@b.c" },
  { index: 1, masked: "…bbbb", ok: false, code: "NO_CREDITS", message: "Tài khoản ElevenLabs đã hết credit" },
  { index: 2, masked: "…cccc", ok: true, credit_balance: 5000, limit: 100000 },
  { index: 3, ok: true, credit_balance: null }, { index: -1, ok: true }, { masked: "x" }, null,
]);
assert.equal(checks.length, 4, "malformed answers are dropped");
assert.match(keyState(checks[0]).text, /^Còn 40\.000 \/ 100\.000 credit · làm mới \d\d\/12 · a@b\.c$/);
assert.equal(keyState(checks[0]).tone, "ok");
assert.deepEqual(keyState(checks[1]), { text: "Hết credit", tone: "bad" });
assert.equal(keyState(checks[2]).tone, "low", "under 10 % of the plan");
assert.equal(keyState(checks[3]).text, "Dùng được (không đọc được số dư)");
assert.deepEqual(keyState(undefined), { text: "Đang kiểm tra…", tone: "wait" });
assert.deepEqual(keyState({ index: 0, ok: true, credit_balance: 0 }), { text: "Hết credit", tone: "bad" });
assert.equal(keyState({ index: 0, ok: false, code: "FORBIDDEN", message: "Khóa thiếu quyền" }).text, "Khóa thiếu quyền");
assert.equal(keysTotal(checks), 45000);
assert.equal(keysTotal([checks[1]]), null);
assert.deepEqual(promoteCheck(checks, 2).map((check) => [check.index, check.masked]), [[0, "…cccc"], [1, "…aaaa"], [2, "…bbbb"], [3, undefined]]);
const view = readFileSync(new URL("../src/features/vibi/view.ts", import.meta.url), "utf8");
assert.ok(!view.includes('invoke("ai_key_set"'), "keys are added to the list, not written over the first");

console.log("vibi tests passed");

// Issue #1146: the key choice is kept with the voice; a job's own service and key travel as the key plan.
assert.deepEqual(KEY_CHOICES.map((choice) => choice.value), ["auto", "same_service", "in_order"]);
saveChoice({ settings: fresh, use: { dubbing: true, documentary: false }, key_choice: "in_order" }, storage);
assert.equal(loadChoice(storage).key_choice, "in_order");
store.set("dubflow.vibiVoice.v1", JSON.stringify({ settings: fresh, use: { dubbing: true, documentary: false }, key_choice: "cheapest" }));
assert.equal(loadChoice(storage).key_choice, "auto", "an unknown choice is the default");
const planned = { settings: fresh, use: { dubbing: false, documentary: false }, key_choice: "auto" };
assert.equal(keyPlan(planned), null, "all defaults: nothing to send");
assert.deepEqual(keyPlan({ ...planned, key_choice: "same_service" }, { service: "elevenlabs", key: 2 }), { choice: "same_service", service: "elevenlabs", key: 2 });
assert.deepEqual(keyPlan(planned, { service: "built_in" }), null);
assert.equal(dubbingVoice(planned, true), null, "the switch is off");
assert.equal(dubbingVoice(planned, true, { service: "vibi" }).voice_id, fresh.voice_id, "an agent's service turns the profile's voice on for its job");
assert.equal(dubbingVoice({ ...planned, use: { dubbing: true, documentary: false } }, true, { service: "built_in" }), null);
assert.equal(dubbingVoice({ ...planned, settings: minimax }, true, { service: "elevenlabs" }), null, "MiniMax is Vibi.pro's only");
// An agent's credits question (inbox kind voice_credits): checked again, answered with the profile's voice and masked keys.
const questions = parseCreditsRequests([
  { kind: "voice_credits", id: "mcp-20261205-100000-aaaaaaaa", profile: "p-0a1b2c3d", characters: 4200 },
  { kind: "voice_credits", id: "mcp-20261205-100000-bbbbbbbb", characters: -5 },
  { kind: "voice_credits", id: "job-1" }, { kind: "dubbing", id: "mcp-20261205-100000-cccccccc" }, null,
]);
assert.deepEqual(questions, [{ id: "mcp-20261205-100000-aaaaaaaa", profile: "p-0a1b2c3d", characters: 4200 },
  { id: "mcp-20261205-100000-bbbbbbbb", profile: null, characters: 0 }]);
assert.deepEqual(creditsArgs(planned, 10), { settings: settingsFor(fresh, "dubbing"), characters: 10 });
assert.deepEqual(creditsArgs({ ...planned, settings: null }, 10), { settings: null, characters: 10 });
const answered = creditsReport(planned, { services: { vibi: { keys: [{ key: 1, masked: "…aaaa", credit_balance: 5 }] } } });
assert.equal(answered.state, "ANSWERED");
assert.deepEqual(answered.voice, { name: "Arnold", provider: "elevenlabs", service: "vibi", model_id: "eleven_turbo_v2_5" });
assert.equal(creditsReport({ ...planned, settings: null }, null).voice, null);

// Issue #1147: Bán hàng, Tổng hợp and Gói đăng bài have their own switches (off by default: VieNeu as before), read
// Vietnamese, and send the voice with the key plan; a run's own service turns the voice on for that run.
assert.deepEqual([...VIBI_USES], ["dubbing", "documentary", "product", "compilation", "package"]);
saveChoice({ settings: fresh, use: { ...NO_USE, product: true }, key_choice: "same_service" }, storage);
const tools = loadChoice(storage);
assert.deepEqual(tools.use, { ...NO_USE, product: true });
assert.equal(useVoice(tools, "product").language_code, "vi");
assert.equal(useVoice(tools, "documentary", { service: "vibi" }).language_code, "en");
assert.equal(useVoice(tools, "compilation"), null, "Tổng hợp's switch is off");
assert.deepEqual(toolVoice(tools, "package"), {}, "nothing new: VieNeu");
assert.deepEqual(toolVoice(tools, "product"), { vibi: settingsFor(fresh, "product"), vibiPlan: { choice: "same_service" } });
assert.deepEqual(toolVoice(tools, "package", { service: "elevenlabs", key: 3 }),
  { vibi: settingsFor(fresh, "package"), vibiPlan: { choice: "same_service", service: "elevenlabs", key: 3 } });
assert.deepEqual(toolVoice(tools, "product", { service: "built_in" }), {});
assert.deepEqual(toolVoice(tools, "compilation", { service: "profile", key: 2 }), {}, "profile follows the switch");
assert.equal(vietnameseAdvice({ ...fresh, model_id: "eleven_multilingual_v2" }, "product") !== null, true);
// An agent's run through the inbox: checked again, started with the page's command and the voice, or refused.
const runs = parseAgentRuns([
  { kind: "compilation", id: "mcp-20261205-100000-aaaaaaaa", voice_service: "profile", request: { title: "Top", items: [] }, profile: "p-1234abcd" },
  { kind: "package", id: "mcp-20261205-100000-bbbbbbbb", voice_service: "vibi", voice_key: 2, request: { outputPath: "D:/x/final_vi.mp4" } },
  { kind: "docu_narrate", id: "mcp-20261205-100000-cccccccc", voice_service: "elevenlabs", voice_key: 11, request: { dir: "D:/Phim", voice: "am_michael" },
    profile: "p-9be9a135" },
  { kind: "package", id: "mcp-20261205-100000-dddddddd", voice_service: "built_in", request: {} },
  { kind: "compilation", id: "mcp-20261205-100000-eeeeeeee", voice_service: "vibi", request: { cpuOnly: true } },
  { kind: "product_render", id: "mcp-20261205-100000-ffffffff", voice_service: "vibi", request: {} }, null,
  { kind: "docu_cta", id: "mcp-20261205-100000-gggggggg", voice_service: "profile", request: { dir: "D:/Phim" } },
  { kind: "docu_cta", id: "mcp-20261205-100000-hhhhhhhh", voice_service: "profile", request: { dir: "D:/Phim", voice: "x" } },
]);
assert.deepEqual(runs.map((run) => [run.kind, run.voiceService, run.voiceKey, run.profile]),
  [["compilation", "profile", null, null], ["package", "vibi", 2, null], ["docu_narrate", "elevenlabs", null, "p-9be9a135"],
   ["docu_cta", "profile", null, null]], "#1281: only a narration names its project's profile");
// The CTA lines: the narration's own voice, whatever the profile's switch says (Issue #1223).
assert.deepEqual(runCommand(runs[3], { settings: null, use: {}, key_choice: "auto" }, false), { command: "docu_cta_voice", args: { dir: "D:/Phim" } });
assert.equal(startedReport(runs[3], null).project, "D:/Phim");
assert.deepEqual(RUN_KEYS.docu_cta, ["dir"]);
assert.deepEqual(RUN_KEYS.docu_narrate, ["dir", "voice", "speed"]);
const off = { settings: fresh, use: { ...NO_USE }, key_choice: "auto" };
assert.match(runCommand(runs[0], off, false).refused, /đang tắt giọng đám mây cho Tổng hợp/);
assert.deepEqual(runCommand(runs[0], { ...off, use: { ...NO_USE, compilation: true } }, true),
  { command: "compilation_render", args: { request: { title: "Top", items: [], cpuOnly: true, vibi: settingsFor(fresh, "compilation"), vibiPlan: null } } });
assert.deepEqual(runCommand(runs[1], off, false),
  { command: "package_video", args: { request: { outputPath: "D:/x/final_vi.mp4", cpuOnly: false, vibi: settingsFor(fresh, "package"), vibiPlan: { service: "vibi", key: 2 } } } });
assert.deepEqual(runCommand(runs[2], off, false),
  { command: "docu_narrate", args: { dir: "D:/Phim", voice: "am_michael", speed: 1, vibi: settingsFor(fresh, "documentary"), vibiPlan: { service: "elevenlabs" } } });
assert.match(runCommand(runs[2], { ...off, settings: minimax }, false).refused, /MiniMax/);
// An agent's narrate speed reads the cloud voice at it (the Fehmarnbelt film), inside the service's range; 1 keeps the profile's.
const slower = { ...runs[2], request: { ...runs[2].request, speed: 0.86 } };
assert.equal(runCommand(slower, off, false).args.vibi.speed, 0.86);
assert.equal(runCommand({ ...slower, request: { ...slower.request, speed: 0.5 } }, off, false).args.vibi.speed, 0.7);
assert.equal(withSpeed({ provider: "minimax", speed: 1 }, 1.6).speed, 1.6);
assert.equal(withSpeed({ provider: "elevenlabs", speed: 0.9 }, 1).speed, 0.9);
assert.match(runCommand(runs[1], { ...off, settings: null }, false).refused, /chưa chọn giọng đám mây/);
assert.deepEqual(startedReport(runs[0], "D:/out/run-1").run, "D:/out/run-1");
assert.equal(startedReport(runs[1], null).video, "D:/x/final_vi.mp4");
assert.equal(startedReport(runs[2], null).project, "D:/Phim");
// The inbox keys match the host's lists.
const inbox = readFileSync(new URL("../src-tauri/src/inbox.rs", import.meta.url), "utf8");
for (const [name, kind] of [["COMPILATION_KEYS", "compilation"], ["PACKAGE_KEYS", "package"], ["NARRATE_KEYS", "docu_narrate"], ["CTA_KEYS", "docu_cta"]]) {
  const found = inbox.match(new RegExp(`const ${name}: \\[&str; (\\d+)\\] = \\[([^\\]]+)\\]`));
  assert.ok(found, name);
  assert.deepEqual([...found[2].matchAll(/"([A-Za-z]+)"/g)].map((match) => match[1]), [...RUN_KEYS[kind]]);
}
console.log("vibi tool voice tests passed");
