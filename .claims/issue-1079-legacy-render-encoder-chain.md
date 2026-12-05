DUBFLOW_PR_V1
Issue: #1079
Lease-Owner: Claude/issue-1079-legacy-render-encoder-chain
Lease-Heartbeat: 2026-12-05T06:37:24Z
Tested-Base-SHA: 4939f21f0bf6fbc5518c4f068fc95cb5715d111e
Conflict-Domains: compilation-engine,package-engine,product-engine,shorts-engine,reframe-engine,desktop-editor
Expected-Paths:
- .claims/issue-1079-legacy-render-encoder-chain.md
- engine/dubflow/compilation/render.py
- engine/dubflow/package/render.py
- engine/dubflow/product/render.py
- engine/dubflow/shorts/render.py
- engine/dubflow/reframe/render.py
- apps/desktop/src-tauri/src/gpu.rs
- tests/compilation/**
- tests/production/** (only tests for compilation/package/product/shorts/reframe renderers; no unrelated suites)
- apps/desktop/src-tauri/src/gpu.rs (editor export implementation; sole writer in this task)

## Bounded assignment — Coder 2 / Claude (sole active task)
Implement Issue #1079 only: move legacy product/compilation/package/shorts/reframe renders and desktop editor export onto the already-integrated probed H.264 encoder chain.

## Dependencies
- Hard dependency #1075 is CLOSED/COMPLETED and merged before this branch.
- No other hard dependencies. Re-read current Main and open PRs before each material change.
- Codex owns only #489; its six documentary/source-media paths do not overlap this task.

## Acceptance
1. Each of compilation, package, product, shorts and reframe asks `media.encoders.h264_encoders` once per job and encodes with `rate_args`, placing pixel format last. Failed encodes fall through the remaining supported chain; receipts/cache keys record the selected encoder.
2. Part-based renders use one encoder consistently across all parts so stream-copy joins remain valid. No mixed-codec part joins.
3. Desktop editor export in `gpu.rs` mirrors the supported encoder order, capability checks and argument/profile behavior already established by #1075.
4. Review bitrates per render; keep preview bitrates small and preserve the existing output contracts/quality settings unless a measured reason requires adjustment.
5. Add deterministic tests for each affected render module and Rust tests for editor encoder selection/arguments/fallback. Tests must assert one probe per job, fallback behavior, stable encoder across parts, receipt/cache identity and pixel-format argument ordering.
6. Required CI on final PR HEAD and current Main base: PR Fast, PR Integration visibly selecting all affected components, and PR Desktop Editor Windows (Windows editor plus Linux desktop checks). Report selected components and skipped counts separately; SKIPPED is not PASS.
7. No release, signing, upload, publish, customer media or external spending.

## Allowed paths — exactly these
- .claims/issue-1079-legacy-render-encoder-chain.md
- engine/dubflow/compilation/render.py
- engine/dubflow/package/render.py
- engine/dubflow/product/render.py
- engine/dubflow/shorts/render.py
- engine/dubflow/reframe/render.py
- apps/desktop/src-tauri/src/gpu.rs
- tests/compilation/test_render.py
- tests/package/test_render.py
- tests/product/test_render.py
- tests/shorts/test_render.py
- tests/reframe/test_render.py

## Forbidden
All other source/tests/docs; media/encoders.py and shared encoder contracts (already owned/integrated by #1075); manifests/lockfiles; CI workflows/component registry/watchdog; desktop files other than gpu.rs; source adapters/downloader/egress; documentary/MCP; schema/migrations; release metadata/signing/publishing; media/model assets; credentials/customer data; unrelated refactors. Do not edit tests outside `tests/compilation/**` and the named renderer-specific tests under `tests/production/**`; if a suitable existing test module is elsewhere, report the exact path and request a serialized allowlist update before editing.

## Branch and claim
Branch: agent/issue-1079-legacy-render-encoder-chain
Base/Tested-Base: 4939f21f0bf6fbc5518c4f068fc95cb5715d111e
Open one Draft PR immediately with this claim. Do not start material edits until the open PR inventory and claims are re-read and this remains the earliest valid claim.

## Phase ledger
ASSIGNED=YES (Lead-created bounded assignment and branch/claim)
STARTED=NO (metadata-only; Claude execution not yet evidenced)
CODED=NO
TESTED=NOT_RUN
INTEGRATED=NO
ACCEPTED=NO
