DUBFLOW_PR_V1
Issue: #1272
Lease-Owner: Claude/issue-1272-docu-physical-text
Lease-Heartbeat: 2026-12-11T22:29:59Z
Tested-Base-SHA: bcca3239923140985278d6c5b293be8e37352f4b
Conflict-Domains: docu-ingest, docu-clean, docu-risks, docu-textcheck, docu-shot-sizes
Expected-Paths:
- .claims/issue-1272-docu-physical-text.md
- engine/dubflow/docu/ingest.py
- engine/dubflow/docu/clean.py
- engine/dubflow/docu/visual.py
- engine/dubflow/docu/risks.py
- engine/dubflow/docu/textcheck.py
- engine/dubflow/docu/matcher.py
- engine/dubflow/mcp/server.py
- tests/docu/test_physical_text.py
- docs/adr/ADR-0076-clean-first-plan-ingest-scan.md
Required-CI: PR Fast + PR Integration
