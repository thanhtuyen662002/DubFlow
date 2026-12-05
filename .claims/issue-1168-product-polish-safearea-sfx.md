DUBFLOW_PR_V1
Issue: #1168
Lease-Owner: Claude/issue-1168-product-polish-safearea-sfx
Lease-Heartbeat: 2026-12-05T20:00:00Z
Tested-Base-SHA: 1e1b11f0a7f137b2aad2167a2a92f1e3e999a377
Conflict-Domains: product-engine, product-render, desktop-product, desktop-editor-template, desktop-inbox, mcp, adr
Expected-Paths:
- .claims/issue-1168-product-polish-safearea-sfx.md
- engine/dubflow/product/layout.py
- engine/dubflow/product/subtitles.py
- engine/dubflow/product/render.py
- engine/dubflow/product/job.py
- engine/dubflow/product/project.py
- engine/dubflow/mcp/studio.py
- apps/desktop/src-tauri/src/product.rs
- apps/desktop/src-tauri/src/product_project.rs
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src/features/product/*
- apps/desktop/src/features/edit/template_view.ts
- apps/desktop/src/styles.css
- apps/desktop/tests/product*
- tests/product/*
- tests/test_mcp*.py
- docs/adr/ADR-0065-product-first-sku-projects.md
- docs/playbooks/tieu-chi-san-pham-affiliate.md
- docs/**/mo-ta-chuc-nang-kham-pha-mcp-ban-hang.md
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
