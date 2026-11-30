DUBFLOW_PR_V1
Issue: #1035
Lease-Owner: Claude/issue-1035-preview-shown-frame
Lease-Heartbeat: 2026-11-30T16:50:00Z
Tested-Base-SHA: 2bbf98336af38fa3ea57825c3964a64094678f24
Conflict-Domains: desktop-editor
Expected-Paths:
- .claims/issue-1035-preview-shown-frame.md
- apps/desktop/src/features/edit/model.ts
- apps/desktop/src/features/edit/view.ts
- apps/desktop/test/edit.test.mjs
- apps/desktop/test/edit_autosave.test.mjs
Required-CI: PR Fast + PR Integration

## Status
The preview takes each segment's look from the frame actually on screen (requestVideoFrameCallback), so a zoom or tilt
no longer lands on the last frame of the segment before; a draft over the editor's limits says what it left out and is
kept whole aside on the first save.
