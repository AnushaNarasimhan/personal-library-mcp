"""Tests for base.upsert_book's change detection and identity handling (fixes 4 and 5).

- `updated` counts only rows whose stored values actually changed, so re-importing
  an unchanged export reports zero updates.
- A book first seen without an ISBN and later seen with one is adopted in place
  (same id, identity key upgraded), and vice versa: a book whose ISBN disappears
  from a later export is matched rather than duplicated.
- Two genuinely different editions (two different ISBNs) are never merged.
"""

import pytest

from library_mcp.db import compute_identity_key, connect
from library_mcp.importers.base import ImportSummary, upsert_book


def _upsert(db_path, *, isbn, title="Deep Work", author="Cal Newport") -> tuple[int, ImportSummary]:
    summary = ImportSummary(source="test")
    identity_key = compute_identity_key(isbn=isbn, title=title, author=author)
    with connect(db_path) as conn:
        book_id = upsert_book(conn, identity_key, isbn, title, author, summary)
        conn.commit()
    return book_id, summary


def _book_rows(db_path) -> list[tuple]:
    with connect(db_path) as conn:
        return conn.execute("SELECT id, isbn, identity_key FROM books ORDER BY id").fetchall()


def test_unchanged_reimport_reports_no_update(tmp_path):
    db_path = tmp_path / "library.db"
    first_id, first = _upsert(db_path, isbn="9781455586691")

    second_id, second = _upsert(db_path, isbn="9781455586691")

    assert second_id == first_id
    assert first.imported == 1
    assert second.imported == 0
    assert second.updated == 0


def test_changed_title_reports_update(tmp_path):
    db_path = tmp_path / "library.db"
    _upsert(db_path, isbn="9781455586691", title="Deep Work")

    _, summary = _upsert(db_path, isbn="9781455586691", title="Deep Work (Revised)")

    assert summary.updated == 1


def test_isbn_dropped_from_later_export_does_not_duplicate_book(tmp_path):
    db_path = tmp_path / "library.db"
    original_id, _ = _upsert(db_path, isbn="9781455586691")

    matched_id, summary = _upsert(db_path, isbn=None)

    assert matched_id == original_id
    assert summary.imported == 0
    rows = _book_rows(db_path)
    assert len(rows) == 1
    # The ISBN from the earlier export is kept rather than wiped by a sparser export.
    assert rows[0][1] == "9781455586691"


def test_book_first_seen_without_isbn_adopts_isbn_identity_later(tmp_path):
    db_path = tmp_path / "library.db"
    original_id, _ = _upsert(db_path, isbn=None)

    matched_id, summary = _upsert(db_path, isbn="9781455586691")

    assert matched_id == original_id
    assert summary.updated == 1
    rows = _book_rows(db_path)
    assert len(rows) == 1
    assert rows[0][2] == "isbn:9781455586691"


def test_different_editions_with_different_isbns_are_not_merged(tmp_path):
    db_path = tmp_path / "library.db"
    first_id, _ = _upsert(db_path, isbn="9781455586691")

    second_id, summary = _upsert(db_path, isbn="9780000000002")

    assert second_id != first_id
    assert summary.imported == 1
    assert len(_book_rows(db_path)) == 2


@pytest.mark.parametrize("isbn", [None, "9781455586691"])
def test_repeat_import_never_duplicates_a_book(tmp_path, isbn):
    db_path = tmp_path / "library.db"
    _upsert(db_path, isbn=isbn)

    _upsert(db_path, isbn=isbn)

    assert len(_book_rows(db_path)) == 1
