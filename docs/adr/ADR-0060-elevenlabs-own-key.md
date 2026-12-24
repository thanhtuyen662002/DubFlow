# ADR-0060: ElevenLabs voices with the user's own ElevenLabs key

Status: Accepted. Issue #1020. Extends the Vibi.pro voices (#632).

## Context

DubFlow reads dubbing and documentary narration with cloud voices through Vibi.pro (#632). Vibi.pro resells
ElevenLabs and MiniMax behind one API, paid with the user's Vibi.pro key and credits. The owner asked for ElevenLabs
straight from ElevenLabs as well, with their own ElevenLabs API key.

Vibi.pro's ElevenLabs routes mirror ElevenLabs' API (the same `xi-api-key` header, the same shared-library filters,
the same voice settings). ElevenLabs itself differs in four ways (https://elevenlabs.io/docs/api-reference):

- Speech is synchronous: `POST /v1/text-to-speech/{voice_id}` answers with the MP3, with no task to poll.
- `language_code` is not taken by Multilingual v2, which also has no Vietnamese.
- A shared-library voice may first have to be added to the account (`POST /v1/voices/add/{owner}/{voice}`). Free plans
  cannot use library voices through the API.
- Errors are `{"detail": {"code", "message"}}`: 401 for the key, 402 for credits, 403 for access, 429 for limits.

## Decision

1. A voice's settings carry `service`: `vibi` (also when absent, so every saved choice and every existing
   `cloud_voice.json` keeps its meaning) or `elevenlabs`. They may also carry `owner_id`, a library voice's public
   owner, for ElevenLabs only. MiniMax remains Vibi.pro's only.
2. `engine/dubflow/tts/elevenlabs.py` has `ElevenLabsClient`, which answers the same calls as `VibiClient` (`me`,
   `models`, `voices`, `speak`, `download`):
   - `vibi.client_for(service, key)` picks the client.
   - `VibiSpeaker`, the dubbing engine, the documentary narration and the desktop's calls drive either client, with the
     same audio cache and duration fit.
   - `speak` adds a library voice once when ElevenLabs refuses it and its owner is known.
3. `VoiceSettings.identity()` adds `service` only when it is not `vibi`. A Vibi voice keeps its identity, so cached
   sentences and job checkpoints are not paid for or redone.
4. Each service has its own key:
   - Both keys are kept in Windows Credential Manager (`DubFlow/ai-key/vibi`, `DubFlow/ai-key/elevenlabs`).
   - Each key reaches the engine only in its own variable (`DUBFLOW_VIBI_KEY`, `DUBFLOW_ELEVENLABS_KEY`), and only
     for a voice of its own service.
   - The engine removes both variables on start.
   - A closed-keys candidate drops both.
5. The webview still never calls either service. Every listing, preview and sample goes through the host.
6. Amended by Issue #1315: both services' audio is decoded in one place (`vibi.decode`, FFmpeg reading a pipe), and a
   bad file never blocks a run for good:
   - FFmpeg is told the format when the first bytes name it (`mp3` for an ID3 tag or an MPEG audio frame, `wav` for
     RIFF/WAVE) and probes only what is left. Its probe takes some good MP3 files for raw H.266 video.
   - Audio FFmpeg refuses leaves the cache and is read once more (`AudioCache.read`), so that sentence may be paid for a
     second time. When the second file is refused too, the run fails with `DECODE_FAILED` and the cache keeps neither.
   - An FFmpeg that cannot start, hangs or is killed says nothing about the file: the paid-for audio stays in the cache.

## Consequences

- Cài đặt › Giọng đọc has a key card per service. The voice studio switches between Vibi.pro and "ElevenLabs (khóa
  riêng)". ElevenLabs has the sources Thư viện, Mặc định and Giọng của tôi.
- The same voice through another service is other audio (another identity), and is cached and paid for separately.
- A missing key, a refused key or empty credits still never fails a dubbing job: it falls back to the built-in voice and
  says which service failed.
- ElevenLabs' balance is the credits left this period (`character_limit - character_count`). A key without the User
  permission still reads; its balance is shown as unknown.
