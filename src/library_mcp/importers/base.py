"""Shared importer contract. See goodreads.py, storygraph.py, kindle.py, markdown.py."""

import sqlite3
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class ImportSummary:
    """Result of one import run, reported back to the CLI user.

    `skip_reasons` explains each skipped item. `warnings` explains items that were
    imported but with degraded data (e.g. a date that fell back to import time);
    they are not counted as skipped.
    """

    source: str
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    skip_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ImportSourceError(Exception):
    """An import path that can't be read safely, reported to the user as-is."""


def validate_import_file(path: Path) -> Path:
    """Return the resolved path of a single-file import, refusing unsafe inputs.

    A single-file importer has no containing directory to stay inside, so the
    check is that the path the user named is itself a regular file: a symlink is
    refused outright (its target could be anywhere on disk), as is anything that
    isn't a file (a directory, a device, a missing path).

    Raises:
        ImportSourceError: If `path` is a symlink or not a regular file.
    """
    if path.is_symlink():
        raise ImportSourceError(f"'{path.name}' is a symlink; import the real file instead")
    if not path.is_file():
        raise ImportSourceError(f"'{path}' is not a regular file")
    return path.resolve()


class Importer(ABC):
    """Base class for a single import source.

    Implementations must be idempotent: importing the same file twice should produce
    zero new `imported` rows on the second run, only `updated` ones where the source
    data actually changed — see docs/threat-model.md §5.6 and docs/project-plan.md's
    step 2. Import paths must be resolved and checked to stay within the directory
    the user pointed at, per docs/threat-model.md §5.6's path-traversal mitigation.
    """

    source_name: str

    @abstractmethod
    def import_file(self, path: Path, db_path: Path) -> ImportSummary:
        """Parse `path` and upsert its rows into the database at `db_path`."""
        raise NotImplementedError


def _find_existing_book(
    conn: sqlite3.Connection, identity_key: str, isbn: str | None, title: str, author: str
) -> tuple[int, str | None, str, str, str] | None:
    """Locate a book already in the DB as the same work as this import row.

    First by `identity_key`. Failing that, by exact title and author, but only when
    at most one side carries an ISBN: a book first seen without one (keyed by
    title/author) and later seen with one (or the reverse) is the same work, while
    two different ISBNs are two editions and must stay separate
    (docs/threat-model.md §2).

    Returns:
        `(id, isbn, identity_key, title, author)` for the stored row, or None.
    """
    columns = "SELECT id, isbn, identity_key, title, author FROM books"
    row = conn.execute(f"{columns} WHERE identity_key = ?", (identity_key,)).fetchone()
    if row is None:
        row = conn.execute(
            f"{columns} WHERE title = ? AND author = ? AND (isbn IS NULL OR ? IS NULL) "
            "ORDER BY id LIMIT 1",
            (title, author, isbn),
        ).fetchone()
    return None if row is None else (row[0], row[1], row[2], row[3], row[4])


def upsert_book(
    conn: sqlite3.Connection,
    identity_key: str,
    isbn: str | None,
    title: str,
    author: str,
    summary: ImportSummary,
) -> int:
    """Insert or update a book, recording the outcome on `summary`.

    Shared by every importer: each computes its own `identity_key` (via
    `library_mcp.db.compute_identity_key`) from whatever fields its source format
    gives it, then calls this to do the actual upsert the same way, so every
    source's "have I seen this book before" logic stays in one place.

    On a match, the stored row is updated only where something actually changed:
    - `updated` is incremented only for a real change; an identical re-import is a no-op.
    - An ISBN is never erased by an export that lacks one (the stored ISBN is kept).
    - The identity key is upgraded from title/author to ISBN when an ISBN first
      appears, so later imports find the same row by its ISBN.

    Returns:
        The book's `id` — new if this is the first time the work was seen,
        existing otherwise.
    """
    existing = _find_existing_book(conn, identity_key, isbn, title, author)
    if existing is not None:
        book_id, stored_isbn, stored_key, stored_title, stored_author = existing
        new_isbn = isbn or stored_isbn
        # Only an incoming ISBN can change the key; without one, keep what's stored.
        new_key = identity_key if isbn else stored_key
        if (new_isbn, new_key, title, author) != (
            stored_isbn,
            stored_key,
            stored_title,
            stored_author,
        ):
            conn.execute(
                "UPDATE books SET isbn = ?, identity_key = ?, title = ?, author = ?, "
                "updated_at = datetime('now') WHERE id = ?",
                (new_isbn, new_key, title, author, book_id),
            )
            summary.updated += 1
        return book_id

    cursor = conn.execute(
        "INSERT INTO books (isbn, title, author, identity_key) VALUES (?, ?, ?, ?)",
        (isbn, title, author, identity_key),
    )
    if cursor.lastrowid is None:
        raise RuntimeError("INSERT into books did not return a row id")
    summary.imported += 1
    return cursor.lastrowid


def upsert_reading_event(
    conn: sqlite3.Connection,
    book_id: int,
    status: str,
    event_date: str,
    rating: float | None,
) -> None:
    """Record one day's reading status/rating for `book_id`.

    Upserted on `(book_id, event_date)` — the same idempotency key `set_status`
    uses (tools/books.py), so re-importing unchanged source data is a no-op and
    re-importing changed data (a new rating, a shelf move) updates in place
    rather than appending a duplicate event.
    """
    conn.execute(
        "INSERT INTO reading_events (book_id, status, event_date, rating) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT (book_id, event_date) DO UPDATE SET "
        "status = excluded.status, rating = excluded.rating",
        (book_id, status, event_date, rating),
    )
