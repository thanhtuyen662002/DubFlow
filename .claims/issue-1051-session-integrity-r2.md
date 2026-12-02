DUBFLOW_PR_V1
Issue: #1051
Lease-Owner: Claude/issue-1051-session-integrity-r2
Lease-Heartbeat: 2026-12-02T17:40:00Z
Tested-Base-SHA: d9797c5255127b42a7c13e1c8cec7e11f70a40f0
Conflict-Domains: desktop-bilibili-session-integrity,desktop-host-command-serialization
Expected-Paths:
- .claims/issue-1051-session-integrity-r2.md
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/bilibili_session.rs
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows

## Bounded assignment — Coder 2 / Claude (sole active task)

This is the current-Main r2 follow-up to the already merged PR #1052. Issue #1051 remains OPEN because post-merge source review found three session-integrity gaps. The prior metadata-only PR #1057 was closed without implementation; its branch is preserved. This branch is a fresh claim from current Main d9797c52. Claude owns this task only.

## Hard / soft dependencies
- Hard-Dependencies: none.
- Soft-Dependencies: none.
- Conflict-Domains: desktop-bilibili-session-integrity, desktop-host-command-serialization.
- No shared contract, schema, migration, lockfile, CI or workflow edits are allowed.

## Outcome and acceptance
1. Revalidate a present SESSDATA cookie on Plan::Keep before reusing the saved link-service session. A confirmed Bilibili -101 / isLogin=false must transition to Clear, clear the service session and marker, and return anonymous. Do not treat an unverified network result as a confirmed negative.
2. Serialize ensure_bilibili_session, save_bilibili_session and bilibili_logout through the same async lock for their complete read/decision/mutation sequences. Add a deterministic concurrency regression proving a save/ensure cannot resurrect a session after logout completes.
3. Make marker persistence atomic and checked. Inject marker-write failure and prove service-session rollback/clear or an equally durable fail-safe that prevents logout from skipping an orphan. Marker existence must not be the sole cleanup truth after a failed write.
4. Preserve cookie secrecy: SESSDATA never appears in argv, stdout, logs, diagnostics or errors. Keep nav tests offline with injected responses.
5. Preserve successful login, anonymous mode, VIP handling and existing UI cache semantics except for a narrowly documented security correction.

## Allowed paths — exactly three
- .claims/issue-1051-session-integrity-r2.md
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/bilibili_session.rs

## Forbidden
All other product/source/test/workflow paths; UI/JS and Python discovery paths; generic downloader/egress paths; contracts/schemas/migrations/manifests/lockfiles/workspace; CI/workflows/registry/selector/watchdog; other ADRs/control docs; credentials/cookies/customer data; live network tests; releases/signing/publishing/deployment; unrelated refactors.

## Required tests and evidence
- Rust unit/regression tests for revoked Plan::Keep, ensure/save/logout serialization, marker write failure/rollback and no-cookie-leak behavior.
- cargo test bilibili in apps/desktop/src-tauri.
- PR Fast and PR Integration on final HEAD/current Main base; Integration must visibly select desktop-editor-subtitles and report skipped tests separately.
- PR Desktop Editor Windows must execute the relevant Rust host tests on Windows. No skipped required assertion counts as PASS.

## Start protocol / phase
This is a Lead-created metadata-only claim, not coder execution. Do not treat ASSIGNED as STARTED or refresh Lease-Heartbeat without Claude-authored durable progress.
ASSIGNED=YES
STARTED=NO
CODED=NO
TESTED=NOT_RUN
INTEGRATED=NO
ACCEPTED=NO
