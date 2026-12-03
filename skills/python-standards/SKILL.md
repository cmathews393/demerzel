---
name: python-standards
description: Python coding standards — Pydantic models for structured data, strict type annotations on every argument and return, and code that passes ruff and ty cleanly. Use whenever writing, editing, reviewing or refactoring Python code, or setting up a new Python project.
---

# Python standards

Apply these rules to any Python you write or change. When editing an existing project, follow its configured tooling first; when it has none, use the baseline in `references/pyproject-baseline.toml`.

## 1. Types

- Annotate **every** function and method argument and return type, including `-> None`. Annotate `self`/`cls` only when returning them (`-> Self`).
- Never use bare `Any`. If a value is truly unknown, use `object` and narrow it; if something is dynamic, model it (see §2). `Any` is acceptable only at an untyped third-party boundary, with a comment saying why.
- Use modern syntax: `list[int]`, `dict[str, User]`, `X | None`, `type Alias = ...` (3.12+). Do not import `List`, `Dict`, `Optional` or `Union` from `typing`.
- Prefer abstract types for parameters (`Sequence`, `Mapping`, `Iterable` from `collections.abc`) and concrete types for returns.
- Use `Literal`, `enum.StrEnum`, `TypedDict` or `Protocol` instead of loose `str`/`dict` when the set of values or shape is known.
- Annotate module-level constants with `Final`, and class attributes that need it with `ClassVar`.
- No `# type: ignore` or `# ty: ignore` without a specific rule code and a reason in the comment.
- Avoid `cast()`. Narrow with `isinstance`, `TypeGuard`/`TypeIs`, or validate with Pydantic instead.

## 2. Pydantic for structured data

- Any structured data that crosses a boundary (API requests and responses, config, files, CLI input, messages between components, return values with more than two fields) is a Pydantic `BaseModel`. Do not pass raw `dict`s or tuples around.
- Settings and environment config use `pydantic_settings.BaseSettings`.
- Use Pydantic v2 APIs only: `model_validate`, `model_dump`, `model_dump_json`, `field_validator`, `model_validator`, `ConfigDict`. Never use v1 APIs (`parse_obj`, `.dict()`, `@validator`, `class Config`).
- Default model config:

  ```python
  from pydantic import BaseModel, ConfigDict

  class StrictModel(BaseModel):
      model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
  ```

  Relax `frozen` or `strict` per model only when there's a reason (for example, `strict=False` for models parsed from string-typed sources such as query params or CSV).
- Express constraints in the type rather than in validators where possible: `Annotated[int, Field(ge=0)]`, `EmailStr`, `HttpUrl`, `PositiveInt`.
- Validate at the edge (`Model.model_validate(raw)`) and pass models, not raw data, inward.
- `dataclasses` are fine for purely internal, never-serialized value objects; reach for Pydantic as soon as validation or serialization is involved.

## 3. Ruff and ty

- Code must pass `ruff check`, `ruff format --check` and `ty check` with zero errors before it's considered done. Run them after making changes:

  ```sh
  uv run ruff format .
  uv run ruff check --fix .
  uv run ty check
  ```
- Fix the cause of a lint or type error rather than suppressing it. If suppression is truly necessary, use a scoped `# noqa: RULE` with a reason; never a blanket `# noqa`.
- Do not loosen the project's ruff or ty config to make code pass.
- If the project has no config, add the baseline from `references/pyproject-baseline.toml` to `pyproject.toml`.

## 4. Package management (uv)

Use uv by default for dependencies, environments and running tools. If a project already uses another manager (Poetry, PDM, pip-tools), keep using it unless asked to migrate.

- Start new projects with `uv init`, and pin the interpreter with `uv python pin <version>`.
- Add dependencies with `uv add <pkg>` and dev tools with `uv add --dev <pkg>` (ruff, ty, pytest). Remove them with `uv remove`. Do not edit dependency lists in `pyproject.toml` by hand, and do not use `pip install` or `requirements.txt`.
- Commit `uv.lock`. Sync environments with `uv sync`, and use `uv sync --locked` in CI.
- Run everything through the project environment with `uv run` (`uv run pytest`, `uv run python -m app`). Do not activate virtualenvs manually in scripts or instructions.
- Use `uvx <tool>` for one-off tools that aren't project dependencies.

## 5. General style

- Use `pathlib.Path`, not `os.path`.
- Use f-strings for all string formatting. Never use `%` formatting or `.format()`.
- Log with loguru (`from loguru import logger`). Do not use the stdlib `logging` module, and do not use `print` outside CLI entry points.
- Build each log message as an f-string assigned to a variable, then pass the variable to the logger. Never format inline in the call, and never use `%`-style or `{}`-style logger arguments:

  ```python
  msg = f"Loaded {len(rows)} rows from {path}"
  logger.info(msg)
  ```
- Raise specific exceptions and chain them with `raise ... from err`. Never use bare `except:` or swallow exceptions silently.
- Write public functions and classes with a docstring stating what they do; skip docstrings that only restate the signature.
- Keep functions small and side effects explicit; prefer returning values to mutating arguments.
- Use httpx2 (`uv add httpx2`, `import httpx2`) as the default HTTP client, not `requests` or `urllib`. Use `httpx2.AsyncClient` in async code, and reuse a client rather than making one-off calls.

## 6. Testing

- Write tests before the code. Agree on the contract with the user first: inputs, outputs, error cases and edge cases. Then write tests that pin that contract down before any implementation starts. If the expected behavior is unclear, ask rather than guess.
- Each test must enforce the requested behavior: it should fail if that behavior breaks. Before keeping a test, check that a plausible bug or regression would make it fail.
- No tautological tests: no asserting that a mock returns what it was told to return, no re-deriving the expected value with the same logic as the code under test, and no tests that only check that code runs without raising. A test that passes even when the behavior is broken is worse than no test, so delete it rather than keep it.
- Test behavior through public interfaces, not implementation details, so refactors don't break tests that should still pass.
- Use `pytest`. Test functions are typed (`-> None`) like everything else.

## Example

```python
from collections.abc import Sequence
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class LineItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    sku: str
    quantity: Annotated[int, Field(gt=0)]
    unit_price_cents: Annotated[int, Field(ge=0)]


class Invoice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    items: tuple[LineItem, ...]
    total_cents: int


def build_invoice(items: Sequence[LineItem]) -> Invoice:
    """Total a set of line items into an invoice."""
    total = sum(item.quantity * item.unit_price_cents for item in items)
    return Invoice(items=tuple(items), total_cents=total)
```
