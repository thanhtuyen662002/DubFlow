DUBFLOW_PR_V1
Issue: #1051
Lease-Owner: claude/issue-1051-session-integrity-r3
Lease-Heartbeat: 2026-12-03T16:39:00+07:00
Tested-Base-SHA: 83da9b82c2aa00a42a2e90756c062bf9252d3f3e
Conflict-Domains: desktop-bilibili-session-integrity,desktop-host-command-serialization
Expected-Paths: .claims/issue-1051-session-integrity-r3.md,apps/desktop/src-tauri/src/main.rs,apps/desktop/src-tauri/src/bilibili_session.rs
Required-CI: PR Fast + PR Integration (desktop-editor-subtitles selected) + PR Desktop Editor Windows

## Bounded assignment — Claude (sole active task)
Close the three remaining Bilibili session-integrity gaps in Issue #1051. This is one leaf task; do not work on #439, #818, #1034 or any other task concurrently.

## Hard / soft dependencies
Hard-Dependencies: none
Soft-Dependencies: none

## Acceptance
1. Revalidate a present saved cookie on Plan::Keep before reusing the saved link-service session. Confirmed Bilibili -101 / isLogin=false transitions to Clear, removes the saved service session and marker, and returns anonymous. Unverified network failure must not be treated as a confirmed negative.
2. Serialize ensure_bilibili_session, save_bilibili_session and bilibili_logout across their complete read/decision/mutation sequences using the same async guard. Add a deterministic concurrency regression proving save/ensure cannot resurrect a session after logout completes.
3. Make marker persistence atomic and checked. Inject marker-write failure and prove the service session is rolled back/cleared, or an equivalent fail-safe prevents an orphaned authenticated session.
4. Never expose SESSDATA in argv, stdout, logs, diagnostics or errors. Tests remain offline with injected nav responses.
5. Preserve ordinary successful login, anonymous mode, VIP result and existing cache semantics unless a narrowly documented regression requires a change.

## Allowed paths — exactly three product paths plus this claim
- .claims/issue-1051-session-integrity-r3.md
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/bilibili_session.rs

## Forbidden
All other source/test/UI/workflow paths; Python discovery; downloader/egress/MCP; contracts, schemas, migrations, manifests, lockfiles, CI/registry/selector/watchdog; customer cookies/data; live Bilibili calls; releases, signing, publishing, deployment and unrelated refactors.

## Required tests
- Offline Rust regressions for revoked Plan::Keep, serialized ensure/save/logout ordering, marker write failure/rollback and cookie secrecy.
- cargo test bilibili in the Tauri host.
- PR Fast on final HEAD/current Main base.
- PR Integration visibly selects desktop-editor-subtitles; report selected components and skipped counts separately.
- PR Desktop Editor Windows executes the relevant host tests; no skipped required security assertion counts as PASS.

## Start protocol
This is a Lead-created metadata-only Draft claim. Do not mark STARTED/CODED/TESTED until Claude makes a durable coder-authored commit and supplies exact test evidence. Do not refresh the heartbeat without durable progress. If execution cannot write the branch, report the exact runtime/authorization failure on this PR.

## Phase ledger
ASSIGNED=YES
STARTED=NO
CODED=NO
TESTED=NOT_RUN
INTEGRATED=NO
ACCEPTED=NO
