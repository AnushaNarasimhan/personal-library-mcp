"""End-to-end check that a real client's tool calls land in the audit log (fix 1).

Runs `library-mcp serve` as a subprocess over stdio, as a real client would, and
then reads `audit.log` from the data directory. This is the only test that proves
the middleware is wired into the live serve path, not just constructible.
"""

import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from library_mcp.config import config_dir, data_dir
from library_mcp.db import connect

_CONFIG = """\
[scopes]
library_read = true
history_read = true
notes_read = true
notes_write = false
library_write = false

[limits]
max_calls_per_minute = 60
max_note_length = 5000

[telemetry]
enabled = false
"""


def _seed_book(db_path: Path) -> int:
    with connect(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO books (title, author, identity_key) VALUES (?, ?, ?)",
            ("Deep Work", "Cal Newport", "title_author:deep work|cal newport"),
        )
        conn.commit()
        book_id = cursor.lastrowid
    assert book_id is not None
    return book_id


async def test_tool_calls_over_stdio_are_written_to_audit_log(monkeypatch, tmp_path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    config_path = config_dir() / "config.toml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(_CONFIG)

    db_path = data_dir() / "library.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    book_id = _seed_book(db_path)

    server_params = StdioServerParameters(
        command=sys.executable, args=["-m", "library_mcp.cli", "serve"]
    )
    async with (
        stdio_client(server_params) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        await session.call_tool("search_books", {"query": "newport", "limit": 5})
        await session.call_tool("get_book", {"book_id": 999_999})

    audit_lines = (data_dir() / "audit.log").read_text().splitlines()
    entries = [json.loads(line) for line in audit_lines]
    by_tool = {entry["tool"]: entry for entry in entries}

    assert by_tool["search_books"]["status"] == "ok"
    # Free-text query is logged as its length, never its value.
    assert by_tool["search_books"]["arguments"] == {"query": {"len": len("newport")}, "limit": 5}
    assert by_tool["get_book"]["status"] == "tool_error"
    assert by_tool["get_book"]["arguments"] == {"book_id": 999_999}
    assert book_id > 0
