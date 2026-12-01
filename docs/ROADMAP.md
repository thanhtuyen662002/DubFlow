# DubFlow Foundation Roadmap

## Current phase
The live Project State remains `production_qualified_cpu_b1`; first user-value gate #56 and baseline-dubbing gate #45 are unchanged. Main is green/protected. GitHub Issues and PRs remain the authoritative live work graph.

**Live snapshot, observed 2026-12-01 15:44 ICT at Main `0936959d94aa3acc16988f90e188473596678d0f`.** Re-check GitHub before acting on this snapshot.

- Main ruleset `protect-main-dubflow` (#24152712) is ACTIVE, strict PR-only, no bypass actors; deletion/non-fast-forward are prohibited; required context is `governance`; required approval count is 0 and extra approval for unattributed changes is enabled.
- Exact-Main check-runs on `0936959d...`: governance / PR Fast #46470288278 SUCCESS, integration / PR Integration #46470288489 SUCCESS, watchdog #46516485992 SUCCESS. Only `governance` is the ruleset-required context; Integration and Watchdog are additionally observed.
- Main Integration #46470288489 used `BASE_SHA=2bbf98336af38fa3ea57825c3964a64094678f24` and selected only `desktop-editor-subtitles` (1/61). It passed 41 selector/control tests, desktop npm tests/build, 18 subtitle-render tests, 188 Worker tests (6 skipped) and 62 TTS tests (2 skipped); it emitted `VOICE_MANIFEST_UNAVAILABLE`. This is not full-registry or real voice-generation evidence.
- No current-Main 61/61 full-registry, documentary-selected Integration, documentary-windows Python/MCP junction, Windows Release/Soak, or real-media Desktop/Tauri qualification is evidenced.
- Last full-registry evidence remains 59/59 on source SHA `713bd2365db313f0f4ffb662e2190e5c6a5b2394` (run #41780693790 / #250 / PR #470), historical and not current Main.
- Windows Release/Soak run #45017439019 completed with 89 tests and 1 skipped, but its `head_sha` is `f2e67098af3422f1865f3554de8029f2555b1914`, not current Main 093. The Windows source-session job on that same f2 SHA ran 65 tests with 12 skipped. Both are historical after Main advanced and must not be called current-Main qualification.
- Live OPEN/DRAFT PRs are exactly #975 and #1037:
  - **#975 / Codex / Issue #489**: branch `agent/issue-489-mcp-create-project-path-confinement-r2`, HEAD `8891f41ed9d9f10386865afdaaecf48a2edbf9df`, PR base and Tested-Base `f2e67098af3422f1865f3554de8029f2555b1914`; compare is diverged 2 ahead / 59 behind and GitHub reports `mergeable_state=behind`. Full diff is only the 56-line Lead-created claim; both commits are Owner-authored, with no Codex product implementation. PR Fast #46001595398 and Integration #46001595318 succeeded on the old f2 base; Integration ran 41 control tests then selected no component. No documentary-windows run exists for this HEAD. Reviews/threads 0/0. Claim heartbeat `2026-11-25T19:35:11Z`; collaborator permission `codex=read`, `chatgpt-codex-connector[bot]=none`. Phase: ASSIGNED=YES; coder STARTED=NO; CODED=NO; TESTED=NOT_RUN; INTEGRATED=NO; ACCEPTED=NO; BLOCKED_EXTERNAL=Owner-provisioned Codex Cloud Environment/write-capable execution.
  - **#1037 / Claude / Issue #1034**: branch `agent/issue-1034-freesound-preview-egress`, HEAD `77b2257c50fb8f2a42c34fdb656b52fe81140fe2`, PR base and Tested-Base both current Main `0936959d...`; GitHub reports `mergeable_state=clean`, but it remains Draft. Full diff is only the 55-line Lead-created claim; the sole commit is Owner-authored, with no Claude product implementation. PR Fast #46476410335 and Integration #46476410428 succeeded on exact base; Integration ran 41 control tests then selected no component, so documentary was not executed. Reviews/threads 0/0. Claim heartbeat `2026-11-30T17:37:43Z`; collaborator permission `claude=read`, `claude[bot]=none`. Phase: ASSIGNED=YES; coder STARTED=NO; CODED=NO; TESTED=NOT_RUN; INTEGRATED=NO; ACCEPTED=NO; BLOCKED_EXTERNAL=Owner-provisioned Claude write-capable execution.
- Latest Watchdog #46516485992 is SUCCESS but reports STALE_HEARTBEAT for #975 and #1037 and STALE_BASE for #975. Do not refresh either heartbeat without coder-authored durable progress. The Issue #974 body still contains an older warning about closed PR #973; use the latest watchdog job output, not that stale body snapshot.
- #439 remains OPEN/reopened but DEFERRED / NOT_ACTIVE / NOT_ACCEPTED, with no current lease. PRs #973 and #989 are CLOSED/unmerged. Its five hard dependencies (#414/#418/#420/#422/#426) are CLOSED/COMPLETED, but the authorized same-host Windows build/source prerequisites and real-media GUI evidence remain unavailable. This leaf does not reopen or accept #175.
- #175, #291 and #323 are CLOSED/NOT_PLANNED (not accepted as final production qualification); #382 is CLOSED/COMPLETED. #818 remains OPEN but deferred/not active while Codex owns #489.
- #884 remains OPEN as the peer-binding/public-egress follow-up and is only a soft dependency of #1034; do not edit its generic yt-dlp paths from the Freesound leaf. #490 is CLOSED/COMPLETED. #458/#464/#485/#487 are CLOSED/COMPLETED.
- #1035 is CLOSED/COMPLETED; PR #1036 merged at current Main SHA `0936959d94aa3acc16988f90e188473596678d0f` on 2026-11-30. #463 is CLOSED/MERGED at `696355f6aa061b4276ff933046d42f7961b33db9`; its earlier reconciliation was correct for that merge but became stale after later product merges.
- Residual architecture note: ADR-0008 describes supervisor-owned project DB/artifact/temp locking. #384 delivered a narrower per-work-folder lease (`work_lease.rs`); reframe/package/shorts still spawn Python workers from the desktop host. This remains a scope gap against ADR-0008, not a confirmed data-loss incident.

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
