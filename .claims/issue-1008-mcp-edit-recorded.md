DUBFLOW_PR_V1
Issue: #1008
Lease-Owner: Claude/issue-1008-mcp-edit-recorded
Lease-Heartbeat: 2026-11-29T04:00:00Z
Tested-Base-SHA: 2f023ab492027a0d1b4a75afcda8c4be0c6efe6b
Conflict-Domains: mcp-server, desktop-editor
Expected-Paths:
- .claims/issue-1008-mcp-edit-recorded.md
- docs/adr/ADR-0059-mcp-edit-inbox.md
- engine/dubflow/mcp/editing.py
- engine/dubflow/mcp/outputs.py
- engine/dubflow/mcp/server.py
- tests/docu/test_mcp_editing.py
- tests/docu/test_mcp_outputs.py
- apps/desktop/src/features/edit/agent.ts
- apps/desktop/src/features/docu/view.ts
- apps/desktop/test/edit_agent.test.mjs
Required-CI: PR Fast + PR Integration

## Status
Agents edit only videos this computer's queue finished; list_dubbed_videos marks them editable.
