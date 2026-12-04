DUBFLOW_PR_V1
Issue: #1109
Lease-Owner: Claude/issue-1109-product-first-match-gate
Lease-Heartbeat: 2026-12-05T04:00:00Z
Tested-Base-SHA: a607731e6959cfbe363656405eddfce561ea664d
Conflict-Domains: desktop-product, product-engine, mcp-tools, desktop-inbox, adr
Expected-Paths:
- .claims/issue-1109-product-first-match-gate.md
- apps/desktop/index.html
- apps/desktop/package.json
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src-tauri/src/product.rs
- apps/desktop/src-tauri/src/product_match.rs
- apps/desktop/src-tauri/src/product_project.rs
- apps/desktop/src/features/agent/model.ts
- apps/desktop/src/features/product/match.ts
- apps/desktop/src/features/product/model.ts
- apps/desktop/src/features/product/project.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/src/main.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src/styles.css
- apps/desktop/test/product_match.test.mjs
- docs/adr/ADR-0065-product-first-sku-projects.md
- engine/dubflow/mcp/activity.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/studio.py
- engine/dubflow/product/match.py
- engine/dubflow/product/project.py
- scripts/ci/component_registry.json
- tests/docu/test_mcp.py
- tests/docu/test_mcp_product_projects.py
- tests/product/test_match.py
Required-CI: PR Fast + PR Integration
