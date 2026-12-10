# `run.py` step banners: implementation plan

Design: [`2026-12-10-step-banner-output-design.md`](2026-12-10-step-banner-output-design.md). Base branch: `main`.

`uv run` for everything; the ruff formatter is never run (only `ruff check`); test docstrings multi-line with no
trailing period. Each task starts with failing tests.

## Tasks

1. **`banner()`**: `TestBanner` in `tests/unit/cli/utils/test_styling.py` (blank line, title, rule width pinned with
   `COLUMNS`, colors, no CR).
2. **`shell_command()` modes**: rewrite `tests/unit/cli/utils/test_shell.py` as inherited / captured / tee tests (raw
   `\r`/ANSI passthrough, LF-only, tty, multibyte chunk boundary, pty window size, timeouts in every mode, pty fd leak
   on spawn failure, `tee` + `capture_output` is a `ValueError`, flush before spawn). Implement `pty_window_size()`,
   `tee_command()`, `tee=` and the pre-spawn flush; delete the `indent` parameter and the indenting branch.
3. **Helpers**: drop `indent` from `uv_run`, `uv_sync`, `uv_lock`, `ensure_venv`, `regenerate_derived_files`;
   `run_installer`, `ensure_venv`, `ensure_uv` print banners (`test_uv.py`, `test_scripts.py`).
4. **Call sites**: `tests/unit/cli/commands/test_banners.py` (AST walk plus a banner-before-child table), then hooks,
   dependencies, setup (`install`, `dev`, `doctor --fix`), testing, docs-audit, diagnose, track-claude, update-inventory
   (`tee=True`), nas-provision, nas-deploy. Update the asserted kwargs in the existing command tests.
5. **Makefile help**: `display_width` tests, box alignment, heading-then-rule order, plain-heading fallback, every color
   variable defined, `$` escaping (including an end-to-end `make help`); implement `display_width()`, the `MAKEFILE_*`
   constants, `escape_for_make_echo()`; regenerate `Makefile` with `uv run python run.py makefile` and confirm only
   `help` output changed.
6. **Docs**: `cli/utils/README.md`, `docs/RUN_PY_REFERENCE.md`, `scripts/STYLE-GUIDE.md`,
   `.claude/rules/script-style.md`; `mdformat` on the changed markdown.
7. **Gates**: `uv run python run.py test-full`, `uv run ruff check`, `prek run --all-files`, live runs of `make help`,
   `make status`, `make lock-check`, `make test` with `COLUMNS=60 NO_COLOR=true`.
