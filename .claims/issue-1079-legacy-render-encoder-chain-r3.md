DUBFLOW_PR_V1
Issue: #1079
Lease-Owner: Claude/issue-1079-legacy-render-encoder-chain-r3
Lease-Heartbeat: 2026-12-05T18:35:04Z
Tested-Base-SHA: 7b1aee2afa5a4d2164c0b363a749526bc4cda014
Conflict-Domains: compilation-engine,package-engine,product-engine,shorts-engine,reframe-engine,desktop-editor
Expected-Paths:
- .claims/issue-1079-legacy-render-encoder-chain-r3.md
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
Required-CI: PR Fast + PR Integration (all affected components selected) + PR Desktop Editor Windows

## Sole bounded assignment — Coder 2 / Claude
Implement Issue #1079 only: move compilation, package, product, shorts, reframe and desktop editor export from fixed Media Foundation software encoding to the already-integrated probed H.264 encoder chain.

## Live baseline
- Main, branch base and initial Tested-Base-SHA: 7b1aee2afa5a4d2164c0b363a749526bc4cda014 (Release 1.2.24).
- Hard dependency #1075 is CLOSED/COMPLETED; encoder primitives are already integrated.
- Previous #1159/r2 was closed unmerged as metadata-only/no-progress. Its branch and history are preserved; this r3 is a new branch from current Main. No old-base CI is reusable.
- Codex's separate assignment remains #489 / PR #975; its six-path allowlist does not overlap these paths.
- This is a Lead-created assignment/claim only. Claude implementation has NOT STARTED until a Claude-authored commit or explicit execution checkpoint is observed.

## Acceptance
1. Each affected renderer obtains media.encoders.h264_encoders once per job and encodes through media.encoders.rate_args, with pixel format last. On encode failure, try remaining supported encoders; record the selected encoder in receipt/cache identity.
2. Part-based jobs keep one selected encoder for every part so stream-copy joins remain compatible. Never mix encoders across parts in one joined output.
3. apps/desktop/src-tauri/src/gpu.rs mirrors the supported chain, capability checks, profile/rate arguments and safe fallback already established by #1075.
4. Review bitrate separately for each renderer; previews remain small. Preserve output contracts and avoid unrelated quality changes.
5. Add deterministic tests for all five renderer modules and Rust editor-export selection/arguments/fallback. Assert one probe per job, fallback, stable encoder across parts, receipt/cache identity and pixel-format argument ordering.
6. Required CI on final PR HEAD/current Main: PR Fast; PR Integration must visibly select every affected component; PR Desktop Editor Windows must pass Windows editor and Linux desktop jobs. Report selected components and skipped counts separately; skipped tests are not passes.
7. No release, signing, upload, publish, customer media or external spending.

## Allowed paths — exactly these
- .claims/issue-1079-legacy-render-encoder-chain-r3.md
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
All other source/tests/docs; engine/dubflow/media/encoders.py and shared encoder contracts; manifests/lockfiles; CI workflows/component registry/watchdog; desktop files other than gpu.rs; downloader/egress; documentary/MCP; schema/migrations; release metadata/signing/publishing; media/model assets; credentials/customer data; unrelated refactors. If a required test belongs outside the exact test paths above, stop and request serialized path authorization before editing.

## Phase ledger
ASSIGNED=YES (Lead-created current-Main Draft lease)
STARTED=NO (Claude execution not yet evidenced)
CODED=NO
TESTED=NOT_RUN
INTEGRATED=NO
ACCEPTED=NO
