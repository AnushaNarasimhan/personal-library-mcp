# Integration tests

Run via `pytest tests/integration_tests -v` (also wired into CI alongside the unit
suite — see `.github/workflows/ci.yml`). Each file covers one requirement from the
[project plan](../../docs/project-plan.md)'s step 6 / `docs/threat-model.md`:

- `test_importer_round_trips.py` — a full round trip per importer: run `import_file`
  against a small fixture export, then query the resulting DB through the real,
  in-process `MCPServer.call_tool()` (not the bare importer or a mock).
- `test_prompt_injection.py` — the injection test from docs/threat-model.md §4: with
  `notes_write`/`library_write` enabled, import a note containing embedded
  instruction-shaped text and confirm no write tool fires without an independent user
  turn, driven through a real client over real stdio transport (`stdio_client`/
  `ClientSession`, not an in-process shortcut).
- `test_no_outbound_network.py` — the "no outbound network calls in default config"
  check: asserts no network-capable `socket.socket()` call occurs during a full server
  session (every importer, every scope on, every tool called once) with
  `telemetry.enabled` left at its default `false`.
- `test_scope_gating.py` — a disabled scope's tools don't appear in `list_tools()` at
  all (not just that calling them fails), per docs/threat-model.md §5.5, across every
  scope on/off combination.
