DUBFLOW_PR_V1
Issue: #1042
Lease-Owner: Claude/issue-1042-voice-keys
Lease-Heartbeat: 2026-12-01T18:00:00Z
Tested-Base-SHA: be22147f42b929e19bf646bb54600d58d60c099f
Conflict-Domains: desktop-host-keys, tts-cloud-voices, desktop-voice-settings
Expected-Paths:
- .claims/issue-1042-voice-keys.md
- apps/desktop/src-tauri/src/ai_keys.rs
- apps/desktop/src-tauri/src/vibi.rs
- apps/desktop/src-tauri/src/main.rs
- engine/dubflow/tts/vibi.py
- engine/dubflow/tts/elevenlabs.py
- tests/tts/test_key_rotation.py
- apps/desktop/src/features/vibi/model.ts
- apps/desktop/src/features/vibi/view.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src/styles.css
- apps/desktop/test/vibi.test.mjs
Required-CI: PR Fast + PR Integration

## Status
Several voice keys per service, rotated, with their credits checked in Cài đặt.
