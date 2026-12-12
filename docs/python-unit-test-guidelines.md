# Python Unit Test Guidelines

Advanced practices beyond the checklist in `CLAUDE.md`'s Testing Standards section —
this doc goes into *why*, with examples drawn from bugs this project's own test suite
has actually caught, rather than restating the checklist itself.

## Idempotency is a behavior to test, not assume

Every importer and every resource creation/update function in this project must be
idempotent (`CLAUDE.md`). That's not satisfied by a test that calls the function once
and checks the output — it's satisfied by a test that calls it *twice* against the same
state and asserts the second call changed nothing it shouldn't have:

```python
def test_import_goodreads_twice_produces_no_duplicate_books(tmp_path, goodreads_csv):
    first = import_file(goodreads_csv, db_path)
    second = import_file(goodreads_csv, db_path)

    assert first.imported > 0
    assert second.imported == 0  # nothing new on the second pass
    assert second.updated == 0  # unchanged source data is a true no-op
    with connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM books").fetchone()[0] == first.imported
```

A single-call test can't distinguish "idempotent" from "merely correct once."

## Fixtures that encode "now" age out silently

`evals/fixture.py` originally seeded its `dnf`/`reading`/`to_read` books with hardcoded
absolute dates. They had no particular calendar year in the prompts that exercise them,
so nothing was wrong on day one — but `list_reading_history`'s default query window is
a rolling two years ending *today*, and those dates eventually fell outside it. The
failure showed up as a live eval score drop, not a failing unit test, because no test
asserted the fixture stayed inside the window the tool actually uses by default.

The fix (`evals/fixture.py`'s `_DAYS_AGO_FOR_UNPINNED_EVENT`) computes those dates
relative to `dt.date.today()` at fixture-build time instead of hardcoding them, and
`tests/unit_tests/test_evals_fixture.py`'s
`test_build_fixture_db_keeps_unpinned_statuses_inside_the_default_history_window`
asserts it explicitly. The general rule: a fixture value whose correctness depends on
its relationship to "now" (not to a fixed calendar year a test is deliberately pinned
to) must be computed relative to "now" when the fixture is built, and that relationship
must be asserted by a test — not left to eventually show up as an unrelated-looking
failure years later.

## Mocking a method is not the same as validating your code

From `CLAUDE.md`'s Mocking Guidelines: assert the interaction unless your code
transforms the return value. In practice, the question to ask before adding an
assertion on a mock's return value is "does this assertion fail if *my* code has a bug,
or only if the mock is configured differently?" If swapping the mock's return value for
something else wouldn't make the test fail for a reason inside the code under test, the
assertion is testing the mock, not the code.

## A fixture library is only as correct as the production path that built it

`evals/fixture.py` seeds its deterministic library through the real importer upsert
helpers (`upsert_book`, `upsert_reading_event` in `importers/base.py`) rather than
hand-written `INSERT` statements. This means a bug in the production upsert path breaks
the fixture the same way it would break a real import, instead of the fixture silently
drifting from what production code actually does. Prefer this pattern whenever a
fixture represents state that production code is also responsible for producing.
