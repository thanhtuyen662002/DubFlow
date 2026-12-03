DUBFLOW_PR_V1
Issue: #1034
Lease-Owner: claude/issue-1034-freesound-preview-egress-r2
Lease-Heartbeat: 2026-12-03T08:52:25Z
Tested-Base-SHA: 70b890a593cb0e8376007dd42034146dfe12aca6
Conflict-Domains: freesound-preview-egress
Expected-Paths:
- .claims/issue-freesound-preview-egress.md
- scripts/build_docu_audio_library.py
- tests/docu/test_audio_library.py
Required-CI: PR Fast + PR Integration (documentary selected)

## Bounded assignment — existing Coder 2 / Claude
Sole active task: close the opt-in Freesound preview redirect/connected-peer SSRF gap in Issue #1034. This fresh claim replaces the closed claim-only PR #1037; it does not reuse that PR's stale evidence or branch.

## Dependencies
Hard-Dependencies: none.
Soft-Dependencies: #884 only; it is not a blocker and its generic yt-dlp/shared-egress paths are forbidden.

## Acceptance
- Validate HTTPS, exact approved hosts (freesound.org and cdn.freesound.org), port 443, no userinfo and no IP-literal aliases on the initial URL and every redirect hop.
- Bound redirect count; reject downgrade, malformed/ambiguous host forms, unapproved origins, alternate ports, loops and unresolved destinations before connecting.
- Resolve and validate all IPv4/IPv6 answers per hop and connect only to the exact validated public peer; prevent DNS-rebinding between validation and connect.
- Reject loopback, private, link-local, multicast, unspecified, reserved and IPv4-mapped private IPv6 peers. Fail closed if configured proxy prevents peer verification.
- Keep API Authorization/Cookie credentials confined to search API; never forward to preview or redirect targets.
- Preserve size bounds, CC0 selection, conversion, manifest behavior, and network-free --ingest-local / --analyze-only.
- Deterministic offline tests inject resolver/connector/opener and record attempted peers. Prove rejected targets are never contacted. No live Freesound/private-network requests.

## Allowed paths — exactly three
- .claims/issue-freesound-preview-egress.md
- scripts/build_docu_audio_library.py
- tests/docu/test_audio_library.py

## Forbidden
Generic egress/proxy helpers, engine/dubflow/download/**, #884-owned paths, contracts, workflows/CI/registry/selector, credentials/secrets, live network tests, customer data, media, release/signing/publish and unrelated files. Do not expand host allowlist without Owner approval.

## Required CI
PR Fast and PR Integration on final HEAD/current Main base. Integration must visibly select documentary. Report selected components and skipped counts separately; no skipped security assertion is a pass.

## Phase ledger at claim creation
ASSIGNED=YES (Lead-created Draft lease for Claude)
STARTED=NO (metadata only; no Claude execution is inferred)
CODED=NO
TESTED=NOT_RUN
INTEGRATED=NO
ACCEPTED=NO
BLOCKED_EXTERNAL=No known issue-specific blocker; if the authorized Claude route cannot access this branch, report the exact runtime error without opening another task/PR.

## Phase ledger — Claude, 2026-12-03
STARTED=YES (branch synchronized by merging main 70b890a5; no force-push or reset)
CODED=YES (scripts/build_docu_audio_library.py: per-hop URL validation, manual bounded redirects with loop detection, resolve-once public-answer check, pinned connect with connected-peer check, proxy fail-closed, credential-free preview requests, no-redirect/no-cookie search opener)
TESTED=LOCAL_PASS (tests/docu offline; injected resolver/connector/proxy lookups record every attempted peer)
INTEGRATED=NO
ACCEPTED=NO
