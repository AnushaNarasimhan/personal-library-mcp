# **All generated code and tests must be production-ready, review-quality, and require no further manual improvement to meet the standards below.**

## Code & Test Quality Checklist
- [ ] Production-ready and review-quality
- [ ] Maximal branch and condition coverage (for tests), and robust error/edge case handling (for code)
- [ ] Idiomatic, modern, and maintainable Python
- [ ] Ready for CI and code review with no further manual improvement needed
- [ ] Consistent terminology, file naming, and structure
- [ ] All code and tests follow the detailed standards below

## What Not To Do
- Do NOT generate trivial or "minimum example" code or tests
- Do NOT skip edge cases or error handling
- Do NOT use non-idiomatic or legacy patterns
- Do NOT require manual improvement after generation
- Do NOT ignore any part of these instructions

# Python Code Standards

## General Code Quality

- All application logic must be robust, maintainable, and idiomatic.
- Always place all imports at the top of the file, except in rare cases where function-local
  imports are required (e.g., to avoid circular dependencies or for heavy, optional
  dependencies). Justify any function-local imports with a comment.
- Handle all expected and edge-case inputs gracefully.
- Use clear, concise docstrings and comments for all functions and classes.
- Prefer composition, clear separation of concerns, and single responsibility.
- Validate both output and side effects where applicable.
- Ensure all code integrates well with existing modules and follows project conventions.
- All code must strictly follow **PEP8**, including import order, whitespace, and line length
  (100 characters — see `[tool.ruff]` in `pyproject.toml`).
- Use `snake_case` for variables/functions, `PascalCase` for classes.
- Always use **type hints** for all function arguments and return values, even in scripts and
  tests.

## Idiomatic Python

Prefer modern Python features:
- Use `pathlib.Path` for all filesystem operations.
  - Use `.glob()` or `.rglob()` for file discovery.
  - Avoid `os.path`, `os.walk`, and `glob.glob` unless absolutely necessary.
- Use `ast` for parsing Python code (e.g., finding functions) — never use regex for code
  parsing.
- Use f-strings for all string formatting — avoid `%` and `.format()`.
- Use `@dataclass` for data containers instead of writing manual `__init__`, `__repr__`, etc.
- Use comprehensions and generator expressions (`[x for x in ...]`, `{k: v for ...}`, etc.) for
  concise iteration and construction.
- Use built-ins like `any()`, `all()`, `sum()`, `enumerate()`, `zip()`, and `sorted()` instead of
  manual loops.
- Use `with` statements for all resource management (e.g., file I/O, locks, a `sqlite3`
  connection).
- Use the walrus operator (`:=`) where it improves readability.
- Use structural pattern matching (`match`/`case`) for multi-branch logic.
- Prefer `enum.Enum`/`enum.StrEnum` for named constants.
- Use tuple/list unpacking and starred expressions for clean assignments.
- Use `collections` and `itertools` where appropriate (`defaultdict`, `Counter`, `namedtuple`,
  `groupby`, `chain`, etc.).
- Avoid mutable default arguments — use `None` and assign inside the function.

- Do not add shebang lines unless there is a documented, project-specific reason.
- `ruff` (`ruff check` and `ruff format`) is this project's linter and formatter — all code must
  pass both after generation; CI enforces this.
- All functions and classes must have clear, concise docstrings. For test functions, add
  docstrings only when they clarify complex scenarios or edge cases; simple, self-explanatory
  tests don't need one.
- Add comments for any non-obvious logic or edge cases.
- All resource creation/update functions must be idempotent.

## Logging & Error Handling

- Never use `print()` for operational output.
- This project deliberately uses two loggers, not one — that split is not an inconsistency to
  "fix" by forcing one everywhere:
  - `audit.py` uses `structlog` for the structured, machine-parseable audit trail written to
    `audit.log` (see `docs/threat-model.md` §5.3) — every tool call is logged there.
  - `cli.py` uses stdlib `logging` for human-readable console output (import summaries, server
    startup) — nothing there is meant to be parsed programmatically, so plain formatting is the
    right tool.
  - A new module logging structured, machine-consumed data should follow `audit.py`'s
    `structlog` pattern; one only printing human-facing CLI text should follow `cli.py`'s
    stdlib `logging` pattern.
- Log unexpected conditions to aid debugging.
- Handle exceptions gracefully and avoid silent failures.
- Catch specific exceptions, not bare `except:` blocks.
- Use `contextlib.suppress()` when ignoring known exceptions is intentional.

## Testing Standards

- pytest, configured in `pyproject.toml`'s `[tool.pytest.ini_options]` — never `pytest.ini`.
- Unit tests live in `tests/unit_tests/`; integration tests in `tests/integration_tests/` (see
  that folder's own README for what each file covers).
- Test files named `test_*.py`; test functions named `test_*`.
- Prefer function-based tests unless setup/teardown is needed. Use `@pytest.mark.parametrize`
  to reduce duplication.
- Use `pytest-mock`/`monkeypatch`, not `unittest.mock`.
- Use descriptive fixture names (e.g., `valid_message`, `empty_message`).
- Tests must be isolated from global state and environment variables.
- When testing state changes or error conditions, use the public API or documented workflow
  (e.g., call `delete()` instead of setting an internal flag directly). Only manipulate internal
  state for specific, documented edge cases.
- Maximize branch and condition coverage; cover edge cases and error conditions — but only ones
  that validate this project's own custom logic or error handling, not standard-library or
  mock-configuration behavior.
- Validate both output and side effects. Prefer dictionary comparison for structured output.
- Avoid: redundant assertions, overuse of mocks, order-dependent tests, asserting internal
  implementation unless necessary, and tests that don't increase branch/condition coverage or
  validate custom logic.
- `@pytest.mark.aws_integration` is declared in `pyproject.toml` for convention parity with
  other projects' suites — this project has no AWS-dependent tests, so nothing is currently
  marked with it.

### Mocking Guidelines

- When mocking a method, only assert the interaction (`assert_called()`,
  `assert_called_with()`) unless your code transforms or processes the return value.
- Avoid asserting a mock's return value unless it validates custom logic in your code, not just
  the mock's own configuration.
- Mock external systems only when necessary, patching at the import path used by the code under
  test.

## YAML Generation

Applies to `.github/workflows/*.yml` — the one place this project has YAML (its config format
is TOML; see `config.toml` in the README):
- Include comments for required and optional fields.
- Use environment variable placeholders in sample YAML.

## AI Usage Notes

- These rules apply across all AI-assisted workflows in this project, including PRD generation,
  task breakdowns, and test scaffolding.
- When generating new code or tests, follow modern, idiomatic, maintainable Python practices.
- For full test philosophy and advanced practices, see
  [python-unit-test-guidelines.md](./docs/python-unit-test-guidelines.md).

## Security

- Never commit secrets, tokens, API keys, or credentials — env vars or the system keychain
  only.
- Validate all inputs at this project's actual boundaries: CLI arguments, import file contents,
  and MCP tool call arguments (see `docs/threat-model.md`).
- Do not pipe remote content into a shell.
- Run `sage:security-awareness` before any change touching auth, credentials, scopes, or
  network-facing code — see `docs/threat-model.md` for this project's actual threat model and
  accepted residual risks.

## Workflow

- Use `superpowers:brainstorming` before adding any new feature or service.
- Use `superpowers:test-driven-development` for all features and bug fixes.
- Use `superpowers:systematic-debugging` before proposing any fix for unexpected behavior.
- Use `superpowers:verification-before-completion` before claiming work is done.
