DUBFLOW_PR_V1
Issue: #1235
Lease-Owner: Claude/issue-1235-clean-first-plan
Lease-Heartbeat: 2026-12-11T06:42:39Z
Tested-Base-SHA: dc8d3e4859b5388631a883bc2a503faa1c1dabf0
Conflict-Domains: docu-matcher, docu-clean, docu-project, mcp-docu-tools
Expected-Paths:
- .claims/issue-1235-clean-first-plan.md
- engine/dubflow/docu/ingest.py
- engine/dubflow/docu/matcher.py
- engine/dubflow/docu/clean.py
- engine/dubflow/docu/visual.py
- engine/dubflow/docu/subject.py
- engine/dubflow/docu/textcheck.py
- engine/dubflow/docu/clean_tools.py
- engine/dubflow/docu/mcp_tools.py
- engine/dubflow/mcp/server.py
- tests/docu/test_ingest.py
- tests/docu/test_clean_first_plan.py
- tests/docu/ (expectations of existing planner tests where the new rules change them)
- docs/adr/ADR-0076-clean-first-plan-ingest-scan.md
Required-CI: PR Fast + PR Integration
