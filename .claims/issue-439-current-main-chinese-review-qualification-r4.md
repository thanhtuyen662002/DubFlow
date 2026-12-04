DUBFLOW_PR_V1
Issue: #439
Lease-Owner: Claude/issue-439-current-main-review-r4
Lease-Heartbeat: 2026-12-04T11:42:00Z
Tested-Base-SHA: bb577b4f56d8ebd72bd6ecbb595694488772694d
Conflict-Domains: desktop-current-main-media-qualification,production-evidence
Expected-Paths: .claims/issue-439-current-main-chinese-review-qualification-r4.md,docs/production/CHINESE_DESKTOP_CURRENT_MAIN_QUALIFICATION.md
Required-CI: PR Fast

Status: ASSIGNED / NOT STARTED. This is an evidence-only leaf serving the historical Chinese-to-Vietnamese desktop objective. It does not claim/reopen/accept Epic #175, which is CLOSED / NOT_PLANNED.

Outcome: Revalidate the real Chinese-to-Vietnamese desktop review/edit/undo/regeneration flow on an already Owner-authorized installed Windows build whose manifest source SHA exactly equals bb577b4f56d8ebd72bd6ecbb595694488772694d, using only the already Owner-authorized non-customer Chinese source already present on that same host.

Hard-Dependencies: #414,#418,#420,#422,#426 (all CLOSED / COMPLETED)
Soft-Dependencies: #175,#267,#271,#417
Allowed-Paths:
- .claims/issue-439-current-main-chinese-review-qualification-r4.md
- docs/production/CHINESE_DESKTOP_CURRENT_MAIN_QUALIFICATION.md

Acceptance:
1. Read-only prove both same-host prerequisites: exact-Main installed build and authorized local Chinese source.
2. If either is absent, do not build/install, acquire/copy/download/upload media, or substitute synthetic/harness evidence. Record exact blocker; real-media TESTED=NOT_RUN; ACCEPTED=NO.
3. If present, execute actual desktop UI/Tauri: explicit Chinese source selection; translation route/backend/package provenance; review edit, undo/reapply, valid save, invalid blank-save rejection; regeneration into sibling revision; original five validated outputs byte-identical; revision_of.json binds original manifest SHA; regenerated video playable with matching manifest/QC.
4. Record Main/source SHA, artifact/version, isolated install root, OS/app/engine/supervisor versions, media hash/metadata, timestamps, commands/UI steps, redacted paths, QC and revision hashes.
5. Evidence only in docs/production/CHINESE_DESKTOP_CURRENT_MAIN_QUALIFICATION.md; PR Fast on final HEAD/current Main. Docs CI is not product acceptance.

Forbidden: all product source/tests/workflows, MCP/engine/desktop UI/Tauri, contracts/schemas/migrations, manifests/lockfiles, PROJECT_STATE.yaml, ROADMAP.md, ADRs, media/models, credentials/customer data, source acquisition/upload, model download, build/install, signing/release/publish/deploy, stable release mutation, unrelated changes.

Conflict/ownership: Codex retains sole #489 / PR #975 six-path source-media boundary. Do not edit any Codex path. No shared contract/schema/workflow writer.

Phase: ASSIGNED=YES; STARTED=NO; CODED=NO; TESTED=NOT_RUN; INTEGRATED=NO; ACCEPTED=NO; BLOCKED_EXTERNAL=authorized same-host Windows build at exact Main and pre-authorized Chinese source not yet proven available.
