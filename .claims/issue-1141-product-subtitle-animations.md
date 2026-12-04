DUBFLOW_PR_V1
Issue: #1141
Lease-Owner: Claude/issue-1141-product-subtitle-animations
Lease-Heartbeat: 2026-12-06T23:30:00Z
Tested-Base-SHA: 8394d5aedc7419e483c1da195bbf63c694ed0e74
Conflict-Domains: product-engine, desktop-product, desktop-editor-template, desktop-inbox, mcp, adr
Expected-Paths:
- .claims/issue-1141-product-subtitle-animations.md
- README.md
- apps/desktop/index.html
- apps/desktop/package.json
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src-tauri/src/product.rs
- apps/desktop/src-tauri/src/product_project.rs
- apps/desktop/src/features/edit/template_view.ts
- apps/desktop/src/features/product/layout.json
- apps/desktop/src/features/product/match.ts
- apps/desktop/src/features/product/model.ts
- apps/desktop/src/features/product/preview.ts
- apps/desktop/src/features/product/project.ts
- apps/desktop/src/features/product/sound_look.ts
- apps/desktop/src/features/product/subtitles.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/src/styles.css
- apps/desktop/test/product_subtitles.test.mjs
- docs/adr/ADR-0065-product-first-sku-projects.md
- engine/dubflow/mcp/studio.py
- engine/dubflow/product/job.py
- engine/dubflow/product/layout.py
- engine/dubflow/product/project.py
- engine/dubflow/product/subtitles.py
- tests/docu/test_mcp_product_first.py
- tests/docu/test_mcp_product_projects.py
- tests/product/fixtures/project_full_in.json
- tests/product/fixtures/project_full_out.json
- tests/product/fixtures/project_messy_in.json
- tests/product/fixtures/project_messy_out.json
- tests/product/fixtures/subtitle_chunks.json
- tests/product/fixtures/subtitle_options.json
- tests/product/test_subtitles.py
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
