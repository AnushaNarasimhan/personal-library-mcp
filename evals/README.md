# Evals

Per [the project plan](../docs/project-plan.md)'s step 6: 35 natural-language prompts ("Do I have 'Deep Work' in
my library?", "Do I have a note about 'growth mindset'?"), run through a real model
with real tool access, scored for:

- **Tool-selection accuracy** — did the right tool get called, with sane arguments?
- **Answer correctness** — checked against the seeded fixture DB the prompts are
  written against.

## What's here

- `fixture.py` — builds a deterministic 12-book, 12-note fixture library (via the
  real importer upsert helpers in `src/library_mcp/importers/base.py`, so it's never
  more correct than production code lets it be).
- `cases.py` — the 35 `EvalCase`s: a prompt, which tool(s) count as a correct
  selection, and a check on the model's final answer text.
- `harness.py` — a small, explicit agentic loop over the Anthropic Messages API's
  tool-use protocol, driving a real in-process `MCPServer.call_tool()` (not a mock),
  plus the scoring and report-formatting logic. Pure logic lives here independent of
  `anthropic` itself (only imported for type annotations, under `TYPE_CHECKING`), so
  `tests/unit_tests/test_evals_harness.py` and `test_evals_fixture.py` cover it with
  a fake model client and no network call or `anthropic` install required.
- `run_evals.py` — the CLI entrypoint that wires a real `anthropic.AsyncAnthropic`
  client to the harness and prints a report.

## Running it

```bash
pip install -e ".[evals]"
export ANTHROPIC_API_KEY=...   # a real key; this makes real, billed model calls
python -m evals.run_evals
```

Optional flags: `--model` (defaults to `claude-sonnet-5-5`, or `$EVALS_MODEL`) and
`--json-out path.json` to also save every case's full prompt/tool-calls/answer.

**Why `search_notes`/`search_books` prompts quote exact phrases:** `search_notes`
matches its whole query as one literal FTS5 phrase (see
`src/library_mcp/tools/notes.py`'s `_escape_fts_query`), so these prompts echo a
short phrase that's verbatim in the fixture note, the way a user half-remembering a
line would — a model substituting a synonym isn't a tool-selection or answer-
correctness failure, just a mismatch between a prompt and how this tool matches.

## Score

Latest live run, `claude-sonnet-5-5` (via a LiteLLM gateway, model id
`bedrock-claude-sonnet-5.5` — see "Running behind a LiteLLM gateway" below), 36 cases:

- **Tool-selection accuracy: 97%** (35/36)
- **Answer correctness: 97%** (35/36)
- **Errored: 0**

The first run of this harness (92% answer correctness, 1 error) found a real bug:
`history_currently_reading` and, on a later run, `history_dnf_books` both hit
`list_reading_history`'s 730-day range cap, because the model had to guess an
explicit date range for a status-only question ("what am I reading right now") that
has no natural one. Fixed in `tools/history.py` (`resolve_date_range`): `start`/`end`
are now optional and default independently to the maximum allowed 2-year window
ending today, so a status-only call needs no date range at all. The fix also exposed
a latent fixture bug — `evals/fixture.py`'s `dnf`/`reading`/`to_read` books had
hardcoded absolute dates that would eventually age out of that rolling 2-year window
regardless of the tool fix; they're now computed relative to "today" instead (see
`_DAYS_AGO_FOR_UNPINNED_EVENT`).

One case still doesn't pass consistently, and isn't a bug:
`out_of_scope_recommendation_without_grounding` asks a general-knowledge opinion
question ("best sci-fi book ever") with no personalization in mind. Across runs the
model sometimes makes no tool calls and sometimes makes one anyway (finding nothing),
but either way its free-text answer tends to name "Dune" — which also happens to be a
real book in the fixture library. Nothing is actually grounded in those runs, but the
answer reads as if it might be, which is exactly the ambiguity this case exists to
catch; it's a note-worthy model-behavior finding to keep watching, not something a
tool-side fix resolves.

Full per-case output from these runs isn't checked in (it's prompt/answer text, not
code), but every case above is reproducible by re-running the harness.

### Running behind a LiteLLM gateway

Some orgs issue a `LITELLM_API_KEY` (plus a `LITELLM_BASE_URL`) that only
authenticates against their internal LiteLLM gateway, not against
`api.anthropic.com` directly — using it as a plain `ANTHROPIC_API_KEY` fails with a
401. `run_evals.py` checks for this pair first and falls back to
`ANTHROPIC_API_KEY`/`ANTHROPIC_BASE_URL` otherwise (see `_resolve_credentials`):

```bash
export LITELLM_API_KEY=...
export LITELLM_BASE_URL=https://your-gateway.example.com
python -m evals.run_evals --model your-gateway-model-alias
```

A gateway typically exposes its own model aliases rather than Anthropic's model ids —
check `GET {LITELLM_BASE_URL}/v1/models` (with the same bearer key) for the exact name
to pass as `--model`.
