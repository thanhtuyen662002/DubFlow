DUBFLOW_PR_V1
Issue: #1235
Lease-Owner: Claude/issue-1235-clean-first-plan
Lease-Heartbeat: 2026-12-11T07:42:22Z
Tested-Base-SHA: 810aa46636162e4cf477dc04e4ea1beebeb6ebd6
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
- engine/dubflow/docu/risks.py
- engine/dubflow/mcp/server.py
- engine/dubflow/mcp/activity.py
- tests/docu/test_ingest.py
- tests/docu/test_clean_first_plan.py
- tests/docu/ (expectations of existing planner tests where the new rules change them)
- docs/adr/ADR-0076-clean-first-plan-ingest-scan.md
Required-CI: PR Fast + PR Integration
