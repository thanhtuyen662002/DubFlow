# Issue #1166 Bilibili bounded-range media downloads

Owner report 2026-12-05 (1.2.23): every Bilibili media download 403s because the overseas Akamai mirror answers only bounded byte ranges. Scope: `engine/dubflow/download/materializer.py` bounded-range fallback and per-request range cap, with tests in `tests/source_materializer/`.
