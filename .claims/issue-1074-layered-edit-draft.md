DUBFLOW_PR_V1
Issue: #1074
Lease-Owner: Claude/issue-1074-layered-edit-draft
Lease-Heartbeat: 2026-12-02T20:16:05Z
Tested-Base-SHA: 080ed73a9cc453eb9745f9e0cae06c893bf4238c
Conflict-Domains: docu-engine, mcp-docu, desktop-docu, desktop-editor
Expected-Paths:
- .claims/issue-1074-layered-edit-draft.md
- docs/adr/ADR-0063-layered-edit-draft.md
- engine/dubflow/docu/edit_layers.py
- engine/dubflow/docu/__main__.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/activity.py
- tests/docu/test_edit_layers.py
- tests/docu/test_mcp.py
- apps/desktop/src-tauri/src/docu.rs
- apps/desktop/src-tauri/src/edit.rs
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src/features/edit/draft_watch.ts
- apps/desktop/src/features/edit/docu_layers.ts
- apps/desktop/src/features/edit/docu_layers_view.ts
- apps/desktop/src/features/edit/view.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/package.json
- apps/desktop/test/docu_layers.test.mjs
- apps/desktop/test/draft_watch.test.mjs
- apps/desktop/test/edit_autosave.test.mjs
Required-CI: PR Fast + PR Integration (documentary selected) + Documentary Windows + PR Desktop Editor Windows
