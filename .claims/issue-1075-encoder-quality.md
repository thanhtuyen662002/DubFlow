DUBFLOW_PR_V1
Issue: #1075
Lease-Owner: Claude/issue-1075-encoder-quality
Lease-Heartbeat: 2026-12-02T18:15:56Z
Tested-Base-SHA: d9797c5255127b42a7c13e1c8cec7e11f70a40f0
Conflict-Domains: media-encoders, media-adapter, docu-engine
Expected-Paths:
- .claims/issue-1075-encoder-quality.md
- engine/dubflow/media/encoders.py
- engine/dubflow/media/adapter.py
- engine/dubflow/media/README.md
- engine/dubflow/docu/roughcut.py
- engine/dubflow/docu/graphics.py
- engine/dubflow/worker/production_job.py
- docs/adr/ADR-0049-documentary.md
- tests/production/media/test_encoders.py
- tests/production/media/test_adapter.py
- tests/production/worker/test_long_render.py
- tests/docu/test_roughcut.py
Required-CI: PR Fast + PR Integration + PR Desktop Editor Windows
