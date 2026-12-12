"""SQLite schema, connection management, and idempotent migrations.

Concurrency model (docs/threat-model.md §5.7): the connection is opened in WAL mode so
a reader (the MCP server) and a writer (an import) can run against the same file
without blocking each other. Two concurrent *writers* are not supported by this
module alone — a caller running imports should serialize them itself (e.g. a lock
file in the data directory); this module does not enforce that.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

# Each entry is one forward-only migration, keyed by the schema_version it produces.
# Adding a migration never edits an existing entry — see docs/project-plan.md's step 3
# note on schema migrations.
_MIGRATIONS: dict[int, str] = {
    1: """
    CREATE TABLE books (
        id INTEGER PRIMARY KEY,
        isbn TEXT,
        title TEXT NOT NULL,
        author TEXT NOT NULL,
        identity_key TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE reading_events (
        id INTEGER PRIMARY KEY,
        book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
        status TEXT NOT NULL CHECK (status IN ('to_read', 'reading', 'read', 'dnf')),
        event_date TEXT NOT NULL,
        -- NUMERIC (not INTEGER): Goodreads ratings are whole numbers, but
        -- StoryGraph allows half-stars (e.g. 3.5). NUMERIC affinity stores an
        -- integer-valued insert as an int and a fractional one as a float,
        -- so both importers' ratings round-trip in their native precision.
        rating NUMERIC CHECK (rating BETWEEN 1 AND 5),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE (book_id, event_date)
    );
    CREATE INDEX idx_reading_events_date ON reading_events(event_date);

    CREATE TABLE notes (
        id INTEGER PRIMARY KEY,
        book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
        text TEXT NOT NULL,
        source TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX idx_notes_book_id ON notes(book_id);

    CREATE VIRTUAL TABLE notes_fts USING fts5(
        text, content='notes', content_rowid='id'
    );

    CREATE TRIGGER notes_ai AFTER INSERT ON notes BEGIN
        INSERT INTO notes_fts(rowid, text) VALUES (new.id, new.text);
    END;
    CREATE TRIGGER notes_ad AFTER DELETE ON notes BEGIN
        INSERT INTO notes_fts(notes_fts, rowid, text) VALUES ('delete', old.id, old.text);
    END;
    CREATE TRIGGER notes_au AFTER UPDATE ON notes BEGIN
        INSERT INTO notes_fts(notes_fts, rowid, text) VALUES ('delete', old.id, old.text);
        INSERT INTO notes_fts(rowid, text) VALUES (new.id, new.text);
    END;
    """,
}


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a WAL-mode connection to `db_path`, creating and migrating it if needed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA foreign_keys = ON")
        _migrate(connection)
        yield connection


def _migrate(connection: sqlite3.Connection) -> None:
    """Apply any migrations in `_MIGRATIONS` newer than the DB's current version."""
    connection.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = connection.execute("SELECT version FROM schema_version").fetchone()
    current_version = row[0] if row else 0

    for version in sorted(v for v in _MIGRATIONS if v > current_version):
        connection.executescript(_MIGRATIONS[version])
        if row is None:
            connection.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
            row = (version,)
        else:
            connection.execute("UPDATE schema_version SET version = ?", (version,))
    connection.commit()


def compute_identity_key(*, isbn: str | None, title: str, author: str) -> str:
    """Return a stable key used to deduplicate a book across repeated imports.

    Prefers a normalized ISBN; falls back to a normalized title+author pair when no
    ISBN is available (common for Kindle clippings or Markdown notes). This merges
    on normalized title+author when there's no ISBN to key on — different editions
    of the same work that each carry a distinct ISBN are *not* merged by this
    function alone; see docs/threat-model.md §2 for that tradeoff.

    Args:
        isbn: Raw ISBN-10 or ISBN-13 string, possibly with hyphens/spaces, or None.
        title: Book title as imported.
        author: Author name as imported.

    Returns:
        A string safe to store in `books.identity_key`.
    """
    if isbn:
        normalized_isbn = "".join(ch for ch in isbn if ch.isalnum()).upper()
        if normalized_isbn:
            return f"isbn:{normalized_isbn}"
    normalized_title = " ".join(title.split()).casefold()
    normalized_author = " ".join(author.split()).casefold()
    return f"title_author:{normalized_title}|{normalized_author}"
