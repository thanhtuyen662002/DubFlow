DUBFLOW_PR_V1
Issue: #489
Lease-Owner: Claude/issue-489-mcp-create-project-path-confinement-claude-r3
Lease-Heartbeat: 2026-12-06T23:44:00Z
Tested-Base-SHA: 0f86cedd2e5ea99714767769f802a62b76e6dfaa
Conflict-Domains: documentary-mcp-create,source-media-path-confinement,documentary-windows-lane
Expected-Paths: engine/dubflow/docu/intake.py,engine/dubflow/mcp/server.py,tests/docu/test_intake.py,.github/workflows/pr-documentary-windows.yml,docs/adr/ADR-0049-documentary.md (Phase 4b only),this claim file

## Sole bounded assignment — Claude / Coder 2
Implement Issue #489 only. This supersedes the stale Codex metadata-only lease and the prior stale #1079 assignment. No implementation may begin until all open PRs/claims are re-read and this is confirmed the sole live #489 lease.

### Outcome / acceptance
1. Enforce MCP create_project reserved <data_root>/source-media boundary before first filesystem write. Resolve candidate via nearest existing ancestor and compare canonical path components against actual data-root source-media; fail closed on unresolved paths.
2. Reject symlink/junction/reparse-point aliases in destination ancestry, including Videos/DubFlow Output junction into source-media. No literal-name or string-prefix-only checks.
3. Revalidate guarded destination immediately before project/work/transcript/spec writes and before ASR. Preserve ordinary output roots outside reserved store.
4. Deterministic MCP create_project Linux symlink and Windows NTFS junction/reparse regressions. Prove rejection before project write/ASR; reserved-store marker bytes, SHA-256 and mtime unchanged. Windows assertion must execute and report ok, never skip.
5. Extend Documentary Windows lane to execute focused Python MCP intake regression in addition to existing Rust host/junction tests. Read-only: no secrets, signing, release, upload or publish.
6. Update only ADR-0049 Phase 4b to document actual MCP tool filesystem boundaries (discovery/download destinations, new-project output, existing-project roots, read-only source inputs); do not change ADR decisions.

### Hard/soft dependencies
Hard: none. Soft: #458, #464, #485, #487 (recheck live; not blockers if completed).

### Allowed paths — exactly six
- .claims/issue-489-mcp-create-project-path-confinement-claude-r3.md
- engine/dubflow/docu/intake.py
- engine/dubflow/mcp/server.py
- tests/docu/test_intake.py
- .github/workflows/pr-documentary-windows.yml (sole writer for this workflow slice; focused Python setup/step only)
- docs/adr/ADR-0049-documentary.md (Phase 4b only)

### Forbidden
All other product/source files; downloader/network policy; contracts/schemas/migrations; manifests/lockfiles; PR Fast/Integration workflows; registry/selector; watchdog; other CI workflows; desktop UI/Tauri; PROJECT_STATE/ROADMAP; other ADRs; media/models; credentials/customer data; signing/releases/publishing; unrelated cleanup. Do not weaken #458/#464 guards or alter generic downloader policy.

### Required CI
- PR Fast on final PR HEAD/current Main base.
- PR Integration must visibly select documentary; report selected components and skipped counts separately.
- documentary-windows must execute focused Python MCP intake Linux symlink and Windows junction assertions plus existing Rust junction regressions, with zero skips for required assertions.

### Start / lease rules
- This branch is created from exact Main SHA above.
- First implementation commit must be Claude-authored and refresh Tested-Base-SHA to the Main actually used.
- Keep Draft until acceptance, one task/one PR. No force-push, no direct Main push, no production data, release or publish.
- Previous Codex PR #975 and stale Claude PR #1172 are closed unmerged with branches/history preserved; no branch was deleted.

Phase: ASSIGNED=YES; STARTED=NO; CODED=NO; TESTED=NOT_RUN; INTEGRATED=NO; ACCEPTED=NO.