DUBFLOW_PR_V1
Issue: #1236
Lease-Owner: Claude/issue-1236-docu-scan-speed
Lease-Heartbeat: 2026-12-11T08:07:00Z
Tested-Base-SHA: 1cdf98ca8d3eee5c2fc5117a01a648b451fd178e
Conflict-Domains: docu-ocr, docu-faces, docu-filmqa, docu-textcheck, model-manifests
Expected-Paths:
- .claims/issue-1236-docu-scan-speed.md
- engine/dubflow/ocr/
- engine/dubflow/docu/faces.py
- engine/dubflow/docu/clean.py
- engine/dubflow/docu/textcheck.py
- engine/dubflow/docu/filmqa.py
- engine/dubflow/docu/__main__.py
- engine/dubflow/mcp/server.py
- engine/dubflow/accelerator/openvino.py
- models/manifests/accelerator-openvino-v1.json
- docs/licenses/openvino.md
- docs/adr/ADR-0077-docu-scan-speed.md
- tests/docu/test_vision_speed.py
- tests/accelerator/test_openvino.py
Required-CI: PR Fast + PR Integration
