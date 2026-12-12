DUBFLOW_PR_V1
Issue: #1289
Lease-Owner: Claude/issue-1289-docu-hw-decode
Lease-Heartbeat: 2026-12-12T04:51:18Z
Tested-Base-SHA: 76819ebe8bb0936b4898aed04dd3ef4f26dffa2f
Conflict-Domains: media-decode, docu-scans, docu-check-film, docu-render
Expected-Paths:
- .claims/issue-1289-docu-hw-decode.md
- engine/dubflow/media/hwdecode.py
- engine/dubflow/media/README.md
- engine/dubflow/docu/stagetime.py
- engine/dubflow/docu/__main__.py
- engine/dubflow/docu/clean.py
- engine/dubflow/docu/faces.py
- engine/dubflow/docu/filmqa.py
- engine/dubflow/docu/ingest.py
- engine/dubflow/docu/look.py
- engine/dubflow/docu/roughcut.py
- engine/dubflow/docu/shots.py
- engine/dubflow/docu/textcheck.py
- engine/dubflow/docu/visual.py
- engine/dubflow/docu/matcher.py
- engine/dubflow/mcp/server.py
- engine/dubflow/ocr/runtime.py
- tests/docu/test_hwdecode.py
- tests/docu/test_ingest_events.py
- tests/docu/test_vision_speed.py
- tests/docu/test_clean_fixes.py
- docs/adr/ADR-0077-docu-scan-speed.md
Required-CI: PR Fast + PR Integration
