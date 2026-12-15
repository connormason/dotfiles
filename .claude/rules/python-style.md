---
paths:
  - '**/*.py'
---

# Python Style

Self-contained Python style for this repository (does not depend on any global `~/.claude/rules/`). Python here is
`run.py` and the [`cli/`](../../cli) package behind it, the engine tooling under `scripts/dotfiles/`, and helper scripts
under `scripts/`.

## Tooling (non-negotiable)

- Always run Python via **`uv`** (`uv run …`) — never bare `python`, `python3`, `pip`, or `hatch`.
- `ruff check --fix` is encouraged. **Never** run `ruff format` — this repo does not use the formatter.
- Config lives in `pyproject.toml`: ruff `line-length = 120`, `target-version = "py39"` (`keep-runtime-typing = true`),
  space indent (width 4). `interrogate` enforces **70%** docstring coverage (`fail-under = 70`); `run.py` and
  `cli/commands/` are excluded (the `Command` overrides of `run` / `add_arguments` / nested `Args` inherit the
  base-class docs).

## Imports

- `from __future__ import annotations` is a **required first import** (isort `required-imports`).
- isort uses **`force-single-line = true`** — one import per line; never `from x import a, b`.
- Ordering: standard library → third-party → local → `if TYPE_CHECKING:` block.
- `TC` (flake8-type-checking) is on: move type-only imports into `if TYPE_CHECKING:` blocks. `pydantic.BaseModel`
  subclasses are runtime-evaluated (exempt).

## Types & naming

- Python 3.9 syntax: `list[str]`, `dict[str, Any]`, `str | None` (via `from __future__ import annotations`).
- Files/modules snake_case; classes PascalCase; functions/methods snake_case; constants UPPER_SNAKE_CASE.
- No bare `Any` without justification (`ANN401` is otherwise ignored repo-wide, so use it sparingly and deliberately).
- No mutable default arguments. Exception chaining required: `raise NewError(...) from e` (or `from None`).
- Public **modules** define `__all__` after imports; scripts executed directly (e.g. `run.py`) do not.

## Quotes & docstrings

- **Single quotes** for inline strings (`flake8-quotes` inline-quotes = single).
- Docstring convention is **sphinx** (`interrogate style = "sphinx"`): colon-terminated section headers (`Examples:`,
  `See Also:`) and Sphinx field tags (`:param:`, `:raises:`, `:return:`). There is **no** enforced summary-line period
  and **no** dashed section underlines (that is the numpy convention, which this repo does not use).
- No blank line between a class docstring and its first member.
- Docstrings are **multi-line** (opening `"""`, text, closing `"""` on separate lines). The `fix-docstring-format` hook
  expands single-line ones; mark an intentional exception with `# nofmt: docstring` (inline or on the line above).
- Module-level section headers are boxed comments (`# ====` borders, 100 columns wide), not triple-quoted strings. The
  `format-module-section-headers` hook converts the latter and resizes borders. See
  [`scripts/hooks/README.md`](../../scripts/hooks/README.md).

## `run.py` patterns

`run.py` is only the entry point. Commands live in [`cli/commands/`](../../cli/commands) (one module per command group),
the `Command` base and `main` in [`cli/infra/`](../../cli/infra), and shared helpers in [`cli/utils/`](../../cli/utils);
a command module imports helpers by name from `cli.utils` and never from another command module.

Commands are subclasses of the abstract `Command` base, which registers each one on class definition into a global
registry that drives both argparse and Makefile generation. Set `name`/`group` as `ClassVar`s, put options in
`add_arguments()` with a nested typed `Args(argparse.Namespace)`, and exit via `ExitCode`. Subprocess calls go through
the typed `shell_command()` wrapper. A new command module must be imported in
[`cli/commands/__init__.py`](../../cli/commands/__init__.py), whose order sets the help-text and Makefile order. Runtime
flags that `main()` rewrites (`RUN_DEBUG`) are read as `config.RUN_DEBUG`, never copied with `from … import`. Match
these when adding commands. See [`.ctx/CONVENTIONS.md`](../../.ctx/CONVENTIONS.md).
