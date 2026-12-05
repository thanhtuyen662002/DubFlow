# Issue #1173 orphan data slides hide number cards

Production report 2026-12-06 (1.2.24, Mega Project German versions): a data slide cut out of the plan leaves its `info_NN` graphic in `visual_plan.json`, and the render still skips that scene's number card. Scope: the skip set in `engine/dubflow/docu/roughcut.py` and `edit_layers.py`, the orphan report in `mcp_tools.inspect`, with tests in `tests/docu/`.
