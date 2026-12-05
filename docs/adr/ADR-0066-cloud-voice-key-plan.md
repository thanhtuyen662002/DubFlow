# ADR-0066: Credit-aware cloud voice keys

Status: Accepted. Issue #1146 (epic #1145). Extends ADR-0060 (ElevenLabs with the user's own key) and Issue #1042
(several keys per service).

## Context

The owner keeps several Vibi.pro and ElevenLabs keys (#1042). Until now a job used them in their saved order: key 1
read every line until it ran dry, then the next key took over. A long video could therefore:

- change account halfway, after part of the narration was already paid for on a key that could not finish it;
- stop when every key ran dry, with nothing usable to show for the credits spent;
- never use a key with plenty of credits while an almost empty key came first.

The owner asked for the choice to be made before reading, for every tool that reads a cloud voice, and for an agent
(DubFlow MCP) to be able to choose the service and key itself, based on the profile's settings, without ever holding a
key.

Both services count credits per character of input text:

- Vibi.pro: "Credits are deducted per character of input text"; each model lists its rate (`credit_ratio` for MiniMax
  and CapCut, `model_rates.character_cost_multiplier` for ElevenLabs), and `GET /v1/auth/me` returns `credit_balance`
  (https://vibi.pro/llms.txt).
- ElevenLabs: `GET /v1/models` lists `model_rates.character_cost_multiplier`, and `GET /v1/user/subscription` gives
  `character_limit - character_count` (ADR-0060).

Vibi.pro resells ElevenLabs, so an ElevenLabs voice can be read through either service with the same voice id, model
and settings. A MiniMax voice exists only on Vibi.pro.

## Decision

1. `engine/dubflow/tts/voice_plan.py` plans a run before any line is paid for:
   - Characters to read: the distinct non-empty lines not already in the audio cache.
   - Credits needed: characters × the model's rate as the service lists it (`vibi.credit_rate`; 1 when the listing does
     not say or cannot be read), plus `MARGIN` (15 %), rounded up.
   - Each saved key's credits left (`me()`), in saved order. A key that refuses (`KEY_INVALID`, …) is unusable; a busy
     server (a retryable error) or a key that hides its balance (ElevenLabs without the User permission) is unknown.
   - The first key whose credits cover the whole run reads it. With the "auto" choice and an ElevenLabs voice, the
     other service's keys come after the voice's own service's keys.
   - No key is known to cover it: a key with an unknown balance is tried; else the key with the most credits starts and
     the others follow, fullest first, with a note saying whether the keys together cover it.
   - Every key empty or refused: `NO_CREDITS` before any line is read.
   - Everything already cached: no question is asked and no credit is spent.
2. `PlannedClient` reads every line with the chosen key, in the settings of that key's service. It moves to the next
   key only when the current one refuses a line (`vibi.ROTATE`), or when a voice the other service lacks
   (`NOT_FOUND`, `VOICE_DENIED`) was being read through that service. The new key stays current. Each change is
   reported in plain Vietnamese naming the service and key number, never the key.
3. The profile's `cloud_voice` gains `key_choice` (Cài đặt › Giọng đọc › "Khi có nhiều khóa"):
   - `auto` (default): as above, both services for an ElevenLabs voice.
   - `same_service`: as above, the voice's own service only.
   - `in_order`: the saved order, no question first (the behaviour before this ADR).
4. One job may name its `service` (`vibi`, `elevenlabs`) and the 1-based `key` that starts it. A named service is the
   only one used. A named key starts the job even when it does not cover it (the note says so); the other keys follow.
5. The plan travels as `plan: {choice?, service?, key?}`, checked by the host (`vibi.rs::checked_plan`) and again by the
   engine (`voice_plan.job_options`):
   - in `cloud_voice.json` beside a dubbing job's outputs (start_job's `cloudVoicePlan`);
   - in `vibi_voice.json` for documentary narration (docu_narrate's `vibiPlan`).
   Unknown fields, choices, services or key numbers are refused.
6. Keys (amends ADR-0060 decision 4): a job whose plan may read through either service gets both services' keys, each
   in its own variable (`DUBFLOW_VIBI_KEY`, `DUBFLOW_ELEVENLABS_KEY`). A key still only ever goes to its own service's
   API, and the engine still removes both variables on start. A job that names its service gets only that service's
   keys.
7. `owner_id` (amends ADR-0060 decision 1) is kept for every ElevenLabs voice, also one chosen through Vibi.pro, so an
   ElevenLabs key can add a library voice when a job reads it straight from ElevenLabs. ElevenLabs' own list gives it;
   Vibi.pro's documented shared-voice list does not show `public_owner_id`, so DubFlow keeps it from Vibi.pro only when
   it is sent. Without it, a library voice that is not in the ElevenLabs account is refused on the first line read
   through ElevenLabs (`NOT_FOUND` or `VOICE_DENIED`), which hands the line back to the Vibi.pro keys (decision 2) before any ElevenLabs
   credit is spent. `owner_id` is not part of `VoiceSettings.identity()`: cached sentences and checkpoints keep their
   identity.
8. The audio cache and the dubbing checkpoints use the job's voice settings, whichever key or service reads a line:
   the same voice, model and settings give the same voice.
9. Agents (DubFlow MCP):
   - `get_voice_credits` (read-only): the MCP server leaves an inbox request of kind `voice_credits` (profile,
     characters); the open app asks the host (`voice_credits`, masked keys only) and answers with `inbox_report`
     (state `ANSWERED`). The answer has each key's number, masked tail, credits and reset date, the profile's voice,
     use and key choice, and, for a character count, the credits needed per service and the keys that cover them. The
     tool waits up to 30 s, else returns the request id to ask again.
   - `queue_dubbing_job` gains `voice_service` (`profile`, `vibi`, `elevenlabs`, `built_in`) and `voice_key`. They are
     checked against the profile's cloud voice before anything is queued (no voice chosen, MiniMax through
     ElevenLabs, a key without a cloud voice). `vibi`/`elevenlabs` turns the profile's cloud voice on for that job;
     `built_in` turns it off.
   - Inbox options `voice_service`, `voice_key` (inbox.rs `OPTION_KEYS`); the queue job keeps them (`voiceService`,
     `voiceKey`).
10. Every tool that narrates (Issue #1147) takes the profile's cloud voice with the same plan:
    - The profile's `cloud_voice.use` gains `product` (Bán hàng), `compilation` (Tổng hợp) and `package` (Gói đăng
      bài), off by default (VieNeu as before), beside `dubbing` and `documentary`. These tools read Vietnamese.
    - The host writes the voice and its plan to `vibi_voice.json` in the run's work folder (`vibi.rs::tool_narration`)
      and starts the engine with `--vibi <file>` and the keys of decision 6. A voice with no saved key still starts the
      run (`tool_secrets`); the engine then reads with VieNeu.
    - The engine (`tts/cloud_narration.py`) plans every sentence the run will read before the first is paid for:
      Bán hàng the variants it makes, Tổng hợp its intro, leads and outro (raw compilations through `before_speech`,
      once the parts are known), Gói đăng bài its intro and outro. A plan that fails (`KEY_MISSING`, `NO_CREDITS`,
      settings a service refuses) leaves the run on VieNeu with the reason in its status, before any credit is spent.
    - The voice's identity (`"vibi:" + VoiceSettings.identity()`) is decided before the run and names its narration:
      Bán hàng keeps and reuses narration only in the same voice (`reuse.find`; a run with narration sidecars no longer
      falls back to its captions), Tổng hợp and Gói đăng bài key their recipes with it, so VieNeu and cloud lines never
      mix in one video.
    - Made again (Bán hàng's re-render, a raw compilation's re-render), a run keeps the voice and plan it was made with
      (`vibi.rs::narration_again` reads them back, without the old plan's choice of key), with the keys saved today.
    - Agents: `create_product_video`, `create_compilation`, `package_video` and `narrate` gain `voice_service`
      (`profile`, `vibi`, `elevenlabs`, `built_in`) and `voice_key`. `profile` follows the tool's switch; `vibi` or
      `elevenlabs` turns the voice on for that run; `built_in` (or a switch that is off) leaves the run to the MCP
      server with VieNeu, as before. A run with the cloud voice is started by the open app, which holds the keys:
      the MCP server leaves an inbox request (`product_render` with `voice_service`, `voice_key`; new kinds
      `compilation`, `package`, `docu_narrate` with only the keys the page's own command takes: inbox.rs
      `COMPILATION_KEYS`, `PACKAGE_KEYS`, `NARRATE_KEYS`), the app checks it again (`agent_runs.ts`), starts the
      page's command with the voice and its plan, and answers `STARTED` with the run, video or project. The agent
      follows with `request` on `get_product_video` (as for a mastered render),
      `get_compilation`, `get_video_job` and `narrate`, then as before. No key reaches the
      MCP server or a project file.

## Consequences

- A video no longer changes key halfway when a saved key covers it, and an empty set of keys is found before credits
  are spent.
- Planning asks each key's balance and one model listing per service: a few small requests before a job.
- The estimate is the input text the job reads. Dubbing counts the translated subtitle lines (the phrases DubFlow joins
  them into have about the same characters); documentary narration counts the exact lines it reads and skips cached ones.
- A rate the service changes is read at the time of the job; DubFlow keeps no price table.
- Bán hàng, Tổng hợp, Gói đăng bài and MCP narration take the same plan (decision 10). An agent's run with the cloud
  voice needs the DubFlow app open; without it the request waits (`WAITING_FOR_APP`) and nothing is read.
- A run's narration is kept per voice: turning a tool's cloud voice on or off makes its narration again, once.
