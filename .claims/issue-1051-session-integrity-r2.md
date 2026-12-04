DUBFLOW_PR_V1
Issue: #1051
Lease-Owner: Claude/issue-1051-session-integrity-r4
Lease-Heartbeat: 2026-12-04T05:43:17Z
Tested-Base-SHA: 8db4197470b9976fd7aaea094d1e9078a51cf5a8
Conflict-Domains: desktop-bilibili-session-integrity,desktop-host-command-serialization
Expected-Paths:
- .claims/issue-1051-session-integrity-r2.md
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/bilibili_session.rs
Required-CI: PR Fast + PR Integration (desktop-editor-subtitles selected) + PR Desktop Editor Windows

This is Claude's sole bounded security task. Hard-Dependencies: none. Soft-Dependencies: none.

Outcome: prevent revoked Bilibili sessions from being reused, prevent save/ensure/logout races from resurrecting a session after logout, and prevent marker-write failure from orphaning an authenticated link-service session.

Acceptance:
1. Revalidate a present cookie on Plan::Keep before reusing the saved link-service session. A confirmed NotLoggedIn / Bilibili -101 / isLogin=false transitions to Clear, removes the saved service session and marker, and returns anonymous. An unverified network result must not be treated as a confirmed negative.
2. ensure_bilibili_session, save_bilibili_session and bilibili_logout use one async serialization guard over the complete read/decision/mutation sequence. Add a deterministic concurrency regression proving save/ensure cannot resurrect a session after logout completes.
3. Marker persistence after service save is atomic and checked. Inject marker-write failure and prove the service session is rolled back/cleared or an equally durable fail-safe prevents an orphan. Marker existence must not be the sole cleanup truth.
4. Never expose SESSDATA in argv, stdout, logs, diagnostics or errors. Tests remain offline with injected nav responses; no live Bilibili calls.
5. Preserve successful login, anonymous mode, VIP result and the 10-minute UI cache semantics except for narrowly documented regression fixes.

Required tests:
- Offline Rust regressions for revoked Plan::Keep, serialization ordering, marker write failure/rollback and cookie secrecy.
- cargo test bilibili in the desktop Tauri host.
- PR Fast on final PR HEAD/current Main base.
- PR Integration visibly selects desktop-editor-subtitles; report selected components and skipped counts separately.
- PR Desktop Editor Windows executes relevant Rust host tests; no required security assertion may be skipped.

Allowed paths only:
- .claims/issue-1051-session-integrity-r2.md
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/bilibili_session.rs

Forbidden: all other source/test/UI/Python/workflow/registry/selector/CI/control-doc paths; contracts, schemas, migrations, manifests, lockfiles, workspace files; downloader/MCP/egress; cookies, credentials, customer data, live Bilibili requests; release, signing, publishing, deployment and unrelated refactors.

Claude is the sole writer for these three paths. Codex remains sole owner of #489 / PR #975; no path overlap exists. The previous #1095 claim-only PR was closed unmerged with its branch preserved. Do not work any other task or open another PR while this lease is active.

Execution gate: wait for post-merge Main PR Fast and PR Integration to complete successfully on base 8db4197470b9976fd7aaea094d1e9078a51cf5a8 before product edits. If either fails, stop and report the exact failure; do not stack implementation on a red Main.

Phase ledger at claim creation:
ASSIGNED=YES
STARTED=NO
CODED=NO
TESTED=NOT_RUN
INTEGRATED=NO
ACCEPTED=NO
BLOCKED_EXTERNAL=NO known Claude execution blocker; if this exact branch cannot be accessed, report the precise runtime/write error.
