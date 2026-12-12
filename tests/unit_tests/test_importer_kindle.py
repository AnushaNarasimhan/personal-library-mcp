"""Tests for KindleImporter.import_file against My Clippings.txt fixtures.

Unlike the Goodreads/StoryGraph CSV importers, a clipping file's unit of content
is one highlight or note, not one book — several clippings commonly share a book.
So `summary.imported`/`skipped` here count clippings, and book creation is a side
effect tracked by identity, not separately reported — see KindleImporter's
docstring. Re-importing the same file is idempotent via an exact-text dedup check
scoped to source='kindle', which deliberately differs from `create_note` (the live
add_note tool), which never dedupes — see create_note's own docstring for why a
user re-adding identical text there is a legitimate separate entry, whereas here
it's the same file being read twice.
"""

from library_mcp.db import connect
from library_mcp.importers.kindle import KindleImporter


def _clipping(title_author_line: str, meta_line: str, text: str = "") -> str:
    return f"{title_author_line}\n{meta_line}\n\n{text}"


def _clippings_file(*entries: str) -> str:
    return "\n==========\n".join(entries) + "\n==========\n"


_HIGHLIGHT_META = (
    "- Your Highlight on page 45 | Location 678-680 | "
    "Added on Wednesday, March 15, 2023 10:23:45 PM"
)
_NOTE_META = (
    "- Your Note on page 46 | Location 690 | Added on Wednesday, March 15, 2023 10:25:12 PM"
)
_BOOKMARK_META = (
    "- Your Bookmark on page 50 | Location 700 | Added on Wednesday, March 15, 2023 10:30:00 PM"
)

_DEEP_WORK_TITLE_AUTHOR = (
    "Deep Work: Rules for Focused Success in a Distracted World (Newport, Cal)"
)


def test_import_file_creates_a_book_and_note_from_a_highlight(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(
            _clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "Work to the point of exhaustion.")
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.source == "kindle"
    assert summary.imported == 1
    assert summary.skipped == 0

    with connect(db_path) as conn:
        book = conn.execute("SELECT title, author, isbn FROM books").fetchone()
        note = conn.execute("SELECT text, source FROM notes").fetchone()

    assert book == (
        "Deep Work: Rules for Focused Success in a Distracted World",
        "Newport, Cal",
        None,
    )
    assert note == ("Work to the point of exhaustion.", "kindle")


def test_import_file_imports_a_note_entry_the_same_as_a_highlight(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(_clipping(_DEEP_WORK_TITLE_AUTHOR, _NOTE_META, "This resonates.")),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        text = conn.execute("SELECT text FROM notes").fetchone()[0]

    assert text == "This resonates."


def test_import_file_ignores_bookmarks_without_creating_a_book_or_note(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(_clipping(_DEEP_WORK_TITLE_AUTHOR, _BOOKMARK_META, "")),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 0
    assert summary.skipped == 0
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert book_count == 0
    assert note_count == 0


def test_import_file_groups_multiple_highlights_under_one_book(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(
            _clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "First highlight."),
            _clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "Second highlight."),
            _clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "Third highlight."),
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 3
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert book_count == 1
    assert note_count == 3


def test_import_file_falls_back_to_unknown_author_with_no_trailing_parens(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(_clipping("The Economist - March 2023 Issue", _HIGHLIGHT_META, "text")),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    KindleImporter().import_file(clippings_path, db_path)

    with connect(db_path) as conn:
        title, author = conn.execute("SELECT title, author FROM books").fetchone()

    assert title == "The Economist - March 2023 Issue"
    assert author == "Unknown"


def test_import_file_uses_the_last_parenthesized_group_when_title_has_parens(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(
            _clipping("Some Book (Annotated Edition) (Jane Doe)", _HIGHLIGHT_META, "text")
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    KindleImporter().import_file(clippings_path, db_path)

    with connect(db_path) as conn:
        title, author = conn.execute("SELECT title, author FROM books").fetchone()

    assert title == "Some Book (Annotated Edition)"
    assert author == "Jane Doe"


def test_import_file_parses_added_on_into_created_at(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(_clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "text")),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    KindleImporter().import_file(clippings_path, db_path)

    with connect(db_path) as conn:
        created_at = conn.execute("SELECT created_at FROM notes").fetchone()[0]

    assert created_at == "2023-03-15 22:23:45"


def test_import_file_still_creates_the_note_when_added_on_is_unparseable(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(
            _clipping(
                _DEEP_WORK_TITLE_AUTHOR,
                "- Your Highlight on page 45 | Location 678-680",
                "text without a parseable date",
            )
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        note = conn.execute("SELECT text, created_at FROM notes").fetchone()

    assert note[0] == "text without a parseable date"
    assert note[1] is not None


def test_import_file_handles_crlf_line_endings(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    content = _clippings_file(_clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "text")).replace(
        "\n", "\r\n"
    )
    clippings_path.write_bytes(content.encode("utf-8"))
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        text = conn.execute("SELECT text FROM notes").fetchone()[0]

    assert text == "text"


def test_import_file_handles_a_byte_order_mark(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    content = _clippings_file(_clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "text"))
    clippings_path.write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8"))
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        title = conn.execute("SELECT title FROM books").fetchone()[0]

    assert title == "Deep Work: Rules for Focused Success in a Distracted World"


def test_import_file_handles_an_empty_file_without_erroring(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text("", encoding="utf-8")
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 0
    assert summary.skipped == 0


def test_import_file_skips_a_malformed_entry_without_crashing(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file("just one line, no metadata at all"),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.skipped == 1
    assert summary.imported == 0


def test_import_file_dedupes_identical_clippings_on_a_repeated_import(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(_clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "text")),
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    KindleImporter().import_file(clippings_path, db_path)
    second = KindleImporter().import_file(clippings_path, db_path)

    assert second.imported == 0
    assert second.skipped == 1
    with connect(db_path) as conn:
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert note_count == 1


def test_import_file_does_not_dedupe_against_a_manually_added_note_with_the_same_text(tmp_path):
    """create_note (the add_note tool) and the Kindle importer dedupe independently,
    scoped by source — an assistant-added note never blocks a genuinely new import of
    the same text from Kindle, since they're tracked as different entries by design."""
    from library_mcp.tools.books import fetch_book
    from library_mcp.tools.notes import create_note

    db_path = tmp_path / "library.db"
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO books (title, author, identity_key) VALUES (?, ?, ?)",
            (
                "Deep Work: Rules for Focused Success in a Distracted World",
                "Newport, Cal",
                "title_author:deep work: rules for focused success in a "
                "distracted world|newport, cal",
            ),
        )
        conn.commit()
        book_id = conn.execute("SELECT id FROM books").fetchone()[0]
        fetch_book(conn, book_id)  # sanity: the seeded book is valid
        create_note(conn, book_id, "shared text", max_note_length=5000)

    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        _clippings_file(_clipping(_DEEP_WORK_TITLE_AUTHOR, _HIGHLIGHT_META, "shared text")),
        encoding="utf-8",
    )

    summary = KindleImporter().import_file(clippings_path, db_path)

    assert summary.imported == 1
    with connect(db_path) as conn:
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert note_count == 2
