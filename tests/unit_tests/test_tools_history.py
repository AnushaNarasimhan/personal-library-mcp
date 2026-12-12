"""Tests for the pure query functions behind list_reading_history and
get_reading_stats.

`find_reading_events` and `compute_reading_stats` are tested directly against a
real temp SQLite DB, seeding reading_events rows directly (rather than through
`set_status`, which always dates its event "today") so tests can control exact
dates. See docs/threat-model.md §5.2: `compute_reading_stats` returns aggregates
only, never raw rows, precisely so it can't be used as an unbounded-dump
alternative to the capped `find_reading_events`.
"""

import datetime as dt

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from library_mcp.db import connect
from library_mcp.tools.books import ReadingStatus
from library_mcp.tools.history import (
    LIST_HISTORY_MAX_LIMIT,
    LIST_HISTORY_MAX_RANGE_DAYS,
    compute_reading_stats,
    find_reading_events,
    resolve_date_range,
)


def _seed_book(conn, *, title: str = "Deep Work", author: str = "Cal Newport") -> int:
    conn.execute(
        "INSERT INTO books (title, author, identity_key) VALUES (?, ?, ?)",
        (title, author, f"title_author:{title.casefold()}|{author.casefold()}"),
    )
    conn.commit()
    return conn.execute("SELECT id FROM books WHERE title = ?", (title,)).fetchone()[0]


def _seed_event(
    conn, book_id: int, status: str, event_date: str, rating: int | None = None
) -> None:
    conn.execute(
        "INSERT INTO reading_events (book_id, status, event_date, rating) VALUES (?, ?, ?, ?)",
        (book_id, status, event_date, rating),
    )
    conn.commit()


# --- find_reading_events -----------------------------------------------------


def test_find_reading_events_returns_events_with_book_info(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_event(conn, book_id, "read", "2025-06-15", rating=5)

        result = find_reading_events(conn, dt.date(2025, 1, 1), dt.date(2025, 12, 31), limit=50)

    assert result["results"] == [
        {
            "event_id": result["results"][0]["event_id"],
            "book_id": book_id,
            "title": "Deep Work",
            "author": "Cal Newport",
            "status": "read",
            "event_date": "2025-06-15",
            "rating": 5,
        }
    ]
    assert result["truncated"] is False


def test_find_reading_events_excludes_events_outside_the_range(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_event(conn, book_id, "read", "2024-12-31")
        _seed_event(conn, book_id, "read", "2026-01-01")

        result = find_reading_events(conn, dt.date(2025, 1, 1), dt.date(2025, 12, 31), limit=50)

    assert result["results"] == []


def test_find_reading_events_filters_by_status(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_event(conn, book_id, "to_read", "2025-01-01")
        _seed_event(conn, book_id, "read", "2025-06-01")

        result = find_reading_events(
            conn,
            dt.date(2025, 1, 1),
            dt.date(2025, 12, 31),
            limit=50,
            status=ReadingStatus.READ,
        )

    assert [event["status"] for event in result["results"]] == ["read"]


def test_find_reading_events_includes_none_rating_when_absent(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_event(conn, book_id, "reading", "2025-03-01")

        result = find_reading_events(conn, dt.date(2025, 1, 1), dt.date(2025, 12, 31), limit=50)

    assert result["results"][0]["rating"] is None


def test_find_reading_events_orders_most_recent_first(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_event(conn, book_id, "to_read", "2025-01-01")
        _seed_event(conn, book_id, "reading", "2025-06-01")
        _seed_event(conn, book_id, "read", "2025-12-01")

        result = find_reading_events(conn, dt.date(2025, 1, 1), dt.date(2025, 12, 31), limit=50)

    assert [event["event_date"] for event in result["results"]] == [
        "2025-12-01",
        "2025-06-01",
        "2025-01-01",
    ]


def test_find_reading_events_sets_truncated_when_more_rows_than_limit(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        for i in range(3):
            book_id = _seed_book(conn, title=f"Book {i}")
            _seed_event(conn, book_id, "read", f"2025-0{i + 1}-01")

        result = find_reading_events(conn, dt.date(2025, 1, 1), dt.date(2025, 12, 31), limit=2)

    assert len(result["results"]) == 2
    assert result["truncated"] is True


def test_find_reading_events_raises_for_invalid_date_range(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="end date"):
        find_reading_events(conn, dt.date(2025, 6, 1), dt.date(2025, 1, 1), limit=50)


@pytest.mark.parametrize("limit", [0, -1, LIST_HISTORY_MAX_LIMIT + 1])
def test_find_reading_events_rejects_limit_outside_bounds(tmp_path, limit):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="limit"):
        find_reading_events(conn, dt.date(2025, 1, 1), dt.date(2025, 12, 31), limit=limit)


# --- compute_reading_stats ----------------------------------------------------


def test_compute_reading_stats_counts_distinct_books_read_in_year(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_one = _seed_book(conn, title="Deep Work")
        book_two = _seed_book(conn, title="Atomic Habits")
        _seed_event(conn, book_one, "read", "2025-03-01")
        _seed_event(conn, book_two, "read", "2025-07-01")
        _seed_event(conn, book_two, "to_read", "2024-01-01")

        stats = compute_reading_stats(conn, 2025)

    assert stats["year"] == 2025
    assert stats["books_read"] == 2


def test_compute_reading_stats_computes_average_rating_from_rated_events_only(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_one = _seed_book(conn, title="Deep Work")
        book_two = _seed_book(conn, title="Atomic Habits")
        _seed_event(conn, book_one, "read", "2025-03-01", rating=4)
        _seed_event(conn, book_two, "read", "2025-07-01", rating=5)
        _seed_event(conn, book_one, "reading", "2025-01-01", rating=None)

        stats = compute_reading_stats(conn, 2025)

    assert stats["ratings_count"] == 2
    assert stats["average_rating"] == 4.5


def test_compute_reading_stats_status_counts_cover_every_status_even_when_zero(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_event(conn, book_id, "read", "2025-01-01")

        stats = compute_reading_stats(conn, 2025)

    assert stats["status_counts"] == {"to_read": 0, "reading": 0, "read": 1, "dnf": 0}


def test_compute_reading_stats_ignores_events_outside_the_year(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_event(conn, book_id, "read", "2024-12-31", rating=5)
        _seed_event(conn, book_id, "read", "2026-01-01", rating=1)

        stats = compute_reading_stats(conn, 2025)

    assert stats == {
        "year": 2025,
        "books_read": 0,
        "ratings_count": 0,
        "average_rating": None,
        "status_counts": {"to_read": 0, "reading": 0, "read": 0, "dnf": 0},
    }


def test_compute_reading_stats_returns_zeros_for_a_year_with_no_events(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        stats = compute_reading_stats(conn, 2019)

    assert stats["books_read"] == 0
    assert stats["ratings_count"] == 0
    assert stats["average_rating"] is None


@pytest.mark.parametrize("year", [1899, 2101])
def test_compute_reading_stats_rejects_year_outside_bounds(tmp_path, year):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="year"):
        compute_reading_stats(conn, year)


# --- resolve_date_range -------------------------------------------------------


def test_resolve_date_range_defaults_both_bounds_to_the_max_allowed_window():
    """Omitting both start and end should give the widest window the tool
    allows (ending today), not a ToolError — this is what lets a status-only
    question like "what am I reading right now" skip guessing a date range
    entirely, per docs/threat-model.md's "malformed rows/args are skipped, not
    a hard failure" spirit."""
    today = dt.date(2026, 6, 15)

    start, end = resolve_date_range(None, None, today=today)

    assert end == today
    assert (end - start).days == LIST_HISTORY_MAX_RANGE_DAYS


def test_resolve_date_range_defaults_end_to_today_when_only_start_given():
    today = dt.date(2026, 6, 15)

    start, end = resolve_date_range(dt.date(2026, 1, 1), None, today=today)

    assert start == dt.date(2026, 1, 1)
    assert end == today


def test_resolve_date_range_defaults_start_when_only_end_given():
    today = dt.date(2026, 6, 15)

    start, end = resolve_date_range(None, dt.date(2026, 1, 1), today=today)

    assert start == dt.date(2026, 1, 1) - dt.timedelta(days=LIST_HISTORY_MAX_RANGE_DAYS)
    assert end == dt.date(2026, 1, 1)


def test_resolve_date_range_passes_through_both_bounds_when_both_given():
    start, end = resolve_date_range(
        dt.date(2023, 1, 1), dt.date(2023, 12, 31), today=dt.date(2026, 6, 15)
    )

    assert (start, end) == (dt.date(2023, 1, 1), dt.date(2023, 12, 31))
