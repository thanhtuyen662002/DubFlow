DUBFLOW_PR_V1
Issue: #1153
Lease-Owner: Claude/issue-1153-display-spoken
Lease-Heartbeat: 2026-12-05T07:36:34Z
Tested-Base-SHA: 4939f21f0bf6fbc5518c4f068fc95cb5715d111e
Conflict-Domains: product-script-speech, product-subtitles, desktop-product-preview, docs-playbook
Expected-Paths:
- .claims/issue-1153-display-spoken.md
- engine/dubflow/product/speech.py
- engine/dubflow/product/script.py
- engine/dubflow/product/subtitles.py
- engine/dubflow/product/job.py
- engine/dubflow/product/__main__.py
- engine/dubflow/product/reuse.py
- engine/dubflow/mcp/studio.py
- apps/desktop/src/features/product/ai.ts
- apps/desktop/src/features/product/subtitles.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/test/product_subtitles.test.mjs
- tests/product/test_speech.py
- tests/product/test_subtitles.py
- docs/adr/ADR-0067-product-display-and-spoken-text.md
- docs/playbooks/tieu-chi-san-pham-affiliate.md
- README.md
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
