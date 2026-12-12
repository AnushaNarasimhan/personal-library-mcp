"""Tests for how `set_status` chooses the event date (fix 7).

The date is the machine's local calendar date, taken from an aware clock, so the
event lands on the day the user actually experienced rather than a UTC date. A
caller (or test) may pin the date explicitly via `on`.
"""

import datetime as dt

from library_mcp.db import connect
from library_mcp.tools.books import ReadingStatus, set_status


def _seed_book(db_path) -> int:
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO books (title, author, identity_key) VALUES (?, ?, ?)",
            ("Deep Work", "Cal Newport", "title_author:deep work|cal newport"),
        )
        conn.commit()
        return conn.execute("SELECT id FROM books").fetchone()[0]


def test_set_status_uses_explicit_date_when_given(tmp_path):
    db_path = tmp_path / "library.db"
    book_id = _seed_book(db_path)

    with connect(db_path) as conn:
        result = set_status(conn, book_id, ReadingStatus.READING, on=dt.date(2024, 3, 5))

    assert result["event_date"] == "2024-03-05"


def test_set_status_defaults_to_local_calendar_date(tmp_path):
    db_path = tmp_path / "library.db"
    book_id = _seed_book(db_path)

    with connect(db_path) as conn:
        result = set_status(conn, book_id, ReadingStatus.READ)

    assert result["event_date"] == dt.datetime.now().astimezone().date().isoformat()
