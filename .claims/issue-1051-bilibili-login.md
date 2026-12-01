DUBFLOW_PR_V1
Issue: #1051
Lease-Owner: Claude/issue-1051-bilibili-login
Lease-Heartbeat: 2026-12-01T23:30:00Z
Tested-Base-SHA: debeb7d5def341f38eb861a6d6b485cfb875cf07
Conflict-Domains: desktop-bilibili-session, discovery-adapters
Expected-Paths:
- .claims/issue-1051-bilibili-login.md
- apps/desktop/src-tauri/src/bilibili_session.rs
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src/features/bilibili/view.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/test/links.test.mjs
- engine/dubflow/discovery/__main__.py
- engine/dubflow/discovery/bilibili.py
- tests/discovery/test_discovery.py
Required-CI: PR Fast + PR Integration
