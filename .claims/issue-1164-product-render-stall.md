DUBFLOW_PR_V1
Issue: #1164
Lease-Owner: Claude/issue-1164-product-render-stall
Lease-Heartbeat: 2026-12-05T16:00:00Z
Tested-Base-SHA: c88c76d21187cc3bf9f40284702e84d0127d9a56
Conflict-Domains: product-render, ffmpeg-runner
Expected-Paths:
- .claims/issue-1164-product-render-stall.md
- engine/dubflow/product/render.py
- engine/dubflow/product/job.py
- tests/product/test_render_stall.py
- tests/product/test_product.py
- tests/product/test_sound_look.py
- tests/mastering/test_av_boundaries.py
- tests/mastering/test_product_editorial.py
- tests/mastering/test_product_planner.py
- docs/adr/ADR-0052-shared-mastering-plan.md
Required-CI: PR Fast + PR Integration
