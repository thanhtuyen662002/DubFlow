DUBFLOW_PR_V1
Issue: #1062
Lease-Owner: Claude/issue-1062-clean-picture
Lease-Heartbeat: 2026-12-02T12:49:15Z
Tested-Base-SHA: c97fad84252d67e1565ec42ddbb7f06be1fec55d
Conflict-Domains: docu-engine, mcp-docu, desktop-docu, model-manifests, discovery-skypixel
Expected-Paths:
- .claims/issue-1062-clean-picture.md
- apps/desktop/src-tauri/src/docu.rs
- apps/desktop/src/features/docu/model.ts
- apps/desktop/src/features/docu/view.ts
- apps/desktop/test/docu.test.mjs
- docs/adr/ADR-0062-clean-picture-and-film-check.md
- docs/licenses/ppocrv4-rec.md
- engine/dubflow/discovery/skypixel.py
- engine/dubflow/docu/clean.py
- engine/dubflow/docu/clean_tools.py
- engine/dubflow/docu/filmqa.py
- engine/dubflow/docu/intake.py
- engine/dubflow/docu/matcher.py
- engine/dubflow/docu/mcp_tools.py
- engine/dubflow/docu/project.py
- engine/dubflow/docu/roughcut.py
- engine/dubflow/docu/sheets.py
- engine/dubflow/docu/textcheck.py
- engine/dubflow/docu/visual.py
- engine/dubflow/mcp/activity.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/sources.py
- engine/dubflow/ocr/recognize.py
- models/manifests/production-ocr-rec-v1.json
- tests/discovery/test_footage_sources.py
- tests/docu/test_clean.py
- tests/docu/test_film_check.py
- tests/docu/test_film_check_media.py
- tests/docu/test_mcp.py
Required-CI: PR Fast + PR Integration + Documentary Windows
