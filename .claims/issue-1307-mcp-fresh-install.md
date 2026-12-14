DUBFLOW_PR_V1
Issue: #1307
Lease-Owner: Claude/issue-1307-mcp-fresh-install
Lease-Heartbeat: 2026-12-14T16:30:00Z
Tested-Base-SHA: c2aa4a69a58d10efceb1fd61e95224e2ac2288a2
Conflict-Domains: mcp-server, docu-sources, ocr-runtime, accelerator
Expected-Paths:
- .claims/issue-1307-mcp-fresh-install.md
- docs/adr/ADR-0071-stills-archives-and-screen-tutorials.md
- docs/adr/ADR-0077-docu-scan-speed.md
- engine/dubflow/accelerator/openvino.py
- engine/dubflow/docu/archives.py
- engine/dubflow/docu/mcp_tools.py
- engine/dubflow/ocr/ovprobe.py
- engine/dubflow/ocr/runtime.py
- tests/accelerator/test_openvino_probe.py
- tests/docu/test_archives.py
- tests/docu/test_mcp_output_folder.py
- tests/docu/test_vision_speed.py
Required-CI: PR Fast + PR Integration
