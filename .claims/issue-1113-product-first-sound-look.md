DUBFLOW_PR_V1
Issue: #1113
Lease-Owner: Claude/issue-1113-product-first-sound-look
Lease-Heartbeat: 2026-12-05T12:00:00Z
Tested-Base-SHA: 8faca94560b1afd3295d754ad12be1819fd86385
Conflict-Domains: desktop-product, desktop-editor, product-engine, adr
Stacked-On: #1122 (PR5, #1112); rebased onto main once it merges
Expected-Paths:
- .claims/issue-1113-product-first-sound-look.md
- apps/desktop/index.html
- apps/desktop/package.json
- apps/desktop/src-tauri/src/product.rs
- apps/desktop/src/features/edit/template_view.ts
- apps/desktop/src/features/product/layout.json
- apps/desktop/src/features/product/layout.ts
- apps/desktop/src/features/product/model.ts
- apps/desktop/src/features/product/preview.ts
- apps/desktop/src/features/product/project.ts
- apps/desktop/src/features/product/sound_look.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src/styles.css
- apps/desktop/test/product_project.test.mjs
- apps/desktop/test/product_sound_look.test.mjs
- docs/adr/ADR-0065-product-first-sku-projects.md
- engine/dubflow/product/__main__.py
- engine/dubflow/product/job.py
- engine/dubflow/product/layout.py
- engine/dubflow/product/render.py
- tests/product/fixtures/before_1113.json
- tests/product/test_sound_look.py
Required-CI: PR Fast + PR Integration
