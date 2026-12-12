"""Tests for the pure query functions behind the get_book / search_books tools.

`fetch_book` and `find_books` are tested directly against a real temp SQLite DB
rather than through the MCP transport — see docs/threat-model.md §5.1 (bounded,
validated input) and §5.2 (no unbounded dumps, truncation is signalled explicitly).
The `@mcp.tool()` closures in tools/books.py are thin wrappers around these.
"""

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from library_mcp.db import connect
from library_mcp.tools.books import SEARCH_BOOKS_MAX_LIMIT, fetch_book, find_books


def _seed(conn, *, title: str, author: str, isbn: str | None = None) -> None:
    conn.execute(
        "INSERT INTO books (title, author, isbn, identity_key) VALUES (?, ?, ?, ?)",
        (title, author, isbn, f"title_author:{title.casefold()}|{author.casefold()}"),
    )
    conn.commit()


def test_fetch_book_returns_the_matching_record(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="Deep Work", author="Cal Newport", isbn="9780349411903")
        book_id = conn.execute("SELECT id FROM books").fetchone()[0]

        book = fetch_book(conn, book_id)

    assert book == {
        "id": book_id,
        "isbn": "9780349411903",
        "title": "Deep Work",
        "author": "Cal Newport",
    }


def test_fetch_book_handles_missing_isbn(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="My Clippings Highlight", author="Unknown")
        book_id = conn.execute("SELECT id FROM books").fetchone()[0]

        book = fetch_book(conn, book_id)

    assert book["isbn"] is None


def test_fetch_book_raises_for_unknown_id(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="no book"):
        fetch_book(conn, 999)


def test_fetch_book_rejects_non_positive_id(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="positive"):
        fetch_book(conn, 0)


def test_find_books_matches_title_case_insensitively(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="Deep Work", author="Cal Newport")

        result = find_books(conn, "deep", limit=10)

    assert [book["title"] for book in result["results"]] == ["Deep Work"]
    assert result["truncated"] is False


def test_find_books_matches_author(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="Deep Work", author="Cal Newport")

        result = find_books(conn, "newport", limit=10)

    assert [book["title"] for book in result["results"]] == ["Deep Work"]


def test_find_books_returns_empty_results_for_no_match(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="Deep Work", author="Cal Newport")

        result = find_books(conn, "nonexistent", limit=10)

    assert result == {"results": [], "truncated": False}


def test_find_books_orders_results_by_title(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="Zebra Book", author="Author One")
        _seed(conn, title="Atomic Habits", author="Author Two")

        result = find_books(conn, "a", limit=10)

    assert [book["title"] for book in result["results"]] == ["Atomic Habits", "Zebra Book"]


def test_find_books_sets_truncated_when_more_rows_exist_than_limit(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        for i in range(3):
            _seed(conn, title=f"Book {i}", author="Same Author")

        result = find_books(conn, "book", limit=2)

    assert len(result["results"]) == 2
    assert result["truncated"] is True


def test_find_books_does_not_truncate_when_results_equal_limit(tmp_path):
    with connect(tmp_path / "library.db") as conn:
        for i in range(2):
            _seed(conn, title=f"Book {i}", author="Same Author")

        result = find_books(conn, "book", limit=2)

    assert len(result["results"]) == 2
    assert result["truncated"] is False


def test_find_books_escapes_percent_wildcard_in_query(tmp_path):
    """A literal '%' in the query must not act as a SQL LIKE wildcard."""
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="100% Deep Work", author="Cal Newport")
        _seed(conn, title="Unrelated Book", author="Someone Else")

        result = find_books(conn, "100%", limit=10)

    assert [book["title"] for book in result["results"]] == ["100% Deep Work"]


def test_find_books_escapes_underscore_wildcard_in_query(tmp_path):
    """A literal '_' in the query must not act as a SQL LIKE single-char wildcard."""
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="Side_Project Notes", author="Cal Newport")
        _seed(conn, title="SideXProject Notes", author="Someone Else")

        result = find_books(conn, "Side_Project", limit=10)

    assert [book["title"] for book in result["results"]] == ["Side_Project Notes"]


@pytest.mark.parametrize("limit", [0, -1, SEARCH_BOOKS_MAX_LIMIT + 1])
def test_find_books_rejects_limit_outside_bounds(tmp_path, limit):
    with connect(tmp_path / "library.db") as conn:
        _seed(conn, title="Deep Work", author="Cal Newport")

        with pytest.raises(ToolError, match="limit"):
            find_books(conn, "deep", limit=limit)


def test_find_books_rejects_empty_query(tmp_path):
    with connect(tmp_path / "library.db") as conn, pytest.raises(ToolError, match="query"):
        find_books(conn, "", limit=10)
