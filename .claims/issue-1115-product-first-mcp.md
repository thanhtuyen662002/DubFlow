DUBFLOW_PR_V1
Issue: #1115
Lease-Owner: Claude/issue-1115-product-first-mcp
Lease-Heartbeat: 2026-12-05T12:00:00Z
Tested-Base-SHA: 4815d11e23494c45813e6d0427d2d9b267875335
Conflict-Domains: mcp-tools, mcp-server, desktop-product, desktop-inbox, product-engine, adr, readme
Stacked-On: #1124 (PR7, #1114); rebased onto main once it merges
Expected-Paths:
- .claims/issue-1115-product-first-mcp.md
- README.md
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src/features/agent/model.ts
- apps/desktop/src/features/product/match.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/src/main.ts
- apps/desktop/test/product_match.test.mjs
- docs/adr/ADR-0041-product-videos-from-images.md
- docs/adr/ADR-0065-product-first-sku-projects.md
- engine/dubflow/mcp/activity.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/studio.py
- engine/dubflow/product/__main__.py
- engine/dubflow/product/project.py
- tests/docu/test_mcp.py
- tests/docu/test_mcp_product_first.py
Required-CI: PR Fast + PR Integration
