"""A full round trip per importer: run `import_file` against a small fixture,
then read the result back through the actual registered `@mcp.tool()` functions
(via a real `MCPServer.call_tool()`), not by querying the database directly.

This is the piece the unit tests (tests/unit_tests/test_importer_*.py) don't
cover: that data landing in a shape the *tool layer* — including its own
argument validation and response shaping, not just the schema — can actually
retrieve, for every source, not just the one or two importers exercised while
building the tools themselves.
"""

import csv
import json

from library_mcp.config import AppConfig, ScopesConfig
from library_mcp.importers.goodreads import GoodreadsImporter
from library_mcp.importers.kindle import KindleImporter
from library_mcp.importers.markdown import MarkdownImporter
from library_mcp.importers.storygraph import StoryGraphImporter
from library_mcp.server import build_server

_FULL_READ_SCOPES = ScopesConfig(library_read=True, history_read=True, notes_read=True)


def _payload(call_tool_result) -> dict:
    """Decode a tool's result text as JSON.

    The registered tool functions return a plain `dict` with no declared output
    schema, so the SDK reports it only as a JSON `TextContent` block, not
    `structured_content` (confirmed by inspecting a real `call_tool` result —
    `structured_content` is `None` here, unlike for a scalar-returning tool).
    """
    return json.loads(call_tool_result.content[0].text)


def _write_goodreads_csv(path) -> None:
    with path.open("w", newline="", encoding="utf-8") as csv_file:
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
                "Date Read": "2023/05/12",
                "Exclusive Shelf": "read",
            }
        )


async def test_goodreads_import_is_retrievable_through_the_tool_layer(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_goodreads_csv(csv_path)
    db_path = tmp_path / "library.db"
    GoodreadsImporter().import_file(csv_path, db_path)

    mcp = build_server(AppConfig(scopes=_FULL_READ_SCOPES), db_path)
    search_result = await mcp.call_tool("search_books", {"query": "Deep Work"})
    book_id = _payload(search_result)["results"][0]["id"]

    stats_result = await mcp.call_tool("get_reading_stats", {"year": 2023})

    assert _payload(search_result)["results"][0]["title"] == "Deep Work"
    assert _payload(stats_result)["books_read"] == 1
    assert _payload(stats_result)["average_rating"] == 5.0
    assert not search_result.is_error
    assert not stats_result.is_error
    assert book_id > 0


def _write_storygraph_csv(path) -> None:
    headers = [
        "Title",
        "Authors",
        "ISBN/UID",
        "Read Status",
        "Date Added",
        "Last Date Read",
        "Star Rating",
    ]
    with path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=headers)
        writer.writeheader()
        writer.writerow(
            {
                "Title": "Atomic Habits",
                "Authors": "James Clear",
                "ISBN/UID": "9780735211292",
                "Read Status": "read",
                "Date Added": "2023/01/01",
                "Last Date Read": "2023/02/14",
                "Star Rating": "4.5",
            }
        )


async def test_storygraph_import_is_retrievable_through_the_tool_layer(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_storygraph_csv(csv_path)
    db_path = tmp_path / "library.db"
    StoryGraphImporter().import_file(csv_path, db_path)

    mcp = build_server(AppConfig(scopes=_FULL_READ_SCOPES), db_path)
    search_result = await mcp.call_tool("search_books", {"query": "Atomic Habits"})
    book_id = _payload(search_result)["results"][0]["id"]

    history_result = await mcp.call_tool(
        "list_reading_history", {"start": "2023-01-01", "end": "2023-12-31"}
    )

    assert _payload(search_result)["results"][0]["author"] == "James Clear"
    assert _payload(history_result)["results"][0]["rating"] == 4.5
    assert book_id > 0


async def test_kindle_import_is_retrievable_through_the_tool_layer(tmp_path):
    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        "Deep Work (Newport, Cal)\n"
        "- Your Highlight on page 45 | Location 678-680 | "
        "Added on Wednesday, March 15, 2023 10:23:45 PM\n"
        "\n"
        "Work to the point of exhaustion.\n"
        "==========\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"
    KindleImporter().import_file(clippings_path, db_path)

    mcp = build_server(AppConfig(scopes=_FULL_READ_SCOPES), db_path)
    search_result = await mcp.call_tool("search_books", {"query": "Deep Work"})
    book_id = _payload(search_result)["results"][0]["id"]

    notes_result = await mcp.call_tool("get_book_notes", {"book_id": book_id})

    assert _payload(notes_result)["results"][0]["text"] == ("Work to the point of exhaustion.")
    assert _payload(notes_result)["results"][0]["source"] == "kindle"


async def test_markdown_import_is_retrievable_through_the_tool_layer(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "deep-work.md").write_text(
        "---\ntitle: Deep Work\nauthor: Cal Newport\n---\n\nA note worth finding later.\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"
    MarkdownImporter().import_file(vault, db_path)

    mcp = build_server(AppConfig(scopes=_FULL_READ_SCOPES), db_path)
    notes_result = await mcp.call_tool("search_notes", {"query": "note worth finding"})

    assert len(_payload(notes_result)["results"]) == 1
    assert _payload(notes_result)["results"][0]["source"] == "markdown"


async def test_two_sources_for_the_same_book_merge_under_search_books(tmp_path):
    """Goodreads and Markdown (via its own isbn field) both compute identity_key
    the same way — confirms the merge survives all the way up through the tool
    layer, not just at the database row level (already covered in
    tests/unit_tests/test_importer_storygraph.py's cross-importer merge test)."""
    goodreads_csv = tmp_path / "goodreads.csv"
    _write_goodreads_csv(goodreads_csv)
    db_path = tmp_path / "library.db"
    GoodreadsImporter().import_file(goodreads_csv, db_path)

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "deep-work.md").write_text(
        "---\ntitle: Deep Work\nauthor: Cal Newport\nisbn: 9780349411903\n---\n\nA highlight.\n",
        encoding="utf-8",
    )
    MarkdownImporter().import_file(vault, db_path)

    mcp = build_server(AppConfig(scopes=_FULL_READ_SCOPES), db_path)
    search_result = await mcp.call_tool("search_books", {"query": "Deep Work"})

    assert len(_payload(search_result)["results"]) == 1
    book_id = _payload(search_result)["results"][0]["id"]
    notes_result = await mcp.call_tool("get_book_notes", {"book_id": book_id})
    assert len(_payload(notes_result)["results"]) == 1
