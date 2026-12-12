# Project Plan

Comments throughout this codebase (and `docs/threat-model.md`, `evals/README.md`,
`tests/integration_tests/README.md`) cite "the project plan's step N" or "the project
plan's tool table" as the reason behind a design choice — a hard per-call cap, why the
import layer is pluggable, why the threat model was written before any tool, why
migrations are forward-only. This document is that plan: it reconstructs, from the
delivered code and its own in-place citations, the six build steps those comments
already number. Steps 1, 2, and 6 are cited by number in multiple places; 3–5 are the
intervening phases the shipped structure implies, included here so the full sequence
resolves to something real instead of a dangling reference.

## Steps

1. **Write the threat model first.** `docs/threat-model.md` exists before any tool is
   implemented — assets, trust boundaries, and accepted residual risks are decided once,
   and every tool's behavior is checked against that document rather than against
   whatever seemed reasonable while writing the tool.

2. **Build a pluggable import layer.** One format per source — Goodreads CSV, StoryGraph
   CSV, Kindle `My Clippings.txt`, a folder of Markdown notes
   (`src/library_mcp/importers/`) — each implementing the same `import_file` contract
   (`importers/base.py`). Every importer must be idempotent (re-running it after a
   partial failure produces zero new `imported` rows, and `updated` counts only rows whose
   stored values actually changed) and must check import paths before reading them: a
   Markdown folder walk stays inside the folder given, and a single-file import refuses
   symlinks, per `docs/threat-model.md` §5.6. StoryGraph exists
   specifically to prove the import layer is pluggable, not just sized for one source.

3. **Build the storage layer.** A single SQLite file, forward-only schema migrations
   keyed by `schema_version` (`src/library_mcp/db.py`'s `_MIGRATIONS`), opened in WAL
   mode so a reader (the running MCP server) and a writer (an import) don't block each
   other (`docs/threat-model.md` §5.7). Adding a migration never edits an existing
   `_MIGRATIONS` entry — append a new one keyed by the next `schema_version` instead;
   existing rows are never rewritten by a later migration.

4. **Build the read tools, each with a hard per-call cap.** This is "the tool table":

   | Tool | Module | Scope | Hard cap(s) |
   |---|---|---|---|
   | `search_books` | `tools/books.py` | `library_read` | `SEARCH_BOOKS_MAX_LIMIT = 25` |
   | `get_book` | `tools/books.py` | `library_read` | — (single row by id) |
   | `search_notes` | `tools/notes.py` | `notes_read` | `SEARCH_NOTES_MAX_LIMIT = 20`, `SEARCH_NOTES_SNIPPET_MAX_CHARS = 300` |
   | `get_book_notes` | `tools/notes.py` | `notes_read` | `GET_BOOK_NOTES_MAX_LIMIT = 50` |
   | `list_reading_history` | `tools/history.py` | `history_read` | `LIST_HISTORY_MAX_LIMIT = 100`, `LIST_HISTORY_MAX_RANGE_DAYS = 730` |
   | `get_reading_stats` | `tools/history.py` | `history_read` | aggregates only, never raw rows (`docs/threat-model.md` §5.2) |

   None of these caps is raised per-call — a caller asking for more gets truncation
   (`truncated: true`) or a `ToolError`, never a larger page.

5. **Build the write tools, gated by scope.** `add_note` (`tools/notes.py`) and
   `update_status` (`tools/books.py`) exist at all only when their scope
   (`notes_write`, `library_write`) is on in `config.toml` — enforced once, at server
   construction time in `server.py`, not inside each tool call
   (`docs/threat-model.md` §5.5), and `register_write_tools` is simply never called for
   a disabled scope rather than called and made to check a flag on every invocation.

6. **Verify it end to end, two ways.**
   - *Integration tests* (`tests/integration_tests/`, wired into CI): scope gating (a
     disabled scope's tools are genuinely absent, not just blocked), importer round
     trips (a real fixture export through the real importer into a real DB), no
     outbound network calls from the server itself, and a prompt-injection scenario
     (`docs/threat-model.md` §4).
   - *Evals* (`evals/`): natural-language prompts run through a real model with real
     tool access, scored for tool-selection accuracy and answer correctness against the
     seeded fixture DB — the only check in this project that exercises an actual model's
     behavior rather than asserting against a scripted call. See `evals/README.md` for
     the latest score and the two real bugs this step has caught.
