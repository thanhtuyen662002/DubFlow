DUBFLOW_PR_V1
Issue: #1044
Lease-Owner: Claude/issue-1044-settings-profiles
Lease-Heartbeat: 2026-12-01T20:00:00Z
Tested-Base-SHA: d657e57d8c345e1e7db7b5644bd5acc2376ac00b
Conflict-Domains: desktop-settings, desktop-queue, desktop-build, mcp-tools
Expected-Paths:
- .claims/issue-1044-settings-profiles.md
- docs/adr/ADR-0061-settings-profiles.md
- apps/desktop/src-tauri/src/profiles.rs
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src/features/profiles/keys.ts
- apps/desktop/src/features/profiles/sync.ts
- apps/desktop/src/features/profiles/view.ts
- apps/desktop/src/features/queue/model.ts
- apps/desktop/src/features/queue/inbox.ts
- apps/desktop/src/features/ai/settings.ts
- apps/desktop/src/features/ai/translation_prefs.ts
- apps/desktop/src/features/ai/glossary.ts
- apps/desktop/src/main.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src/styles.css
- apps/desktop/index.html
- apps/desktop/package.json
- apps/desktop/test/profiles.test.mjs
- apps/desktop/test/ai_context.test.mjs
- engine/dubflow/mcp/profiles.py
- engine/dubflow/mcp/dubbing.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/activity.py
- tests/docu/test_mcp_profiles.py
- tests/docu/test_mcp.py
Required-CI: PR Fast + PR Integration
