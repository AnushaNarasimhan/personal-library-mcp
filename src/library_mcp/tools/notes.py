"""search_notes, get_book_notes (read) and add_note (write) over notes/notes_fts.

`find_notes`, `list_book_notes`, and `create_note` hold the actual query logic and
are tested directly (tests/unit_tests/test_tools_notes.py); the `@mcp.tool()`
closures below are thin wrappers that open a connection and delegate to them.

`add_note` only exists at all when notes_write is on (docs/threat-model.md §4) — its
text length bound comes from the user's own config at registration time, not a fixed
constant, so register_write_tools builds the Annotated type dynamically.
"""

import sqlite3
from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from library_mcp.db import connect
from library_mcp.tools.books import fetch_book

# Hard caps from docs/project-plan.md's tool table (step 4) — never raised per-call.
SEARCH_NOTES_MAX_LIMIT = 20
SEARCH_NOTES_SNIPPET_MAX_CHARS = 300
GET_BOOK_NOTES_MAX_LIMIT = 50


def _escape_fts_query(query: str) -> str:
    """Wrap `query` as a literal FTS5 phrase.

    Without this, a query like "focus OR" is an incomplete FTS5 boolean
    expression and raises a syntax error instead of matching literally; quoting
    the whole string makes every character — `AND`/`OR`/`NOT`, `"`, `*`, `:` —
    literal content to search for rather than FTS5 query syntax.
    """
    return '"' + query.replace('"', '""') + '"'


def _truncate(text: str, max_chars: int) -> str:
    """Hard-cap `text` to `max_chars`, with a trailing ellipsis when cut."""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def find_notes(
    conn: sqlite3.Connection, query: str, limit: int, *, book_id: int | None = None
) -> dict:
    """Full-text search over notes, returning snippets capped at 300 chars.

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        query: Text to search for, matched as a literal phrase (see
            `_escape_fts_query`) rather than parsed as an FTS5 boolean expression.
        limit: Maximum rows to return; must be between 1 and
            `SEARCH_NOTES_MAX_LIMIT`.
        book_id: Optional, restricts the search to one book.

    Returns:
        `{"results": [...], "truncated": bool}`. Each result holds `id`,
        `book_id`, `source`, `created_at`, and a `snippet` — never the full note
        text, so a single match can't blow past the response-size bound; see
        docs/threat-model.md §5.2.

    Raises:
        ToolError: If `query` is empty, `limit` is outside its range, or
            `book_id` is given and isn't positive.
    """
    if not query:
        raise ToolError("query must not be empty")
    if not (1 <= limit <= SEARCH_NOTES_MAX_LIMIT):
        raise ToolError(f"limit must be between 1 and {SEARCH_NOTES_MAX_LIMIT}, got {limit}")
    if book_id is not None and book_id <= 0:
        raise ToolError(f"book_id must be positive, got {book_id}")

    sql = (
        "SELECT notes.id, notes.book_id, notes.source, notes.created_at, "
        "snippet(notes_fts, 0, '', '', '…', 20) "
        "FROM notes_fts JOIN notes ON notes.id = notes_fts.rowid "
        "WHERE notes_fts MATCH ?"
    )
    params: list[object] = [_escape_fts_query(query)]
    if book_id is not None:
        sql += " AND notes.book_id = ?"
        params.append(book_id)
    sql += " ORDER BY rank LIMIT ?"
    params.append(limit + 1)

    rows = conn.execute(sql, params).fetchall()
    truncated = len(rows) > limit
    results = [
        {
            "id": row[0],
            "book_id": row[1],
            "source": row[2],
            "created_at": row[3],
            "snippet": _truncate(row[4], SEARCH_NOTES_SNIPPET_MAX_CHARS),
        }
        for row in rows[:limit]
    ]
    return {"results": results, "truncated": truncated}


def list_book_notes(conn: sqlite3.Connection, book_id: int, limit: int) -> dict:
    """List notes for one book, most recent first.

    Unlike `find_notes`, this returns full note text rather than a snippet — it's
    meant for reading everything written about one book, not for a bounded search
    across the whole library; the plan caps it by row count (≤ 50) instead.
    Returns an empty result (not an error) for an unknown `book_id`: this is a
    bounded list query, and "no matching rows" is a normal result here — contrast
    with `fetch_book`/`set_status`/`create_note`, which must error on an unknown
    book_id because each of those resolves to exactly one thing.

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        book_id: The book to list notes for.
        limit: Maximum rows to return; must be between 1 and
            `GET_BOOK_NOTES_MAX_LIMIT`.

    Returns:
        `{"results": [...], "truncated": bool}`.

    Raises:
        ToolError: If `book_id` isn't positive, or `limit` is outside its range.
    """
    if book_id <= 0:
        raise ToolError(f"book_id must be positive, got {book_id}")
    if not (1 <= limit <= GET_BOOK_NOTES_MAX_LIMIT):
        raise ToolError(f"limit must be between 1 and {GET_BOOK_NOTES_MAX_LIMIT}, got {limit}")

    rows = conn.execute(
        "SELECT id, book_id, text, source, created_at FROM notes "
        "WHERE book_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
        (book_id, limit + 1),
    ).fetchall()
    truncated = len(rows) > limit
    results = [
        {"id": row[0], "book_id": row[1], "text": row[2], "source": row[3], "created_at": row[4]}
        for row in rows[:limit]
    ]
    return {"results": results, "truncated": truncated}


def create_note(conn: sqlite3.Connection, book_id: int, text: str, *, max_note_length: int) -> dict:
    """Add a note to a book, recorded with source "assistant".

    Does not dedupe against existing notes. Unlike `set_status` (one current
    value per day), notes form an append-only log where the same text added
    twice can be a legitimate separate entry — e.g. copying the same highlight on
    two different passes through a book — so there's no natural key to collapse
    on, and this function doesn't invent one.

    Args:
        conn: An open connection, as returned by `library_mcp.db.connect`.
        book_id: The book to attach the note to.
        text: The note's content.
        max_note_length: From `AppConfig.limits.max_note_length`.

    Returns:
        A dict with `id`, `book_id`, `text`, `source`, and `created_at`.

    Raises:
        ToolError: If `book_id` isn't positive or unknown, `text` is empty, or
            `text` exceeds `max_note_length`.
    """
    fetch_book(conn, book_id)  # raises ToolError for an invalid or unknown book_id
    if not text:
        raise ToolError("text must not be empty")
    if len(text) > max_note_length:
        raise ToolError(f"text must be at most {max_note_length} characters, got {len(text)}")

    cursor = conn.execute(
        "INSERT INTO notes (book_id, text, source) VALUES (?, ?, 'assistant')",
        (book_id, text),
    )
    conn.commit()

    row = conn.execute(
        "SELECT id, book_id, text, source, created_at FROM notes WHERE id = ?",
        (cursor.lastrowid,),
    ).fetchone()
    return {"id": row[0], "book_id": row[1], "text": row[2], "source": row[3], "created_at": row[4]}


def register_read_tools(mcp: MCPServer, db_path: Path) -> None:
    """Attach search_notes and get_book_notes to `mcp`. Call only when notes_read is on."""

    @mcp.tool()
    def search_notes(
        query: Annotated[str, Field(min_length=1, max_length=200)],
        book_id: Annotated[int, Field(gt=0)] | None = None,
        limit: Annotated[int, Field(ge=1, le=SEARCH_NOTES_MAX_LIMIT)] = 10,
    ) -> dict:
        """Full-text search over notes, returning snippets capped at 300 chars."""
        with connect(db_path) as conn:
            return find_notes(conn, query, limit, book_id=book_id)

    @mcp.tool()
    def get_book_notes(
        book_id: Annotated[int, Field(gt=0)],
        limit: Annotated[int, Field(ge=1, le=GET_BOOK_NOTES_MAX_LIMIT)] = 20,
    ) -> dict:
        """List notes for one book, capped at 50 rows."""
        with connect(db_path) as conn:
            return list_book_notes(conn, book_id, limit)


def register_write_tools(mcp: MCPServer, db_path: Path, *, max_note_length: int) -> None:
    """Attach add_note to `mcp`. Call only when notes_write is on.

    Args:
        mcp: The server to attach the tool to.
        db_path: SQLite database to write into.
        max_note_length: From `AppConfig.limits.max_note_length`; bounds `text` below.
    """
    note_text_type = Annotated[str, Field(min_length=1, max_length=max_note_length)]

    @mcp.tool()
    def add_note(book_id: Annotated[int, Field(gt=0)], text: note_text_type) -> dict:
        """Add a note to a book. Off by default; see docs/threat-model.md §4."""
        with connect(db_path) as conn:
            return create_note(conn, book_id, text, max_note_length=max_note_length)
