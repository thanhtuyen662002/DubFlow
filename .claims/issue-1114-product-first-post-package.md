DUBFLOW_PR_V1
Issue: #1114
Lease-Owner: Claude/issue-1114-product-first-post-package
Lease-Heartbeat: 2026-12-05T12:00:00Z
Tested-Base-SHA: 3d8754efb3198d83e2a39444f09582cc1eea3e01
Conflict-Domains: desktop-product, product-engine, adr
Stacked-On: #1123 (PR6, #1113); rebased onto main once it merges
Expected-Paths:
- .claims/issue-1114-product-first-post-package.md
- apps/desktop/package.json
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/product.rs
- apps/desktop/src-tauri/src/product_post.rs
- apps/desktop/src/features/product/post.ts
- apps/desktop/src/features/product/post_view.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src/styles.css
- apps/desktop/test/product_post.test.mjs
- docs/adr/ADR-0065-product-first-sku-projects.md
- engine/dubflow/product/__main__.py
- engine/dubflow/product/job.py
- engine/dubflow/product/post.py
- engine/dubflow/product/project.py
- tests/product/fixtures/post_package.json
- tests/product/test_post.py
- tests/product/test_product.py
Required-CI: PR Fast + PR Integration
