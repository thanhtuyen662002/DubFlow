DUBFLOW_PR_V1
Issue: #1147
Lease-Owner: Claude/issue-1147-cloud-voice-tools
Lease-Heartbeat: 2026-12-05T12:30:00Z
Tested-Base-SHA: 646eaba87cbdf2fa5b228652189e37039e7b905c
Depends-On: #1146 (PR #1148, stacked until it merges)
Conflict-Domains: tts-cloud, product, compilation, package, docu-narration, desktop-vibi, desktop-inbox, mcp, profiles, adr
Expected-Paths:
- .claims/issue-1147-cloud-voice-tools.md
- engine/dubflow/tts/vibi.py
- engine/dubflow/tts/voice_plan.py
- engine/dubflow/product/**
- engine/dubflow/compilation/**
- engine/dubflow/package/**
- engine/dubflow/docu/__main__.py
- engine/dubflow/mcp/**
- apps/desktop/src-tauri/src/{vibi,product,compilation,compilation_raw,package,inbox,main,docu}.rs
- apps/desktop/src/features/{vibi,product,compilation,package,docu}/**
- apps/desktop/src/main.ts
- apps/desktop/test/**
- tests/{tts,product,compilation,package,docu}/**
- docs/adr/ADR-0066-cloud-voice-key-plan.md
- README.md
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
