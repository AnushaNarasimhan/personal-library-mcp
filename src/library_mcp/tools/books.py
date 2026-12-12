"""search_books, get_book (read) and update_status (write) over the books table.

`fetch_book`, `find_books`, and `set_status` hold the actual query logic and are
tested directly (tests/unit_tests/test_tools_books.py and
test_tools_books_status.py); the `@mcp.tool()` closures below are thin wrappers
that open a connection and delegate to them.
"""

import datetime as dt
import sqlite3
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from library_mcp.db import connect

# Hard cap from docs/project-plan.md's tool table (step 4) — never raised per-call.
SEARCH_BOOKS_MAX_LIMIT = 25


class ReadingStatus(StrEnum):
    """The only statuses `update_status` and `list_reading_history` accept."""

    TO_READ = "to_read"
    READING = "reading"
    READ = "read"
    DNF = "dnf"


def _row_to_book(row: sqlite3.Row | tuple) -> dict:
    book_id, isbn, title, author = row
    return {"id": book_id, "isbn": isbn, "title": title, "author": author}


def fetch_book(conn: sqlite3.Connection, book_id: int) -> dict:
    """Fetch a single book record by id.

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        book_id: The book's primary key.

    Returns:
        A dict with `id`, `isbn`, `title`, and `author`.

    Raises:
        ToolError: If `book_id` isn't positive, or no book has that id. Raised as
            `ToolError` (not a bare exception) so the client sees this specific
            message rather than a generic crash — see the docstring on
            `mcp.server.mcpserver.exceptions.ToolError`.
    """
    if book_id <= 0:
        raise ToolError(f"book_id must be positive, got {book_id}")

    row = conn.execute(
        "SELECT id, isbn, title, author FROM books WHERE id = ?", (book_id,)
    ).fetchone()
    if row is None:
        raise ToolError(f"no book with id {book_id}")
    return _row_to_book(row)


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards so a literal `%`/`_` in a query stays literal."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def find_books(conn: sqlite3.Connection, query: str, limit: int) -> dict:
    """Search books by title or author.

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        query: Substring to match against title or author, case-insensitively.
        limit: Maximum rows to return; must be between 1 and
            `SEARCH_BOOKS_MAX_LIMIT`.

    Returns:
        `{"results": [...], "truncated": bool}`. `truncated` is True when more rows
        matched than `limit` allowed, so the caller knows the result was cut rather
        than exhaustive — see docs/threat-model.md §5.2.

    Raises:
        ToolError: If `query` is empty, or `limit` is outside its allowed range.
    """
    if not query:
        raise ToolError("query must not be empty")
    if not (1 <= limit <= SEARCH_BOOKS_MAX_LIMIT):
        raise ToolError(f"limit must be between 1 and {SEARCH_BOOKS_MAX_LIMIT}, got {limit}")

    pattern = f"%{_escape_like(query)}%"
    rows = conn.execute(
        "SELECT id, isbn, title, author FROM books "
        "WHERE title LIKE ? ESCAPE '\\' OR author LIKE ? ESCAPE '\\' "
        "ORDER BY title LIMIT ?",
        (pattern, pattern, limit + 1),
    ).fetchall()

    truncated = len(rows) > limit
    return {"results": [_row_to_book(row) for row in rows[:limit]], "truncated": truncated}


def register_read_tools(mcp: MCPServer, db_path: Path) -> None:
    """Attach search_books and get_book to `mcp`. Call only when library_read is on."""

    @mcp.tool()
    def search_books(
        query: Annotated[str, Field(min_length=1, max_length=200)],
        limit: Annotated[int, Field(ge=1, le=SEARCH_BOOKS_MAX_LIMIT)] = 10,
    ) -> dict:
        """Search books by title or author, returning at most 25 results."""
        with connect(db_path) as conn:
            return find_books(conn, query, limit)

    @mcp.tool()
    def get_book(book_id: Annotated[int, Field(gt=0)]) -> dict:
        """Fetch a single book record by id."""
        with connect(db_path) as conn:
            return fetch_book(conn, book_id)


def set_status(
    conn: sqlite3.Connection,
    book_id: int,
    status: ReadingStatus,
    *,
    on: dt.date | None = None,
) -> dict:
    """Record a reading status for `book_id` as a history event on one day.

    Upserts on `(book_id, event_date)`: calling this more than once for the same
    book on the same day overwrites that day's status rather than inserting a
    duplicate row, so the function is idempotent per this project's coding
    standard without discarding genuine day-to-day history (two calls a week
    apart still produce two events).

    The date defaults to the machine's local calendar date, taken from a
    timezone-aware clock so the event is dated the day the user is actually in,
    not the UTC day. Pass `on` to record the event for an explicit date instead
    (the MCP tool does not expose this; it exists so callers and tests can pin a day).

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        book_id: The book's primary key.
        status: One of the fixed ReadingStatus values.
        on: The event date to record; defaults to the local date right now.

    Returns:
        A dict with `id`, `book_id`, `status`, and `event_date` for the event.

    Raises:
        ToolError: If `book_id` isn't positive, or no book has that id.
    """
    fetch_book(conn, book_id)  # raises ToolError for an invalid or unknown book_id

    event_day = on if on is not None else dt.datetime.now().astimezone().date()
    event_date = event_day.isoformat()
    conn.execute(
        "INSERT INTO reading_events (book_id, status, event_date) VALUES (?, ?, ?) "
        "ON CONFLICT (book_id, event_date) DO UPDATE SET status = excluded.status",
        (book_id, status, event_date),
    )
    conn.commit()

    row = conn.execute(
        "SELECT id FROM reading_events WHERE book_id = ? AND event_date = ?",
        (book_id, event_date),
    ).fetchone()
    return {"id": row[0], "book_id": book_id, "status": status.value, "event_date": event_date}


def register_write_tools(mcp: MCPServer, db_path: Path) -> None:
    """Attach update_status to `mcp`. Call only when library_write is on."""

    @mcp.tool()
    def update_status(book_id: Annotated[int, Field(gt=0)], status: ReadingStatus) -> dict:
        """Change a book's reading status to one of the fixed enum values."""
        with connect(db_path) as conn:
            return set_status(conn, book_id, status)
