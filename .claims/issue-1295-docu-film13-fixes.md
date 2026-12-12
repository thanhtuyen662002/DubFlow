DUBFLOW_PR_V1
Issue: #1295
Lease-Owner: Claude/issue-1295-docu-film13-fixes
Lease-Heartbeat: 2026-12-12T12:00:00Z
Tested-Base-SHA: 295d847a9d67dbe84c2152c7d567ec23064dd1c4
Conflict-Domains: docu-plan, docu-cta, docu-clean-scan, docu-check-film, docu-slides, docu-sources, docu-downloads, docu-stage-timing, ocr-runtime
Expected-Paths:
- .claims/issue-1295-docu-film13-fixes.md
- docs/adr/ADR-0077-docu-scan-speed.md
- engine/dubflow/docu/clean.py
- engine/dubflow/docu/clean_tools.py
- engine/dubflow/docu/cta.py
- engine/dubflow/docu/filmqa.py
- engine/dubflow/docu/infographic.py
- engine/dubflow/docu/intake.py
- engine/dubflow/docu/matcher.py
- engine/dubflow/docu/sheets.py
- engine/dubflow/docu/stagetime.py
- engine/dubflow/docu/textcheck.py
- engine/dubflow/docu/visual.py
- engine/dubflow/mcp/server.py
- engine/dubflow/ocr/runtime.py
- tests/docu/test_clean_fixes.py
- tests/docu/test_cta.py
- tests/docu/test_film_check.py
- tests/docu/test_hwdecode.py
- tests/docu/test_intake.py
- tests/docu/test_late_sources.py
- tests/docu/test_plan_options.py
- tests/docu/test_shot_sizes.py
- tests/docu/test_tier3.py
- tests/docu/test_vision_speed.py
Required-CI: PR Fast + PR Integration
