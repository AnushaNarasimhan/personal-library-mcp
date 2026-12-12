"""list_reading_history and get_reading_stats over the reading_events table.

`find_reading_events` and `compute_reading_stats` hold the actual query logic and
are tested directly (tests/unit_tests/test_tools_history.py); the `@mcp.tool()`
closures below are thin wrappers that open a connection and delegate to them.
"""

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from library_mcp.db import connect
from library_mcp.tools.books import ReadingStatus

# Hard caps from docs/project-plan.md's tool table (step 4) — never raised per-call.
LIST_HISTORY_MAX_LIMIT = 100
LIST_HISTORY_MAX_RANGE_DAYS = 365 * 2


def validate_date_range(start: dt.date, end: dt.date) -> None:
    """Raise ToolError if `start`..`end` is backwards or wider than 2 years.

    Kept as a standalone function (rather than inlined in the tool body) because
    it's the one piece of custom validation logic in this module worth testing on
    its own, independent of whatever the eventual query implementation looks like.
    Raises `ToolError` (not a bare exception) so the client sees this specific
    message rather than a generic crash — see tools/books.py's `fetch_book` for
    the same reasoning.
    """
    if end < start:
        raise ToolError("end date must not be before start date")
    if (end - start).days > LIST_HISTORY_MAX_RANGE_DAYS:
        raise ToolError(f"date range must not exceed {LIST_HISTORY_MAX_RANGE_DAYS} days")


def resolve_date_range(
    start: dt.date | None, end: dt.date | None, *, today: dt.date | None = None
) -> tuple[dt.date, dt.date]:
    """Fill in an omitted `start`/`end`, defaulting to the widest window the
    tool allows rather than requiring the caller to guess one.

    A status-only question like "what am I reading right now" has no natural
    date range at all — the caller can't know when a `reading` status last
    changed without already having queried for it. Without a default, a model
    calling this tool tends to probe with successively wider ranges until it
    exceeds `LIST_HISTORY_MAX_RANGE_DAYS` and gets a `ToolError` before ever
    getting an answer (observed in evals/cases.py's `history_currently_reading`
    case). Letting `start`/`end` default — each independently, so a caller can
    still pin just one side — means the common "no particular range in mind"
    case can never exceed the cap in the first place.

    Args:
        start: Inclusive range start, or `None` to default to `end` minus
            `LIST_HISTORY_MAX_RANGE_DAYS`.
        end: Inclusive range end, or `None` to default to `today`.
        today: Overrides "today" for deterministic tests; defaults to the real
            current date.

    Returns:
        `(start, end)` with every `None` replaced.
    """
    resolved_end = end if end is not None else (today or dt.date.today())
    resolved_start = (
        start
        if start is not None
        else resolved_end - dt.timedelta(days=LIST_HISTORY_MAX_RANGE_DAYS)
    )
    return resolved_start, resolved_end


def find_reading_events(
    conn: sqlite3.Connection,
    start: dt.date,
    end: dt.date,
    limit: int,
    *,
    status: ReadingStatus | None = None,
) -> dict:
    """List status-change events in `start`..`end` (inclusive), most recent first.

    Each event is joined with its book's title and author, since a bare book_id
    isn't useful on its own for "what did I read in 2025"-style questions.

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        start: Inclusive range start.
        end: Inclusive range end.
        limit: Maximum rows to return; must be between 1 and
            `LIST_HISTORY_MAX_LIMIT`.
        status: Optional, restricts to one status.

    Returns:
        `{"results": [...], "truncated": bool}`. Each result holds `event_id`,
        `book_id`, `title`, `author`, `status`, `event_date`, and `rating`
        (`None` when no rating was recorded for that event).

    Raises:
        ToolError: If the date range is invalid (see `validate_date_range`), or
            `limit` is outside its range.
    """
    validate_date_range(start, end)
    if not (1 <= limit <= LIST_HISTORY_MAX_LIMIT):
        raise ToolError(f"limit must be between 1 and {LIST_HISTORY_MAX_LIMIT}, got {limit}")

    sql = (
        "SELECT reading_events.id, reading_events.book_id, books.title, books.author, "
        "reading_events.status, reading_events.event_date, reading_events.rating "
        "FROM reading_events JOIN books ON books.id = reading_events.book_id "
        "WHERE reading_events.event_date BETWEEN ? AND ?"
    )
    params: list[object] = [start.isoformat(), end.isoformat()]
    if status is not None:
        sql += " AND reading_events.status = ?"
        params.append(status)
    sql += " ORDER BY reading_events.event_date DESC, reading_events.id DESC LIMIT ?"
    params.append(limit + 1)

    rows = conn.execute(sql, params).fetchall()
    truncated = len(rows) > limit
    results = [
        {
            "event_id": row[0],
            "book_id": row[1],
            "title": row[2],
            "author": row[3],
            "status": row[4],
            "event_date": row[5],
            "rating": row[6],
        }
        for row in rows[:limit]
    ]
    return {"results": results, "truncated": truncated}


def compute_reading_stats(conn: sqlite3.Connection, year: int) -> dict:
    """Aggregate reading stats for `year` — aggregates only, never raw rows.

    Returning only aggregates (not matched by any limit/pagination) is deliberate:
    it means this tool can't double as an unbounded-dump alternative to the
    capped `find_reading_events` — see docs/threat-model.md §5.2. Per-book ratings
    for "what did I rate highest" belong to `find_reading_events`, not here.

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        year: The calendar year to aggregate, matched against `event_date`'s
            leading four characters (an ISO "YYYY-MM-DD" string, as every
            `event_date` in this schema is).

    Returns:
        A dict with `year`, `books_read` (distinct books with a `read` event that
        year), `ratings_count`, `average_rating` (rounded to 2 places, or `None`
        if nothing was rated that year), and `status_counts` (a count for every
        `ReadingStatus` value, including zero for one with no events that year).

    Raises:
        ToolError: If `year` is outside the 1900-2100 range the tool accepts.
    """
    if not (1900 <= year <= 2100):
        raise ToolError(f"year must be between 1900 and 2100, got {year}")

    year_prefix = f"{year:04d}"

    status_counts = {status.value: 0 for status in ReadingStatus}
    for status, count in conn.execute(
        "SELECT status, COUNT(*) FROM reading_events "
        "WHERE substr(event_date, 1, 4) = ? GROUP BY status",
        (year_prefix,),
    ).fetchall():
        status_counts[status] = count

    books_read = conn.execute(
        "SELECT COUNT(DISTINCT book_id) FROM reading_events "
        "WHERE status = 'read' AND substr(event_date, 1, 4) = ?",
        (year_prefix,),
    ).fetchone()[0]

    ratings_count, average_rating = conn.execute(
        "SELECT COUNT(rating), AVG(rating) FROM reading_events "
        "WHERE rating IS NOT NULL AND substr(event_date, 1, 4) = ?",
        (year_prefix,),
    ).fetchone()

    return {
        "year": year,
        "books_read": books_read,
        "ratings_count": ratings_count,
        "average_rating": round(average_rating, 2) if average_rating is not None else None,
        "status_counts": status_counts,
    }


def register_read_tools(mcp: MCPServer, db_path: Path) -> None:
    """Attach list_reading_history and get_reading_stats to `mcp`."""

    @mcp.tool()
    def list_reading_history(
        start: dt.date | None = None,
        end: dt.date | None = None,
        status: ReadingStatus | None = None,
        limit: Annotated[int, Field(ge=1, le=LIST_HISTORY_MAX_LIMIT)] = 50,
    ) -> dict:
        """List status-change events in a date range, capped at 100 rows / 2 years.

        Omit start/end (either or both) to default to the maximum allowed
        2-year window ending today — the right choice for a status-only
        question like "what am I currently reading" where there's no
        particular date range in mind.
        """
        resolved_start, resolved_end = resolve_date_range(start, end)
        with connect(db_path) as conn:
            return find_reading_events(conn, resolved_start, resolved_end, limit, status=status)

    @mcp.tool()
    def get_reading_stats(year: Annotated[int, Field(ge=1900, le=2100)]) -> dict:
        """Return aggregate reading stats for a year — aggregates only, no raw rows."""
        with connect(db_path) as conn:
            return compute_reading_stats(conn, year)
