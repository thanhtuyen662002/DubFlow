DUBFLOW_PR_V1
Issue: #1018
Lease-Owner: Claude/issue-1018-docu-speechless-label-ids
Lease-Heartbeat: 2026-11-29T03:41:00Z
Tested-Base-SHA: 17c66ff76ba0ca6246a0daf9d7c75a9e10c6a12f
Conflict-Domains: documentary-engine, mcp-server
Expected-Paths:
- .claims/issue-1018-docu-speechless-label-ids.md
- docs/adr/ADR-0049-documentary.md
- engine/dubflow/docu/context.py
- engine/dubflow/docu/intake.py
- engine/dubflow/docu/mcp_tools.py
- engine/dubflow/docu/transcribe.py
- engine/dubflow/mcp/server.py
- tests/docu/test_docu.py
- tests/docu/test_intake.py
- tests/docu/test_mcp.py
Required-CI: PR Fast + PR Integration

## Status
Label ids stay unique after a removal; a music-only source is kept as B-roll instead of failing create_project.
