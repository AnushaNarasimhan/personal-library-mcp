"""Markdown notes importer, for a folder of notes such as an Obsidian vault.

Unlike the CSV/Kindle sources, a note file here is user-authored prose, not an
app's own export — there's no bundled format to match, so this importer defines
one: an optional front-matter block (`---` delimited, flat `key: value` pairs
only — no lists or nesting, just enough for `title`, `author`, `isbn`, `status`,
`rating`, `date`) followed by a body. A file's title/author fall back to its
filename ("Title - Author.md") when front matter omits them, the same
parse-what's-there, degrade-gracefully approach every other importer here uses
rather than rejecting the file outright.

One file is one book — like the CSV importers, `summary.imported`/`updated`/
`skipped` here track *books* (via the shared `upsert_book`/`upsert_reading_event`
from base.py), the opposite of the Kindle importer, where a book is the side
effect and clippings are the tracked unit. The body's blank-line-separated
paragraphs become that book's notes, a side effect not reflected in `summary` —
symmetric with how Kindle's book creation isn't reflected there either. A note
paragraph dedupes on an exact `(book_id, text, source='markdown')` match, the
same policy Kindle uses and for the same reason — see kindle.py's docstring.

`path` here is a directory, not a single file — `import_file` walks it with
`Path.rglob`, staying within `path` per docs/threat-model.md §5.6: a symlinked
file or subdirectory whose real location resolves outside `path` is rejected
(counted as skipped), never read or followed.
"""

import re
import sqlite3
from datetime import datetime
from pathlib import Path

from library_mcp.db import compute_identity_key, connect
from library_mcp.importers.base import Importer, ImportSummary, upsert_book, upsert_reading_event

_FRONT_MATTER_RE = re.compile(r"\A---\n(.*?)\n---\n?", re.DOTALL)

_STATUS_ALIASES = {
    "to_read": "to_read",
    "to-read": "to_read",
    "reading": "reading",
    "currently-reading": "reading",
    "read": "read",
    "dnf": "dnf",
    "did-not-finish": "dnf",
}


def _parse_front_matter(content: str) -> tuple[dict[str, str], str]:
    """Split `content` into its front matter fields and body text.

    Supports flat `key: value` pairs only (surrounding quotes on a value are
    stripped) — enough for this importer's handful of known fields, not a
    general YAML parser. A file with no front matter block returns an empty
    dict and the whole file as the body.
    """
    match = _FRONT_MATTER_RE.match(content)
    if match is None:
        return {}, content
    fields: dict[str, str] = {}
    for line in match.group(1).split("\n"):
        key, separator, value = line.partition(":")
        if not separator:
            continue
        key = key.strip().lower()
        if key:
            fields[key] = value.strip().strip("\"'")
    return fields, content[match.end() :]


def _parse_filename_title_author(stem: str) -> tuple[str, str]:
    """Fall back to a "Title - Author" filename when front matter has no title/author.

    Splits on the LAST " - " so a title containing its own " - " (e.g.
    "Some Book - A Novel - Jane Doe") still yields just the author. Falls back to
    author "Unknown" with no " - " at all — the same degrade-gracefully policy
    `kindle.py`'s `_parse_title_author` uses for a title with no trailing parens.
    """
    title, separator, author = stem.rpartition(" - ")
    if separator:
        return title.strip(), author.strip()
    return stem.strip(), "Unknown"


def _parse_rating(value: str) -> float | None:
    """Parse a front matter rating, half-stars included; blank/invalid -> None."""
    stripped = value.strip()
    if not stripped:
        return None
    try:
        rating = float(stripped)
    except ValueError:
        return None
    return rating if 1 <= rating <= 5 else None


def _parse_date(value: str) -> str | None:
    """Validate a front matter date as strict ISO "YYYY-MM-DD"; else None."""
    stripped = value.strip()
    if not stripped:
        return None
    try:
        datetime.strptime(stripped, "%Y-%m-%d")
    except ValueError:
        return None
    return stripped


def _split_paragraphs(body: str) -> list[str]:
    """Split a note file's body into notes on blank lines."""
    return [
        paragraph.strip() for paragraph in re.split(r"\n\s*\n", body.strip()) if paragraph.strip()
    ]


def _is_duplicate_note(conn: sqlite3.Connection, book_id: int, text: str) -> bool:
    """Whether `text` was already imported for `book_id` from a Markdown note.

    Scoped to `source = 'markdown'` for the same reason as the Kindle importer's
    `_is_duplicate_clipping`: a manually added note with identical text
    (`source = 'assistant'`) must never block re-importing a genuinely unchanged
    file.
    """
    row = conn.execute(
        "SELECT 1 FROM notes WHERE book_id = ? AND text = ? AND source = 'markdown'",
        (book_id, text),
    ).fetchone()
    return row is not None


class MarkdownImporter(Importer):
    """Imports notes from a folder of Markdown files, one book per matched note file."""

    source_name = "markdown"

    def import_file(self, path: Path, db_path: Path) -> ImportSummary:
        """Walk `path` for `*.md` files and upsert one book (+ notes) per file.

        `summary.imported`/`updated`/`skipped` count files/books, not individual
        notes — see this module's docstring.
        """
        summary = ImportSummary(source=self.source_name)
        base = path.resolve()
        with connect(db_path) as conn:
            for file_path in sorted(base.rglob("*.md")):
                self._import_note_file(conn, base, file_path, summary)
            conn.commit()
        return summary

    def _import_note_file(self, conn, base: Path, file_path: Path, summary: ImportSummary) -> None:
        resolved = file_path.resolve()
        if not resolved.is_relative_to(base):
            summary.skipped += 1
            summary.skip_reasons.append(
                f"'{file_path.name}' escapes the import directory via a symlink"
            )
            return

        try:
            content = resolved.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            summary.skipped += 1
            summary.skip_reasons.append(f"'{file_path.name}' is not valid UTF-8 text")
            return

        fields, body = _parse_front_matter(content)
        title = fields.get("title") or ""
        author = fields.get("author") or ""
        if not title or not author:
            fallback_title, fallback_author = _parse_filename_title_author(file_path.stem)
            title = title or fallback_title
            author = author or fallback_author

        isbn = fields.get("isbn") or None
        identity_key = compute_identity_key(isbn=isbn, title=title, author=author)
        book_id = upsert_book(conn, identity_key, isbn, title, author, summary)

        self._import_reading_event(conn, book_id, fields, summary)
        self._import_notes(conn, book_id, body)

    def _import_reading_event(
        self, conn, book_id: int, fields: dict[str, str], summary: ImportSummary
    ) -> None:
        raw_status = fields.get("status")
        if raw_status is None:
            return  # a notes-only file with no status is normal, not an error

        status = _STATUS_ALIASES.get(raw_status.strip().lower())
        if status is None:
            summary.skip_reasons.append(f"unknown status '{raw_status}'")
            return

        event_date = _parse_date(fields.get("date") or "")
        if event_date is None:
            summary.skip_reasons.append("status given but no usable date for reading event")
            return

        rating = _parse_rating(fields.get("rating") or "")
        upsert_reading_event(conn, book_id, status, event_date, rating)

    def _import_notes(self, conn, book_id: int, body: str) -> None:
        for text in _split_paragraphs(body):
            if not _is_duplicate_note(conn, book_id, text):
                conn.execute(
                    "INSERT INTO notes (book_id, text, source) VALUES (?, ?, 'markdown')",
                    (book_id, text),
                )
