DUBFLOW_PR_V1
Issue: #1012
Lease-Owner: Claude/issue-1012-mcp-dubbing-kind
Lease-Heartbeat: 2026-11-28T20:00:00Z
Tested-Base-SHA: 0e4a4238cd67f45e535c1b0634212d133854c64b
Conflict-Domains: mcp-server
Expected-Paths:
- .claims/issue-1012-mcp-dubbing-kind.md
- engine/dubflow/mcp/dubbing.py
- tests/docu/test_mcp_dubbing.py
Required-CI: PR Fast + PR Integration

## Status
list_dubbing_jobs and get_dubbing_job leave edit requests to get_edit_job.
