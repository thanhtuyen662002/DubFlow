DUBFLOW_PR_V1
Issue: #1072
Lease-Owner: Claude/issue-1072-picture-flow
Lease-Heartbeat: 2026-12-02T20:40:05Z
Tested-Base-SHA: 8e70bcd9481a1e466d9bad21d3f293a5347d42e5
Conflict-Domains: docu-engine, mcp-docu, model-manifests
Expected-Paths:
- .claims/issue-1072-picture-flow.md
- docs/adr/ADR-0062-clean-picture-and-film-check.md
- docs/adr/ADR-0064-picture-flow-subject-sharpness.md
- docs/licenses/yunet-face.md
- engine/dubflow/docu/__main__.py
- engine/dubflow/docu/clean_tools.py
- engine/dubflow/docu/continuity.py
- engine/dubflow/docu/faces.py
- engine/dubflow/docu/filmqa.py
- engine/dubflow/docu/look.py
- engine/dubflow/docu/matcher.py
- engine/dubflow/docu/mcp_tools.py
- engine/dubflow/docu/subject.py
- engine/dubflow/docu/visual.py
- engine/dubflow/mcp/activity.py
- engine/dubflow/mcp/server.py
- models/manifests/production-face-yunet-v1.json
- tests/docu/test_continuity.py
- tests/docu/test_faces.py
- tests/docu/test_look.py
- tests/docu/test_mcp.py
- tests/docu/test_picture_flow.py
- tests/docu/test_subject.py
- tests/docu/test_visual.py
Required-CI: PR Fast + PR Integration
