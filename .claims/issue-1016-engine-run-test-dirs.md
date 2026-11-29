DUBFLOW_PR_V1
Issue: #1016
Lease-Owner: Claude/issue-1016-engine-run-test-dirs
Lease-Heartbeat: 2026-11-29T02:00:00Z
Tested-Base-SHA: 21e7db84a6eaabc40f4d3e892e1f2726b9b45183
Conflict-Domains: desktop-host-tests
Expected-Paths:
- .claims/issue-1016-engine-run-test-dirs.md
- apps/desktop/src-tauri/src/engine_run.rs
Required-CI: PR Fast + PR Integration

## Status
Each engine_run test gets its own temp folder.
