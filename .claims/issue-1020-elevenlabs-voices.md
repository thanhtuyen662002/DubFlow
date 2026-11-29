DUBFLOW_PR_V1
Issue: #1020
Lease-Owner: Claude/issue-1020-elevenlabs-voices
Lease-Heartbeat: 2026-11-29T08:00:00Z
Tested-Base-SHA: 632f6767e0d3a841909c8be4280509dda7881834
Conflict-Domains: tts-cloud-voices, desktop-voice-settings, desktop-host-keys
Expected-Paths:
- .claims/issue-1020-elevenlabs-voices.md
- docs/adr/ADR-0060-elevenlabs-own-key.md
- engine/dubflow/tts/elevenlabs.py
- engine/dubflow/tts/vibi.py
- engine/dubflow/worker/b2_audio.py
- engine/dubflow/worker/production_job.py
- engine/dubflow/docu/__main__.py
- tests/tts/test_elevenlabs.py
- tests/production/worker/test_cloud_voice.py
- apps/desktop/src-tauri/src/vibi.rs
- apps/desktop/src-tauri/src/ai_keys.rs
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/docu.rs
- apps/desktop/src/features/vibi/model.ts
- apps/desktop/src/features/vibi/view.ts
- apps/desktop/src/features/docu/view.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src/styles.css
- apps/desktop/index.html
- apps/desktop/test/vibi.test.mjs
Required-CI: PR Fast + PR Integration

## Status
ElevenLabs voices with the user's own ElevenLabs key, beside Vibi.pro, in Lồng tiếng and Phim tài liệu.
