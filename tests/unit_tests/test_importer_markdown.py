"""Tests for MarkdownImporter.import_file against a folder of note files.

Unlike the CSV/Kindle sources, a note file here is user-authored, not an app
export, so this importer defines its own small format: an optional front-matter
block (`title`/`author`/`isbn`/`status`/`rating`/`date`) plus a body whose
blank-line-separated paragraphs become that book's notes. One file is one book,
so (unlike Kindle) `summary.imported`/`updated`/`skipped` here count files/books,
the same as the CSV importers — see markdown.py's module docstring.
"""

from library_mcp.db import connect
from library_mcp.importers.markdown import MarkdownImporter


def _write(path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def _front_matter(**fields: str) -> str:
    lines = "\n".join(f"{key}: {value}" for key, value in fields.items())
    return f"---\n{lines}\n---\n"


def test_import_file_creates_a_book_from_front_matter(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(title="Deep Work", author="Cal Newport", isbn="9780349411903")
        + "\nSome thoughts on focus.\n",
    )
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.source == "markdown"
    assert summary.imported == 1
    assert summary.updated == 0
    assert summary.skipped == 0

    with connect(db_path) as conn:
        book = conn.execute("SELECT title, author, isbn FROM books").fetchone()
        note = conn.execute("SELECT text, source FROM notes").fetchone()

    assert book == ("Deep Work", "Cal Newport", "9780349411903")
    assert note == ("Some thoughts on focus.", "markdown")


def test_import_file_creates_a_reading_event_with_status_date_and_rating(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(
            title="Deep Work", author="Cal Newport", status="read", date="2023-05-12", rating="4.5"
        ),
    )
    db_path = tmp_path / "library.db"

    MarkdownImporter().import_file(vault, db_path)

    with connect(db_path) as conn:
        event = conn.execute("SELECT status, event_date, rating FROM reading_events").fetchone()

    assert event == ("read", "2023-05-12", 4.5)


def test_import_file_creates_no_reading_event_when_status_is_absent(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(vault / "deep-work.md", _front_matter(title="Deep Work", author="Cal Newport"))
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert event_count == 0


def test_import_file_skips_the_event_but_keeps_the_book_for_an_unknown_status(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(title="Deep Work", author="Cal Newport", status="paused", date="2023-05-12"),
    )
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.imported == 1
    assert any("status" in reason for reason in summary.skip_reasons)
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert book_count == 1
    assert event_count == 0


def test_import_file_skips_the_event_when_date_is_missing_or_unparseable(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(title="Deep Work", author="Cal Newport", status="read", date="not-a-date"),
    )
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert any("date" in reason for reason in summary.skip_reasons)
    with connect(db_path) as conn:
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert event_count == 0


def test_import_file_falls_back_to_filename_when_no_front_matter(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(vault / "Some Book - Jane Doe.md", "Just plain notes, no front matter at all.\n")
    db_path = tmp_path / "library.db"

    MarkdownImporter().import_file(vault, db_path)

    with connect(db_path) as conn:
        title, author = conn.execute("SELECT title, author FROM books").fetchone()

    assert title == "Some Book"
    assert author == "Jane Doe"


def test_import_file_falls_back_to_unknown_author_with_no_dash_in_filename(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(vault / "Untitled Thoughts.md", "Some notes.\n")
    db_path = tmp_path / "library.db"

    MarkdownImporter().import_file(vault, db_path)

    with connect(db_path) as conn:
        title, author = conn.execute("SELECT title, author FROM books").fetchone()

    assert title == "Untitled Thoughts"
    assert author == "Unknown"


def test_import_file_uses_the_last_dash_when_title_itself_contains_one(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(vault / "Some Book - A Novel - Jane Doe.md", "Notes.\n")
    db_path = tmp_path / "library.db"

    MarkdownImporter().import_file(vault, db_path)

    with connect(db_path) as conn:
        title, author = conn.execute("SELECT title, author FROM books").fetchone()

    assert title == "Some Book - A Novel"
    assert author == "Jane Doe"


def test_import_file_splits_body_into_multiple_notes_on_blank_lines(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(title="Deep Work", author="Cal Newport")
        + "\nFirst paragraph.\n\nSecond paragraph.\n\nThird paragraph.\n",
    )
    db_path = tmp_path / "library.db"

    MarkdownImporter().import_file(vault, db_path)

    with connect(db_path) as conn:
        texts = [row[0] for row in conn.execute("SELECT text FROM notes ORDER BY id")]

    assert texts == ["First paragraph.", "Second paragraph.", "Third paragraph."]


def test_import_file_treats_front_matter_only_file_as_having_no_notes(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(vault / "deep-work.md", _front_matter(title="Deep Work", author="Cal Newport"))
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert note_count == 0


def test_import_file_dedupes_identical_notes_on_a_repeated_import(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(title="Deep Work", author="Cal Newport") + "\nSame note text.\n",
    )
    db_path = tmp_path / "library.db"

    MarkdownImporter().import_file(vault, db_path)
    second = MarkdownImporter().import_file(vault, db_path)

    assert second.imported == 0
    assert second.updated == 0
    with connect(db_path) as conn:
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert note_count == 1


def test_import_file_recurses_into_subdirectories(tmp_path):
    vault = tmp_path / "vault"
    (vault / "nonfiction").mkdir(parents=True)
    _write(
        vault / "nonfiction" / "deep-work.md",
        _front_matter(title="Deep Work", author="Cal Newport"),
    )
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        title = conn.execute("SELECT title FROM books").fetchone()[0]

    assert title == "Deep Work"


def test_import_file_ignores_non_markdown_files(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(vault / "deep-work.md", _front_matter(title="Deep Work", author="Cal Newport"))
    _write(vault / "readme.txt", "not a book note")
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    assert book_count == 1


def test_import_file_skips_a_symlink_that_escapes_the_import_directory(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.md"
    _write(secret, _front_matter(title="Secret Diary", author="Someone Else"))

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "escape.md").symlink_to(secret)
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.imported == 0
    assert any("escapes" in reason for reason in summary.skip_reasons)
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    assert book_count == 0


def test_import_file_skips_a_file_that_is_not_valid_utf8(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "bad-encoding.md").write_bytes(b"\xff\xfe\x00\x01 not valid utf-8 \xfa")
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.skipped == 1
    assert summary.imported == 0
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    assert book_count == 0


def test_import_file_handles_an_empty_directory_without_erroring(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    db_path = tmp_path / "library.db"

    summary = MarkdownImporter().import_file(vault, db_path)

    assert summary.imported == 0
    assert summary.skipped == 0


def test_import_file_accepts_half_star_ratings(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(
            title="Deep Work", author="Cal Newport", status="read", date="2023-05-12", rating="3.5"
        ),
    )
    db_path = tmp_path / "library.db"

    MarkdownImporter().import_file(vault, db_path)

    with connect(db_path) as conn:
        rating = conn.execute("SELECT rating FROM reading_events").fetchone()[0]

    assert rating == 3.5


def test_import_file_merges_with_a_goodreads_import_of_the_same_isbn(tmp_path):
    """Both importers compute identity_key the same way, so the same book
    imported from two different sources should land on one books row."""
    import csv

    from library_mcp.importers.goodreads import GoodreadsImporter

    db_path = tmp_path / "library.db"
    goodreads_csv = tmp_path / "goodreads.csv"
    with goodreads_csv.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(
            csv_file,
            fieldnames=["Title", "Author", "ISBN13", "My Rating", "Date Read", "Exclusive Shelf"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "Title": "Deep Work",
                "Author": "Cal Newport",
                "ISBN13": '="9780349411903"',
                "My Rating": "5",
                "Date Read": "2023/02/01",
                "Exclusive Shelf": "read",
            }
        )
    GoodreadsImporter().import_file(goodreads_csv, db_path)

    vault = tmp_path / "vault"
    vault.mkdir()
    _write(
        vault / "deep-work.md",
        _front_matter(title="Deep Work", author="Cal Newport", isbn="9780349411903")
        + "\nA note on the same book.\n",
    )
    MarkdownImporter().import_file(vault, db_path)

    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert book_count == 1
    assert note_count == 1
