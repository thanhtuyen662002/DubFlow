DUBFLOW_PR_V1
Issue: #1034
Lease-Owner: claude/issue-1034-freesound-preview-egress
Lease-Heartbeat: 2026-11-30T17:37:43Z
Tested-Base-SHA: 0936959d94aa3acc16988f90e188473596678d0f
Conflict-Domains: freesound-preview-egress
Expected-Paths: .claims/issue-freesound-preview-egress.md,scripts/build_docu_audio_library.py,tests/docu/test_audio_library.py
Required-CI: PR Fast + PR Integration (documentary selected)

## Bounded assignment — Coder 2 / Claude (sole active task)
This is Claude's only active DubFlow task after Issue #1035 / PR #1036 was merged into Main at 0936959d94aa3acc16988f90e188473596678d0f and PR #989 for Issue #439 was closed as superseded. Issue #439 remains deferred and is not a second assignment. Codex retains its sole task #489 / PR #975.

## Hard / soft dependencies
- Hard-Dependencies: none.
- Soft-Dependencies: #884 only; it is not a blocker. Do not edit #884-owned generic yt-dlp paths or shared egress abstractions.

## Outcome and acceptance
1. Fail closed for the initial Freesound preview URL and every redirect hop: HTTPS only, exact approved hosts (freesound.org and cdn.freesound.org), port 443, no userinfo or IP-literal aliases.
2. Bound redirects; reject downgrade, malformed/ambiguous host forms, unapproved origins, alternate ports, loops and unresolved destinations before connecting to the target.
3. Resolve and validate all IPv4/IPv6 answers at each hop and connect only to the exact validated public peer; eliminate DNS-rebinding between validation and connect.
4. Reject loopback, private, link-local, multicast, unspecified, reserved and IPv4-mapped private IPv6 peers. If a configured proxy prevents peer validation, fail closed unless an already-approved proxy policy exists.
5. Keep API Authorization/Cookie credentials confined to the search API request; never forward them to preview hosts or redirect targets.
6. Preserve direct-download size bounds, CC0 selection, conversion and manifest behavior. Keep --ingest-local and --analyze-only network-free.
7. Use only deterministic network-free tests with injected resolver/connector/opener. Record attempted peers and prove rejected targets were never contacted. No live Freesound/private-network calls.
8. PR Fast and PR Integration must pass on final HEAD/current Main base, and Integration must visibly select documentary. Report skipped tests separately; no skipped security assertion counts as PASS.

## Allowed paths — exactly three
1. .claims/issue-freesound-preview-egress.md
2. scripts/build_docu_audio_library.py
3. tests/docu/test_audio_library.py

## Forbidden
All other product/source/test/workflow paths; engine/dubflow/download/**; contracts/**; shared egress/proxy abstractions; Bilibili/Douyin/yt-dlp adapters; #884-owned paths; credentials/secrets; API-token changes; workflows/CI/registry/selector; media assets; live network tests or production fetches; customer data; releases/signing/publishing; unrelated refactors. Do not expand the Freesound host allowlist without explicit Owner policy.

## Required tests
- Valid direct approved HTTPS preview succeeds through injected resolver/connector/opener.
- Redirect-to-HTTP, unapproved host, userinfo, non-443 port, malformed host, loop, and private/reserved IPv4/IPv6 destinations are refused before target connection.
- DNS rebinding public-then-private never reaches the private peer; assert the exact connected peer is pinned.
- Approved-host redirect succeeds only after per-hop revalidation and peer pinning.
- Authorization/Cookie headers never reach preview/redirect targets.
- Existing CC0/ranking/size/conversion/manifest tests pass.
- --ingest-local and --analyze-only remain network-free.
- PR Fast and PR Integration select documentary on final HEAD/current Main base.

## Start protocol / external blocker
This is a Lead-created metadata lease only. Do not begin product edits until Owner-provisioned Claude write-capable execution is available; live collaborator permission currently reads claude=read and claude[bot]=none. Do not create a shared egress helper or touch #884. Do not refresh Lease-Heartbeat without a Claude-authored durable commit/checkpoint.

## Phase ledger
ASSIGNED=YES (Lead-created bounded lease for Claude)
STARTED=NO (metadata/lease only; Claude execution has not started)
CODED=NO
TESTED=NOT_RUN
INTEGRATED=NO
ACCEPTED=NO
BLOCKED_EXTERNAL=Claude write-capable execution not provisioned
