"""Tests for the pure query function behind the update_status tool.

`set_status` is tested directly against a real temp SQLite DB. It's write-scoped
(library_write) and only ever registered when that scope is on — see
docs/threat-model.md §5.5 — but the function itself has no scope awareness; that
gate lives entirely in server.py's decision to call `register_write_tools` at all.
"""

import datetime as dt

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from library_mcp.db import connect
from library_mcp.tools.books import ReadingStatus, set_status


def _seed(conn, *, title: str, author: str) -> int:
    conn.execute(
        "INSERT INTO books (title, author, identity_key) VALUES (?, ?, ?)",
        (title, author, f"title_author:{title.casefold()}|{author.casefold()}"),
    )
    conn.commit()
    return conn.execute("SELECT id FROM books").fetchone()[0]


def test_set_status_inserts_an_event_dated_today(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed(conn, title="Deep Work", author="Cal Newport")

        event = set_status(conn, book_id, ReadingStatus.READING)

        today = dt.date.today().isoformat()
        assert event == {
            "id": event["id"],
            "book_id": book_id,
            "status": "reading",
            "event_date": today,
        }
        row = conn.execute(
            "SELECT status, event_date FROM reading_events WHERE book_id = ?", (book_id,)
        ).fetchone()
        assert row == ("reading", today)


def test_set_status_is_idempotent_for_repeated_calls_the_same_day(tmp_path):
    """Calling this three times today for one book leaves exactly one event row,
    with the last status written — matching this project's standard that
    resource-creation/update functions be idempotent, without discarding genuine
    day-to-day history."""
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed(conn, title="Deep Work", author="Cal Newport")

        set_status(conn, book_id, ReadingStatus.TO_READ)
        set_status(conn, book_id, ReadingStatus.READING)
        set_status(conn, book_id, ReadingStatus.READ)

        rows = conn.execute(
            "SELECT status FROM reading_events WHERE book_id = ?", (book_id,)
        ).fetchall()

    assert rows == [("read",)]


def test_set_status_does_not_affect_other_books_or_other_days(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_one = _seed(conn, title="Deep Work", author="Cal Newport")
        book_two = _seed(conn, title="Atomic Habits", author="James Clear")

        set_status(conn, book_one, ReadingStatus.READING)
        set_status(conn, book_two, ReadingStatus.TO_READ)

        count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert count == 2


def test_set_status_raises_for_unknown_book(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="no book"):
        set_status(conn, 999, ReadingStatus.READ)


def test_set_status_rejects_non_positive_book_id(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="positive"):
        set_status(conn, 0, ReadingStatus.READ)
