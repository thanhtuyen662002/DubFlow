DUBFLOW_PR_V1
Issue: #1022
Lease-Owner: Claude/issue-1022-docu-free-cuts
Lease-Heartbeat: 2026-11-29T10:00:00Z
Tested-Base-SHA: 7c356f56c6f04404e0fdabf7ff84e153bb1415fd
Conflict-Domains: documentary-mcp, documentary-visual-plan
Expected-Paths:
- .claims/issue-1022-docu-free-cuts.md
- docs/adr/ADR-0049-documentary.md
- engine/dubflow/docu/mcp_tools.py
- engine/dubflow/docu/visual.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/activity.py
- tests/docu/test_mcp.py
- tests/docu/test_mcp_cuts.py
Required-CI: PR Fast + PR Integration

## Status
Agents cut documentaries freely, by scene or by film time, not limited to the planned slices.
