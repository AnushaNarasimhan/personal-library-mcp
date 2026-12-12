""" "No outbound network calls in default config" — docs/threat-model.md §5.4 and
docs/project-plan.md's step 6.

Rather than trust the claim that nothing in the read/write/import paths opens a
network-capable socket, this patches `socket.socket` to raise for an AF_INET or
AF_INET6 socket (the two families capable of leaving the machine), then drives a
realistic session (import three sources, build a server with every scope on,
call every read tool, add a note, update a status) with `telemetry.enabled`
left at its default (`False`). AF_UNIX sockets are let through unpatched —
asyncio's own event loop opens an AF_UNIX self-pipe for internal wakeups on
every run, on every platform, regardless of what this project's code does, so
blocking that family would fail for a reason unrelated to this project's claim.
SQLite, being in-process, never touches `socket.socket` at all, so this only
passes if nothing else in the call path does either.
"""

import csv
import json
import socket

import pytest

from library_mcp.config import AppConfig, ScopesConfig
from library_mcp.importers.goodreads import GoodreadsImporter
from library_mcp.importers.kindle import KindleImporter
from library_mcp.importers.markdown import MarkdownImporter
from library_mcp.server import build_server

_NETWORK_CAPABLE_FAMILIES = {socket.AF_INET, socket.AF_INET6}


@pytest.fixture
def no_network_sockets_allowed(monkeypatch):
    """Fail loudly the instant anything opens an AF_INET/AF_INET6 socket."""
    real_socket = socket.socket

    def _guarded(family=socket.AF_INET, *args, **kwargs):
        if family in _NETWORK_CAPABLE_FAMILIES:
            raise AssertionError(
                "unexpected network-capable socket.socket() call — an outbound network path exists"
            )
        return real_socket(family, *args, **kwargs)

    monkeypatch.setattr(socket, "socket", _guarded)


async def test_a_full_session_with_every_scope_on_opens_no_network_sockets(
    no_network_sockets_allowed, tmp_path
):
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
                "Date Read": "2023/05/12",
                "Exclusive Shelf": "read",
            }
        )
    GoodreadsImporter().import_file(goodreads_csv, db_path)

    clippings_path = tmp_path / "My Clippings.txt"
    clippings_path.write_text(
        "Deep Work (Cal Newport)\n"
        "- Your Highlight on page 1 | Added on Monday, January 2, 2023 8:00:00 AM\n"
        "\n"
        "A highlight.\n"
        "==========\n",
        encoding="utf-8",
    )
    KindleImporter().import_file(clippings_path, db_path)

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "deep-work.md").write_text(
        "---\ntitle: Deep Work\nauthor: Cal Newport\n---\n\nA markdown note.\n", encoding="utf-8"
    )
    MarkdownImporter().import_file(vault, db_path)

    config = AppConfig(
        scopes=ScopesConfig(
            library_read=True,
            history_read=True,
            notes_read=True,
            notes_write=True,
            library_write=True,
        )
    )
    assert config.telemetry.enabled is False
    mcp = build_server(config, db_path)

    search_result = await mcp.call_tool("search_books", {"query": "Deep Work"})
    assert not search_result.is_error

    await mcp.call_tool("get_reading_stats", {"year": 2023})
    await mcp.call_tool("list_reading_history", {"start": "2023-01-01", "end": "2023-12-31"})
    await mcp.call_tool("search_notes", {"query": "note"})

    book_id = json.loads(search_result.content[0].text)["results"][0]["id"]
    await mcp.call_tool("get_book_notes", {"book_id": book_id})
    await mcp.call_tool("add_note", {"book_id": book_id, "text": "a new note"})
    await mcp.call_tool("update_status", {"book_id": book_id, "status": "reading"})
