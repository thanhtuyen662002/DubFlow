DUBFLOW_PR_V1
Issue: #1110
Lease-Owner: Claude/issue-1110-product-first-clean-footage
Lease-Heartbeat: 2026-12-05T05:00:00Z
Tested-Base-SHA: 26cc9166755ca8406982a2942c4df9aaeb7d98c4
Conflict-Domains: desktop-product, product-engine, media-adapter, docu-clean, adr
Expected-Paths:
- .claims/issue-1110-product-first-clean-footage.md
- apps/desktop/index.html
- apps/desktop/package.json
- apps/desktop/src-tauri/src/product.rs
- apps/desktop/src-tauri/src/product_project.rs
- apps/desktop/src/features/product/clean.ts
- apps/desktop/src/features/product/model.ts
- apps/desktop/src/features/product/project.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/src/styles.css
- apps/desktop/test/product_clean.test.mjs
- apps/desktop/test/product_project.test.mjs
- docs/adr/ADR-0065-product-first-sku-projects.md
- engine/dubflow/docu/clean.py
- engine/dubflow/media/adapter.py
- engine/dubflow/product/__main__.py
- engine/dubflow/product/clean.py
- engine/dubflow/product/job.py
- engine/dubflow/product/project.py
- engine/dubflow/product/render.py
- tests/product/fixtures/project_full_in.json
- tests/product/fixtures/project_full_out.json
- tests/product/fixtures/project_messy_in.json
- tests/product/fixtures/project_messy_out.json
- tests/product/test_clean.py
Required-CI: PR Fast + PR Integration
