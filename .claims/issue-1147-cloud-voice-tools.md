DUBFLOW_PR_V1
Issue: #1147
Lease-Owner: Claude/issue-1147-cloud-voice-tools
Lease-Heartbeat: 2026-12-05T05:05:28Z
Tested-Base-SHA: 870b0c7a0e9ff951b01e120bb57ce4f1b9f8768f
Depends-On: #1146 (PR #1148, merged)
Conflict-Domains: tts-cloud, product, compilation, package, docu-narration, desktop-vibi, desktop-inbox, mcp, profiles, adr
Expected-Paths:
- .claims/issue-1147-cloud-voice-tools.md
- README.md
- docs/adr/ADR-0066-cloud-voice-key-plan.md
- engine/dubflow/tts/cloud_narration.py
- engine/dubflow/product/__main__.py
- engine/dubflow/product/job.py
- engine/dubflow/product/reuse.py
- engine/dubflow/compilation/__main__.py
- engine/dubflow/compilation/job.py
- engine/dubflow/compilation/raw.py
- engine/dubflow/package/__main__.py
- engine/dubflow/mcp/outputs.py
- engine/dubflow/mcp/profiles.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/studio.py
- engine/dubflow/mcp/voices.py
- apps/desktop/src-tauri/src/vibi.rs
- apps/desktop/src-tauri/src/product.rs
- apps/desktop/src-tauri/src/compilation.rs
- apps/desktop/src-tauri/src/compilation_raw.rs
- apps/desktop/src-tauri/src/package.rs
- apps/desktop/src-tauri/src/inbox.rs
- apps/desktop/src/main.ts
- apps/desktop/src/features/vibi/model.ts
- apps/desktop/src/features/vibi/view.ts
- apps/desktop/src/features/vibi/agent_runs.ts
- apps/desktop/src/features/product/match.ts
- apps/desktop/src/features/product/view.ts
- apps/desktop/src/features/edit/template_view.ts
- apps/desktop/src/features/compilation/view.ts
- apps/desktop/src/features/compilation/raw_view.ts
- apps/desktop/src/features/package/view.ts
- apps/desktop/test/vibi.test.mjs
- apps/desktop/test/product_match.test.mjs
- tests/tts/test_cloud_narration.py
- tests/product/test_product.py
- tests/docu/test_mcp_tool_voices.py
- tests/docu/test_mcp_product_first.py
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
