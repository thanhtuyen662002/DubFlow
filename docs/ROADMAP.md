# DubFlow Foundation Roadmap

## Current phase
The live Project State remains `production_qualified_cpu_b1`; first user-value gate #56 and baseline-dubbing gate #45 are unchanged. Main is green/protected. GitHub Issues and PRs remain the authoritative live work graph.

**Live snapshot, observed 2026-12-01 18:37 ICT at Main `d657e57d8c345e1e7db7b5644bd5acc2376ac00b` (parent `be22147f42b929e19bf646bb54600d58d60c099f`).** Re-check GitHub before acting on this snapshot.

- Main ruleset `protect-main-dubflow` (#24152712) is ACTIVE, strict PR-only, no bypass actors; deletion/non-fast-forward are prohibited; required context is `governance`; required approval count is 0 and extra approval for unattributed changes is enabled.
- Exact-Main check-runs on `d657e57d...`: governance #46635996026 SUCCESS and Integration #46635996136 SUCCESS. There is no Watchdog check-run on this SHA. The latest Watchdog comment predates this Main and is not current-Main evidence.
- Main Integration #46635996136 used `BASE_SHA=be22147f...` and selected `tts`, `production-b2-dubbing` and `desktop-editor-subtitles` (3 components). It did not select `documentary` and is not full-registry 61/61 evidence. Logs include skipped tests and `VOICE_MANIFEST_UNAVAILABLE`; do not present these as real voice-generation proof.
- PR #1043 / Issue #1042 merged at `d657e57d...` from source HEAD `dfc786b0...` and tested base `be22147f...`. PR Fast #46634146625, PR Integration #46634146312 and PR Desktop Editor Windows #46634146719 succeeded. Integration selected the three components above. Windows reported 324 host tests passed / 2 ignored and 28 source-rule tests passed, including 6 real junction assertions with none skipped. This is pre-merge PR evidence, not current-Main Windows Release/Soak or documentary qualification.
- PR #1041 / Issue #1040 merged at `be22147f...` from base `8c073f09...`; PR #1039 / Issue #1038 merged at `8c073f09...` from base `0936959d...`.
- No current-Main 61/61 full-registry, documentary-selected Integration, documentary-windows Python/MCP junction, Windows Release/Soak or real-media Desktop/Tauri qualification is evidenced. Last full-registry evidence remains 59/59 on source SHA `713bd236...` (run #41780693790; the registry at that SHA had 59 entries), historical. Windows Release/Soak run #45017439019 used source SHA `f2e67098...`; its Release/Soak job ran 89 tests with 1 skipped, while the separate Windows source-session job had 65 Rust tests passed / 2 ignored and 12 native-egress assertions skipped because curl_cffi / pinned yt-dlp were unavailable. Both jobs are historical, not current-Main qualification.
- Live OPEN/DRAFT PRs are exactly #975 and #1037:
  - **#975 / Codex / Issue #489**: branch `agent/issue-489-mcp-create-project-path-confinement-r2`, HEAD `8891f41e...`, PR base/Tested-Base `f2e67098...`; compare is 2 ahead / 62 behind current Main. Full diff is only the 56-line Lead-created claim; no Codex product implementation. Heartbeat `2026-11-25T19:35:11Z`; reviews/threads 0/0; old PR Fast/Integration evidence is on an obsolete base; no documentary-windows run exists for this HEAD. Collaborator permission `codex=read`, `chatgpt-codex-connector[bot]=none`. Phase: ASSIGNED=YES; coder STARTED=NO; CODED=NO; TESTED=NOT_RUN; INTEGRATED=NO; ACCEPTED=NO; BLOCKED_EXTERNAL=Owner-provisioned Codex Cloud Environment/write-capable execution.
  - **#1037 / Claude / Issue #1034**: branch `agent/issue-1034-freesound-preview-egress`, HEAD `77b2257c...`, PR base/Tested-Base `0936959d...`; compare is 1 ahead / 3 behind current Main. Full diff is only the 55-line Lead-created claim; no #1034 product implementation. Heartbeat `2026-11-30T17:37:43Z`; reviews/threads 0/0; old Fast/Integration evidence is on an obsolete base. Collaborator permission `claude=read`, `claude[bot]=none`. However PR #1043 records Lease-Owner Claude and Claude Opus 5.5 co-authorship, so the prior claim that Claude execution is wholly unavailable is no longer reliable. Phase on #1034: ASSIGNED=YES; STARTED=NO; CODED=NO; TESTED=NOT_RUN; INTEGRATED=NO; ACCEPTED=NO; request Claude to resume the existing PR or report the exact remaining blocker.
- Current-Main source review confirms #489 still has only a lexical `source-media` ancestor-name check in `engine/dubflow/docu/intake.py`; MCP `create_project` does not pass the actual data root, and `tests/docu/test_intake.py` has no symlink/junction regression. This is a potential source-store integrity/data-loss risk; no exploit or incident is claimed.
- Current-Main source review confirms #1034 still uses default `urllib.request.urlopen` after initial URL host validation; no per-hop redirect validation or connected-peer pinning exists. `tests/docu/test_audio_library.py` has no redirect/DNS-rebinding/private-peer regression. This is a potential local-client SSRF/public-egress bypass; no exploit or token leak is claimed.
- #1044 is OPEN and unassigned: owner request for per-project/channel settings profiles and full MCP settings access. It needs a separate ADR-0061 and explicit ownership for the profile store, queue/job profile binding, desktop settings and MCP tools. Do not assign it as a second task while the two security leaves remain active.
- #439 remains OPEN/reopened but DEFERRED / NOT_ACTIVE / NOT_ACCEPTED, with no lease; PRs #973/#989 are CLOSED/unmerged. Its hard dependencies (#414/#418/#420/#422/#426) are CLOSED/COMPLETED, but current-Main real-media desktop evidence is still unavailable; it does not reopen or accept #175.
- #175, #291 and #323 are CLOSED/NOT_PLANNED (not accepted as final production qualification); #382 is CLOSED/COMPLETED. #818 remains OPEN but deferred while Codex owns #489. #884 remains OPEN as a soft dependency only for #1034; do not edit its generic yt-dlp paths from the Freesound leaf. #490 and #458/#464/#485/#487 are CLOSED/COMPLETED.
- Residual architecture note: ADR-0008 describes supervisor-owned project DB/artifact/temp locking. #384 delivered a narrower per-work-folder lease (`work_lease.rs`); reframe/package/shorts still spawn Python workers from the desktop host. This remains a scope gap, not a confirmed data-loss incident.

Capability tiers, promotion gates, and fallback semantics are defined in [`docs/CAPABILITY_LADDER.md`](CAPABILITY_LADDER.md). This roadmap keeps delivery gates and dependency order; GitHub Issues remain the authoritative live work graph.

## Foundation Epic
- #2 — Foundation: resumable one-click vertical slice. Tracking only; do not claim directly.

## Immediate parallel lanes
The following may begin concurrently **only inside the narrow ownership map in `docs/PARALLEL_EXECUTION.md`**:

- #3 — Canonical media timeline contract.
- #4 — Supervisor ↔ Python worker protocol.
- #6 — Desktop shell and queue UX against mocks.
- #7 — Source adapter contract and deterministic downloader fixtures.
- #8 — Media fixture and golden benchmark harness.
- #9 — Model/runtime/license manifest and one-click eligibility rules.
- #10 — Stable fast and selective integration CI lanes.
- #17 — Artifact DAG provenance and selective invalidation.
- #18 — Project ownership locks / multi-instance recovery.
- #19 — Untrusted input/path/archive/media security boundary.
- #20 — Fair batch resource scheduler and rolling disk guard.
- #21 — Model/runtime retention graph and safe GC.
- #22 — QC provenance and confidence calibration.

These Issues are not all allowed to edit their broad roots at once. Their namespace ownership is explicitly split in `docs/PARALLEL_EXECUTION.md`.

## Durable job state
- #5 — Durable job state and crash-resume skeleton.

#5 has a **soft integration dependency** on #4. It may implement against the fake/mock worker boundary and reconcile before final integration.

## First hard integration gate
- #14 — First resumable local-file passthrough vertical slice.

Hard dependencies:
1. #3 canonical timeline accepted/merged;
2. #4 worker protocol accepted/merged;
3. #5 durable state/recovery accepted/merged.

#6 is not a hard dependency for #14; backend proof may use a minimal harness. This prevents desktop UX from becoming a backend critical-path blocker.

## Resilience lane
- #15 — GitHub lease and stuck-CI watchdog.
- #24 — Parallel path ownership / hidden contention elimination.

The watchdog is never a universal required check or product dependency.

## Administrative control
- #11 — Protect main with PR + required status checks.

Completed. The ruleset `protect-main-dubflow` (id 24152712) is active, PR-only and strict, with required check `governance` and no bypass actors (observed 2026-11-04).

## Hard dependency graph

```text
#3 ─┐
#4 ─┼──> #14 first local-file slice
#5 ─┘

#5  soft-consumes #4 mock before final integration
#17 integrates later with #3/#5
#18 integrates later with #5
#19 integrates later with #7/#9
#20 integrates later with #5
#21 integrates later with #9/#5
#22 integrates later with #8/#17
#15 aligns with #10 conventions
```

There is no hard dependency cycle.

## Hidden contention graph

The dangerous graph is path ownership, not only Issue dependency.

High-contention roots are split:

```text
contracts/
  timeline/   -> #3
  worker/     -> #4
  source/     -> #7
  artifacts/  -> #17
  qc/         -> #22

crates/job-supervisor/
  protocol/      -> #4
  state/         -> #5
  invalidation/  -> #17
  locking/       -> #18
  scheduler/     -> #20
  resources/     -> #20
  model_refs/    -> #21

.github/workflows/
  core CI lanes  -> #10
  watchdog       -> #15
```

Shared root exports, lockfiles, migrations and required check names are short serialized coordination points.

## Merge ordering rule
Two green PRs sharing a conflict domain are not independently merge-safe forever.

For shared-domain PRs:
1. merge the owner/earlier contract PR;
2. update the second PR to current main;
3. rerun current-head/merge-compatibility checks;
4. merge only after fresh green evidence.

## Rules for future decomposition
- Epics are never implementation leases.
- Add hard dependency edges only when mocks/interfaces cannot preserve progress.
- Narrow namespaces before declaring tasks independent.
- Every critical-path Issue must include recovery/decomposition.
- A stale worker blocks only its leaf/owned namespace.
- Live Douyin/Bilibili availability, GPU runners, CapCut direct draft, release signing and watchdog availability never become universal product/PR dependencies.


## Staged user-value delivery

The first useful localization result is intentionally split from dubbing so TTS/audio work cannot hold Vietsub hostage.

### #56 — Slice B1 Vietsub-only
Hard dependencies:
- #14 foundation local-file/resume;
- #39 baseline ASR;
- #40 baseline local translation;
- #42 subtitle compositor;
- #44 export/render in subtitle-only mode.

Produces a usable MP4 + SRT/ASS/editable pack while preserving original audio. It does not wait for TTS, audio mixing, speaker intelligence, OCR cleanup, live-source adapters, GPU or CapCut direct draft.

### #45 — Slice B baseline dubbing
Hard dependencies after this decomposition:
- #56 proven Vietsub path;
- #41 baseline single-voice TTS;
- #43 baseline source-audio ducking/dub mix.

If TTS/mix fails, the job degrades to the already-valid #56 Vietsub output rather than failing the whole localization result.

The capability ladder treats #56 as the first useful localization slice and #45 as its optional dubbing upgrade. Speaker clustering, arbitrary-orientation subtitle intelligence, visual identity, source separation, inpainting, CapCut direct drafts, source acquisition and installer/update work remain additive lanes with their own merge, promotion and release evidence.

This staged path is a progress invariant: future work must not re-collapse #56 and #45 into one all-or-nothing mega-gate without an ADR explaining why.


## Gate-driven claim order

Autonomous workers should derive claim priority from machine-readable Issue dependencies rather than treating this roadmap as a static queue.

Current intended delivery order:
1. prove the foundation integration gate;
2. unlock the Vietsub-only first user-value gate;
3. upgrade the proven path to baseline dubbing;
4. add source acquisition, installer/update, advanced subtitle/speaker quality and CapCut capabilities in parallel according to their own gates;
5. qualify release with soak/chaos evidence.

For each gate, workers should claim only READY root hard-dependencies not already protected by a valid Draft PR lease. Soft dependencies are compatibility relationships, not reasons to wait.

This keeps roadmap text descriptive while GitHub Issues remain the authoritative live dependency graph.
