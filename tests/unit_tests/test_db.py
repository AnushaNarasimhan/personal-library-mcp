"""Tests for library_mcp.db: schema creation, migration idempotency, FTS, and the
import-identity key used to deduplicate books across repeated imports."""

import pytest

from library_mcp.db import compute_identity_key, connect


def _insert_book(conn, *, title: str, author: str, identity_key: str) -> int:
    conn.execute(
        "INSERT INTO books (title, author, identity_key) VALUES (?, ?, ?)",
        (title, author, identity_key),
    )
    conn.commit()
    row = conn.execute("SELECT id FROM books WHERE identity_key = ?", (identity_key,)).fetchone()
    return row[0]


def test_connect_creates_expected_tables(tmp_path):
    db_path = tmp_path / "library.db"

    with connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

    assert {"books", "reading_events", "notes", "schema_version"} <= tables


def test_connect_enables_wal_mode(tmp_path):
    db_path = tmp_path / "library.db"

    with connect(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]

    assert mode.lower() == "wal"


def test_connect_is_idempotent_across_repeated_opens(tmp_path):
    db_path = tmp_path / "library.db"

    with connect(db_path):
        pass
    with connect(db_path) as conn:
        version = conn.execute("SELECT version FROM schema_version").fetchone()[0]

    assert version == 1


def test_identity_key_unique_constraint_rejects_duplicate_import(tmp_path):
    db_path = tmp_path / "library.db"

    with connect(db_path) as conn:
        _insert_book(conn, title="Deep Work", author="Cal Newport", identity_key="isbn:123")
        with pytest.raises(Exception, match="UNIQUE"):
            _insert_book(conn, title="Deep Work", author="Cal Newport", identity_key="isbn:123")


def test_deleting_book_cascades_to_notes_and_reading_events(tmp_path):
    db_path = tmp_path / "library.db"

    with connect(db_path) as conn:
        book_id = _insert_book(
            conn, title="Deep Work", author="Cal Newport", identity_key="isbn:123"
        )
        conn.execute(
            "INSERT INTO notes (book_id, text, source) VALUES (?, 'note text', 'markdown')",
            (book_id,),
        )
        conn.execute(
            "INSERT INTO reading_events (book_id, status, event_date) "
            "VALUES (?, 'read', '2025-01-01')",
            (book_id,),
        )
        conn.commit()

        conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.commit()

        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0] == 0


def test_notes_fts_trigger_indexes_new_notes(tmp_path):
    db_path = tmp_path / "library.db"

    with connect(db_path) as conn:
        book_id = _insert_book(
            conn, title="Atomic Habits", author="James Clear", identity_key="isbn:456"
        )
        conn.execute(
            "INSERT INTO notes (book_id, text, source) "
            "VALUES (?, 'habit formation loop', 'kindle')",
            (book_id,),
        )
        conn.commit()

        matches = conn.execute(
            "SELECT rowid FROM notes_fts WHERE notes_fts MATCH 'habit'"
        ).fetchall()

    assert len(matches) == 1


def test_notes_fts_trigger_removes_deleted_notes_from_index(tmp_path):
    db_path = tmp_path / "library.db"

    with connect(db_path) as conn:
        book_id = _insert_book(
            conn, title="Atomic Habits", author="James Clear", identity_key="isbn:456"
        )
        conn.execute(
            "INSERT INTO notes (book_id, text, source) "
            "VALUES (?, 'habit formation loop', 'kindle')",
            (book_id,),
        )
        conn.commit()
        note_id = conn.execute("SELECT id FROM notes").fetchone()[0]

        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        conn.commit()

        matches = conn.execute(
            "SELECT rowid FROM notes_fts WHERE notes_fts MATCH 'habit'"
        ).fetchall()

    assert matches == []


@pytest.mark.parametrize(
    ("isbn", "title", "author", "expected"),
    [
        ("978-0-13-468599-1", "Some Book", "Some Author", "isbn:9780134685991"),
        (None, " The  Hobbit ", "J.R.R. Tolkien", "title_author:the hobbit|j.r.r. tolkien"),
        ("", "Deep Work", "Cal Newport", "title_author:deep work|cal newport"),
        ("---", "Deep Work", "Cal Newport", "title_author:deep work|cal newport"),
    ],
)
def test_compute_identity_key(isbn, title, author, expected):
    assert compute_identity_key(isbn=isbn, title=title, author=author) == expected


def test_compute_identity_key_normalizes_whitespace_and_case_for_fallback():
    key_one = compute_identity_key(isbn=None, title="Deep Work", author="Cal Newport")
    key_two = compute_identity_key(isbn=None, title="  DEEP   WORK  ", author="cal newport")

    assert key_one == key_two
