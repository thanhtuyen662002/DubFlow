# Issue #1175 Docu narration language guard follows the voice's language

Production report 2026-12-06 (installed 1.2.24): German documentary narration is refused because `is_english` wants 95 % ASCII letters. Scope: the narration guard in `engine/dubflow/docu/{script,narration,__main__}.py`, the documentary `language_code` in `apps/desktop/src/features/vibi/model.ts`, the page's mirror rule in `apps/desktop/src/features/docu/`, the cloud_voice profile description, and tests in `tests/docu/` and `apps/desktop/test/`.
