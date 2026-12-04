DUBFLOW_PR_V1
Issue: #1133
Lease-Owner: Claude/issue-1133-affiliate-list-scanner
Lease-Heartbeat: 2026-12-04T23:30:00Z
Tested-Base-SHA: 50ebedd84a87da2c3817f556aa044ce35440f2a8
Conflict-Domains: desktop-product, desktop-embedded-views, product-engine, mcp, adr
Expected-Paths:
- .claims/issue-1133-affiliate-list-scanner.md
- apps/desktop/index.html
- apps/desktop/src-tauri/src/affiliate.rs
- apps/desktop/src-tauri/src/affiliate_candidates.rs
- apps/desktop/src-tauri/src/main.rs
- apps/desktop/src/features/affiliate/model.ts
- apps/desktop/src/features/affiliate/view.ts
- apps/desktop/src/features/agent/model.ts
- apps/desktop/src/shell/preview_invoke.ts
- apps/desktop/src/styles.css
- apps/desktop/test/affiliate.test.mjs
- docs/adr/ADR-0065-product-first-sku-projects.md
- engine/dubflow/mcp/activity.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/studio.py
- engine/dubflow/product/candidates.py
- scripts/ci/component_registry.json
- tests/docu/test_mcp.py
- tests/docu/test_mcp_affiliate_candidates.py
- tests/product/fixtures/candidates_in.jsonl
- tests/product/fixtures/candidates_out.jsonl
- tests/product/fixtures/candidates_queries.json
- tests/product/test_candidates.py
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
