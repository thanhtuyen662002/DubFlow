DUBFLOW_PR_V1
Issue: #1058
Lease-Owner: Claude/issue-1058-profile-note
Lease-Heartbeat: 2026-12-02T01:30:00Z
Tested-Base-SHA: 317ccf3a41bff57fc812d6a9f4a55f57a539647a
Conflict-Domains: desktop-settings, desktop-host-profiles, mcp-profiles
Expected-Paths:
- .claims/issue-1058-profile-note.md
- apps/desktop/index.html
- apps/desktop/src-tauri/src/profiles.rs
- apps/desktop/src/features/profiles/sync.ts
- apps/desktop/src/features/profiles/view.ts
- apps/desktop/src/styles.css
- apps/desktop/test/profiles.test.mjs
- docs/adr/ADR-0061-settings-profiles.md
- engine/dubflow/mcp/activity.py
- engine/dubflow/mcp/profiles.py
- engine/dubflow/mcp/server.py
- tests/docu/test_mcp.py
- tests/docu/test_mcp_profiles.py
Required-CI: PR Fast + PR Integration
