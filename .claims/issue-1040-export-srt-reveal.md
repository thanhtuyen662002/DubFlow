DUBFLOW_PR_V1
Issue: #1040
Lease-Owner: Claude/issue-1040-export-srt-reveal
Lease-Heartbeat: 2026-12-01T12:00:00Z
Tested-Base-SHA: 8c073f09c1897813ab3540fdf7c23c18cb6f5d34
Conflict-Domains: desktop-editor, desktop-host-shell
Expected-Paths:
- .claims/issue-1040-export-srt-reveal.md
- apps/desktop/src/features/edit/plain_subs.ts
- apps/desktop/test/plain_layers.test.mjs
- apps/desktop/index.html
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/thumbnail.rs
Required-CI: PR Fast + PR Integration

## Status
Clean exports keep their .srt; Mở thư mục opens the export's folder with it selected.
