DUBFLOW_PR_V1
Issue: #1273
Lease-Owner: Claude/issue-1273-inbox-self-heal
Lease-Heartbeat: 2026-12-11T22:10:29Z
Tested-Base-SHA: 62f11515deb95c90fadceffaec4c5903f1e78749
Conflict-Domains: desktop-inbox, desktop-main, mcp-inbox-replies
Expected-Paths:
- .claims/issue-1273-inbox-self-heal.md
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src/main.ts
- apps/desktop/src/features/queue/inbox.ts
- apps/desktop/test/inbox.test.mjs
- engine/dubflow/mcp/appseen.py
- engine/dubflow/mcp/dubbing.py
- engine/dubflow/mcp/editing.py
- engine/dubflow/mcp/studio.py
- engine/dubflow/mcp/voices.py
- tests/docu/test_mcp_app_seen.py
- docs/adr/ADR-0058-mcp-queue-inbox.md
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
