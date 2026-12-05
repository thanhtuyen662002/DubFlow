DUBFLOW_PR_V1
Issue: #1146
Lease-Owner: Claude/issue-1146-voice-key-plan
Lease-Heartbeat: 2026-12-06T23:30:00Z
Tested-Base-SHA: 646eaba87cbdf2fa5b228652189e37039e7b905c
Conflict-Domains: tts-cloud, worker-dubbing, docu-narration, desktop-vibi, desktop-inbox, mcp, profiles, adr
Expected-Paths:
- .claims/issue-1146-voice-key-plan.md
- engine/dubflow/tts/voice_plan.py
- engine/dubflow/tts/vibi.py
- engine/dubflow/tts/elevenlabs.py
- engine/dubflow/worker/production_job.py
- engine/dubflow/worker/b2_audio.py
- engine/dubflow/docu/__main__.py
- engine/dubflow/mcp/dubbing.py
- engine/dubflow/mcp/voices.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/profiles.py
- engine/dubflow/mcp/activity.py
- apps/desktop/src-tauri/src/vibi.rs
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/docu.rs
- apps/desktop/src/features/vibi/model.ts
- apps/desktop/src/features/vibi/view.ts
- apps/desktop/src/features/queue/inbox.ts
- apps/desktop/src/main.ts
- apps/desktop/test/vibi.test.mjs
- apps/desktop/test/inbox.test.mjs
- docs/adr/ADR-0066-cloud-voice-key-plan.md
- tests/fixtures/voice_plan_cases.json
- tests/test_voice_plan.py
- tests/docu/test_mcp_voice_credits.py
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
