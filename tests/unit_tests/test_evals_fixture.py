"""Tests for evals/fixture.py's deterministic seed library.

These don't call any model or network — they confirm the fixture itself is
internally consistent (every note's book exists, ids are returned for every
seeded title) so a broken fixture shows up here, not as a mysterious
across-the-board eval failure.
"""

import datetime as dt

from evals.fixture import build_fixture_db
from library_mcp.db import connect
from library_mcp.tools.history import LIST_HISTORY_MAX_RANGE_DAYS, compute_reading_stats


def test_build_fixture_db_returns_an_id_for_every_book(tmp_path):
    db_path = tmp_path / "library.db"

    book_ids = build_fixture_db(db_path)

    assert "Deep Work" in book_ids
    assert "Dune" in book_ids
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    assert len(book_ids) == book_count


def test_build_fixture_db_gives_every_book_at_least_one_reading_event(tmp_path):
    db_path = tmp_path / "library.db"
    book_ids = build_fixture_db(db_path)

    with connect(db_path) as conn:
        for title, book_id in book_ids.items():
            count = conn.execute(
                "SELECT COUNT(*) FROM reading_events WHERE book_id = ?", (book_id,)
            ).fetchone()[0]
            assert count >= 1, f"{title!r} has no reading_events row"


def test_build_fixture_db_every_note_points_at_a_seeded_book(tmp_path):
    db_path = tmp_path / "library.db"
    book_ids = build_fixture_db(db_path)
    seeded_ids = set(book_ids.values())

    with connect(db_path) as conn:
        note_book_ids = {row[0] for row in conn.execute("SELECT book_id FROM notes")}

    assert note_book_ids <= seeded_ids


def test_build_fixture_db_is_idempotent(tmp_path):
    db_path = tmp_path / "library.db"
    first = build_fixture_db(db_path)
    second = build_fixture_db(db_path)

    assert first == second
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    assert book_count == len(first)


def test_build_fixture_db_has_a_dnf_a_reading_and_a_to_read_book(tmp_path):
    """evals/cases.py has prompts for each of these statuses — if the fixture
    ever stopped seeding one, those cases would fail for a reason unrelated to
    the model being evaluated."""
    db_path = tmp_path / "library.db"
    build_fixture_db(db_path)

    with connect(db_path) as conn:
        statuses = {row[0] for row in conn.execute("SELECT status FROM reading_events")}

    assert {"dnf", "reading", "to_read", "read"} <= statuses


def test_build_fixture_db_known_year_stats_match_what_cases_py_expects(tmp_path):
    """A documented cross-check against evals/cases.py's stats_* cases — if
    the fixture data changes, this (not a live eval run) is where that drift
    should be caught."""
    db_path = tmp_path / "library.db"
    build_fixture_db(db_path)

    with connect(db_path) as conn:
        stats_2022 = compute_reading_stats(conn, 2022)
        stats_2023 = compute_reading_stats(conn, 2023)
        stats_2024 = compute_reading_stats(conn, 2024)
        stats_1999 = compute_reading_stats(conn, 1999)

    assert stats_2022["books_read"] == 3
    assert stats_2023["books_read"] == 3
    assert stats_2024["books_read"] == 3
    assert stats_1999["books_read"] == 0
    assert stats_1999["average_rating"] is None


def test_build_fixture_db_keeps_unpinned_statuses_inside_the_default_history_window(tmp_path):
    """'dnf'/'reading'/'to_read' have no particular year in evals/cases.py's
    prompts, so their event_date must stay recent relative to whenever this
    runs — not frozen at whatever date fixture.py happened to be written on —
    or list_reading_history's default 2-year window (no start/end given, see
    tools/history.py's resolve_date_range) would silently stop finding them
    years after this file was last touched."""
    db_path = tmp_path / "library.db"
    today = dt.date.today()
    build_fixture_db(db_path)

    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT status, event_date FROM reading_events WHERE status != 'read'"
        ).fetchall()

    assert rows, "expected at least one non-'read' reading event in the fixture"
    for status, event_date in rows:
        days_ago = (today - dt.date.fromisoformat(event_date)).days
        assert 0 <= days_ago < LIST_HISTORY_MAX_RANGE_DAYS, (
            f"{status!r} event dated {event_date} is outside the default history "
            f"window ({days_ago} days ago)"
        )
