# Contributing to Library MCP

Thank you for your interest in improving Library MCP. This project is a local-first MCP
server for querying your own reading history, so contributions are judged first on
privacy and safety, then on code quality. Please read this guide and
[docs/threat-model.md](docs/threat-model.md) before you start on anything that touches
data, scopes, or the network.

## Ground rules

- **Local-first and no network by default.** The server must not make outbound network
  calls in its default configuration. Telemetry is off by default and any change that
  reopens that guarantee needs a documented threat-model update
  (see [docs/threat-model.md](docs/threat-model.md) §5.4).
- **Scopes are enforced.** A disabled scope's tools must not be registered at all, not
  merely fail when called (threat model §5.5).
- **Never log user content by default.** The audit log records what was requested, when,
  and how many results came back. Note and query text are redacted unless debug logging
  is explicitly enabled (threat model §5.3).
- **No secrets in the repository.** Use environment variables or the system keychain.
  Per-machine files such as `.mcp.json` are git-ignored; edit `.mcp.json.example` instead.
- **Treat imported content as untrusted.** Notes and highlights may contain
  instruction-shaped text. Prompt-injection protections are described in threat model §4.

## Getting set up

Requirements: Python 3.11 or newer and Git.

```bash
git clone <repository-url> library-mcp
cd library-mcp
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,evals]"
```

The `evals` extra installs the Anthropic SDK. It is only needed for the evaluation harness
and for type checking that harness (CI installs it for that reason).

## Running the checks

CI runs every check below on Python 3.11 and 3.12. Run them locally before you push:

```bash
ruff check src tests evals          # lint
ruff format --check src tests evals # formatting (use `ruff format` to fix)
mypy src tests evals                # type checking
pytest tests/unit_tests -v          # unit tests
pytest tests/integration_tests -v   # integration tests (stdio transport, scope gating, etc.)
pip-audit                           # dependency vulnerability audit
```

All of these must pass. A PR that fails any of them will not be merged.

The live evaluation suite makes billed model calls, so it is not part of CI. See
[evals/README.md](evals/README.md) before running it.

## Project layout

| Path | Contents |
|------|----------|
| `src/library_mcp/` | The server, CLI, config, database, audit logging, and tools |
| `src/library_mcp/importers/` | Goodreads, StoryGraph, Kindle, and Markdown importers |
| `src/library_mcp/tools/` | MCP tool implementations (books, history, notes) |
| `tests/unit_tests/` | Unit tests, one module per component |
| `tests/integration_tests/` | End-to-end tests over the real server and transport (see its README) |
| `evals/` | Natural-language evaluation cases and harness |
| `docs/` | Project plan, threat model, and unit-test guidelines |

## Coding standards

The detailed standards live in [CLAUDE.md](CLAUDE.md) and
[docs/python-unit-test-guidelines.md](docs/python-unit-test-guidelines.md). The most
important points:

- **Style:** PEP 8 via `ruff`, 100-character lines, `snake_case` for functions and
  variables, `PascalCase` for classes. Imports go at the top of the file. Any
  function-local import needs a comment explaining why.
- **Types:** Type hints on all function arguments and return values, including in tests.
  `mypy` must pass with no errors.
- **Idioms:** Use `pathlib.Path` for filesystem work, f-strings for formatting, `with` for
  resources, `@dataclass` for data containers, and `enum` for named constants. Avoid
  mutable default arguments.
- **Errors:** Catch specific exceptions, never bare `except:`. Use
  `contextlib.suppress()` only when ignoring an exception is intentional. Don't fail
  silently. Log unexpected conditions.
- **Output:** Don't use `print()` for operational output. `audit.py` uses `structlog`
  for machine-readable audit records. `cli.py` uses the standard `logging` module for
  human-facing output. Follow whichever pattern matches what your new module produces.
- **Docstrings:** Every function and class needs a short, clear docstring. Comment
  non-obvious logic and edge cases.
- **Idempotency:** Imports and any create-or-update path must be safe to re-run without
  creating duplicates.

## Writing tests

- Every feature and bug fix needs tests. For a bug fix, write a test that fails on the
  old behaviour first.
- Use pytest. Put unit tests in `tests/unit_tests/` and integration tests in
  `tests/integration_tests/`. Name files `test_*.py` and functions `test_*`.
- Prefer plain function-based tests. Use `@pytest.mark.parametrize` to remove
  duplication, and fixtures with descriptive names such as `valid_message`.
- Use `pytest-mock` or `monkeypatch`, not `unittest.mock`.
- Tests must be isolated from global state and environment variables, and must not
  depend on test order.
- Test the project's own logic and error handling. Don't write tests for standard-library
  behaviour or for mock configuration.
- Check both outputs and side effects (for example, rows written to the database or
  audit records). Prefer dictionary comparison for structured results.
- Mock external systems only when necessary, and patch at the import path the code under
  test uses.

## Security-sensitive changes

Before changing anything that touches authentication, credentials, scopes, the network,
the audit log, or imported content:

1. Read [docs/threat-model.md](docs/threat-model.md) and [SECURITY.md](SECURITY.md).
2. Say in your PR description which threat-model section the change affects.
3. Add or update integration tests that cover the new behaviour. Scope gating,
   prompt-injection, and no-outbound-network tests exist for this reason.
4. Validate input at the project's actual boundaries: CLI arguments, import file
   contents, and MCP tool arguments.

To report a vulnerability, do not open a public issue. Follow [SECURITY.md](SECURITY.md).

## Submitting changes

1. Open an issue first for anything larger than a small fix, so the approach can be
   agreed before you invest time.
2. Create a branch from `main`. Don't push directly to `main`.
3. Keep each PR focused on one change. Include tests and any documentation updates.
4. Make sure all the checks in [Running the checks](#running-the-checks) pass locally.
5. Open a pull request against `main`. In the description, explain what changed and why,
   how you tested it, and whether it touches the threat model or the default config.
6. CI must pass before review. A maintainer reviews every PR; expect feedback on
   correctness, privacy, and test coverage.

Force-pushes to shared branches are not allowed.

## Documentation

Update the README when user-visible behaviour changes: new tools, config options, import
formats, or privacy-relevant behaviour. Update `docs/threat-model.md` when a security
assumption or mitigation changes.

## License

By contributing, you agree that your contributions are licensed under the MIT License
in [LICENSE](LICENSE).
