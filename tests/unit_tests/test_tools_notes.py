"""Tests for the pure query functions behind search_notes, get_book_notes, and
add_note.

`find_notes`, `list_book_notes`, and `create_note` are tested directly against a
real temp SQLite DB; the `@mcp.tool()` closures in tools/notes.py are thin wrappers
around them. See docs/threat-model.md §5.2 (bounded results, truncation signalled
explicitly) and §4 (notes are untrusted content once imported, though these tests
cover the storage/retrieval layer rather than injection itself).
"""

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from library_mcp.db import connect
from library_mcp.tools.notes import (
    GET_BOOK_NOTES_MAX_LIMIT,
    SEARCH_NOTES_MAX_LIMIT,
    SEARCH_NOTES_SNIPPET_MAX_CHARS,
    _escape_fts_query,
    _truncate,
    create_note,
    find_notes,
    list_book_notes,
)


def _seed_book(conn, *, title: str = "Deep Work", author: str = "Cal Newport") -> int:
    conn.execute(
        "INSERT INTO books (title, author, identity_key) VALUES (?, ?, ?)",
        (title, author, f"title_author:{title.casefold()}|{author.casefold()}"),
    )
    conn.commit()
    return conn.execute("SELECT id FROM books").fetchone()[0]


def _seed_note(conn, book_id: int, text: str, source: str = "kindle") -> int:
    conn.execute(
        "INSERT INTO notes (book_id, text, source) VALUES (?, ?, ?)",
        (book_id, text, source),
    )
    conn.commit()
    return conn.execute(
        "SELECT id FROM notes WHERE book_id = ? AND text = ?", (book_id, text)
    ).fetchone()[0]


# --- small pure helpers -----------------------------------------------------


def test_truncate_returns_text_unchanged_when_within_limit():
    assert _truncate("short snippet", 300) == "short snippet"


def test_truncate_cuts_and_adds_ellipsis_when_over_limit():
    text = "a" * 310
    result = _truncate(text, 300)
    assert len(result) == 300
    assert result.endswith("…")


def test_escape_fts_query_wraps_as_a_quoted_phrase():
    assert _escape_fts_query("habit formation") == '"habit formation"'


def test_escape_fts_query_escapes_embedded_quotes():
    assert _escape_fts_query('say "hi"') == '"say ""hi"""'


# --- find_notes --------------------------------------------------------------


def test_find_notes_matches_a_word_in_the_text(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_note(conn, book_id, "habit formation is the core loop of this book")

        result = find_notes(conn, "habit", limit=10)

    assert len(result["results"]) == 1
    assert result["results"][0]["book_id"] == book_id
    assert "snippet" in result["results"][0]
    assert result["truncated"] is False


def test_find_notes_filters_by_book_id(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_one = _seed_book(conn, title="Deep Work")
        book_two = _seed_book(conn, title="Atomic Habits")
        _seed_note(conn, book_one, "habit formation notes")
        _seed_note(conn, book_two, "habit formation notes")

        result = find_notes(conn, "habit", limit=10, book_id=book_two)

    assert len(result["results"]) == 1
    assert result["results"][0]["book_id"] == book_two


def test_find_notes_returns_empty_results_for_no_match(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_note(conn, book_id, "something unrelated entirely")

        result = find_notes(conn, "habit", limit=10)

    assert result == {"results": [], "truncated": False}


def test_find_notes_sets_truncated_when_more_matches_than_limit(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        for i in range(3):
            _seed_note(conn, book_id, f"habit note number {i}")

        result = find_notes(conn, "habit", limit=2)

    assert len(result["results"]) == 2
    assert result["truncated"] is True


def test_find_notes_snippet_never_exceeds_the_char_cap(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        long_text = "habit " + ("formation loop and keystone behaviors " * 20)
        _seed_note(conn, book_id, long_text)

        result = find_notes(conn, "habit", limit=10)

    assert len(result["results"][0]["snippet"]) <= SEARCH_NOTES_SNIPPET_MAX_CHARS


def test_find_notes_handles_a_boolean_keyword_in_the_query_without_crashing(tmp_path):
    """Without escaping, 'focus OR' is an incomplete FTS5 boolean expression and
    raises a syntax error instead of matching literally."""
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_note(conn, book_id, "I need to focus or I will fail this deadline")

        result = find_notes(conn, "focus OR", limit=10)

    assert len(result["results"]) == 1


def test_find_notes_rejects_empty_query(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="query"):
        find_notes(conn, "", limit=10)


@pytest.mark.parametrize("limit", [0, -1, SEARCH_NOTES_MAX_LIMIT + 1])
def test_find_notes_rejects_limit_outside_bounds(tmp_path, limit):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="limit"):
        find_notes(conn, "habit", limit=limit)


def test_find_notes_rejects_non_positive_book_id_filter(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="positive"):
        find_notes(conn, "habit", limit=10, book_id=0)


# --- list_book_notes ----------------------------------------------------------


def test_list_book_notes_returns_notes_most_recent_first(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        _seed_note(conn, book_id, "first note")
        conn.execute(
            "UPDATE notes SET created_at = '2020-01-01T00:00:00' WHERE text = 'first note'"
        )
        _seed_note(conn, book_id, "second note")
        conn.execute(
            "UPDATE notes SET created_at = '2024-01-01T00:00:00' WHERE text = 'second note'"
        )
        conn.commit()

        result = list_book_notes(conn, book_id, limit=10)

    assert [note["text"] for note in result["results"]] == ["second note", "first note"]


def test_list_book_notes_returns_empty_for_unknown_book_without_erroring(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        result = list_book_notes(conn, 999, limit=10)

    assert result == {"results": [], "truncated": False}


def test_list_book_notes_sets_truncated_when_more_rows_than_limit(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)
        for i in range(3):
            _seed_note(conn, book_id, f"note {i}")

        result = list_book_notes(conn, book_id, limit=2)

    assert len(result["results"]) == 2
    assert result["truncated"] is True


def test_list_book_notes_rejects_non_positive_book_id(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="positive"):
        list_book_notes(conn, 0, limit=10)


@pytest.mark.parametrize("limit", [0, -1, GET_BOOK_NOTES_MAX_LIMIT + 1])
def test_list_book_notes_rejects_limit_outside_bounds(tmp_path, limit):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)

        with pytest.raises(ToolError, match="limit"):
            list_book_notes(conn, book_id, limit=limit)


# --- create_note ---------------------------------------------------------------


def test_create_note_inserts_and_returns_the_record(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)

        note = create_note(conn, book_id, "a thought worth keeping", max_note_length=5000)

        assert note["book_id"] == book_id
        assert note["text"] == "a thought worth keeping"
        assert note["source"] == "assistant"
        row = conn.execute("SELECT COUNT(*) FROM notes WHERE book_id = ?", (book_id,)).fetchone()
        assert row[0] == 1


def test_create_note_allows_duplicate_text_as_separate_entries(tmp_path):
    """Notes are an append-only log; the same text added twice is two real notes,
    not a duplicate to be collapsed — unlike set_status, there's no natural key to
    dedupe on."""
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)

        create_note(conn, book_id, "same highlight", max_note_length=5000)
        create_note(conn, book_id, "same highlight", max_note_length=5000)

        row = conn.execute("SELECT COUNT(*) FROM notes WHERE book_id = ?", (book_id,)).fetchone()
        count = row[0]

    assert count == 2


def test_create_note_raises_for_unknown_book(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="no book"):
        create_note(conn, 999, "a note", max_note_length=5000)


def test_create_note_rejects_empty_text(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)

        with pytest.raises(ToolError, match="empty"):
            create_note(conn, book_id, "", max_note_length=5000)


def test_create_note_rejects_text_over_max_length(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        book_id = _seed_book(conn)

        with pytest.raises(ToolError, match="characters"):
            create_note(conn, book_id, "x" * 10, max_note_length=5)
