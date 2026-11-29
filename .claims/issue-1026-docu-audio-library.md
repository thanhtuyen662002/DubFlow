DUBFLOW_PR_V1
Issue: #1026
Lease-Owner: Claude/issue-1026-docu-audio-library
Lease-Heartbeat: 2026-11-29T18:00:00Z
Tested-Base-SHA: d7c817b6995d738f20194806196bbbd643051b3b
Conflict-Domains: documentary-audio, documentary-render, documentary-script-schema, ci-component-registry
Expected-Paths:
- .claims/issue-1026-docu-audio-library.md
- README.md
- docs/adr/ADR-0049-documentary.md
- scripts/build_docu_audio_library.py
- scripts/ci/component_registry.json
- engine/dubflow/docu/audiolib.py
- engine/dubflow/docu/automix.py
- engine/dubflow/docu/soundscape.py
- engine/dubflow/docu/overlays.py
- engine/dubflow/docu/roughcut.py
- engine/dubflow/docu/script.py
- engine/dubflow/docu/__main__.py
- engine/dubflow/mcp/server.py
- tests/docu/test_audio_library.py
- tests/docu/test_automix.py
- tests/docu/test_roughcut.py
- tests/docu/test_tier3.py
- tests/docu/test_vibi_voice.py
- apps/desktop/src/features/docu/model.ts
- apps/desktop/src/features/docu/view.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src-tauri/src/docu.rs
- apps/desktop/test/docu.test.mjs
Required-CI: PR Fast + PR Integration

## Status
Real-audio library builder and the dynamic auto-mix for documentaries.
