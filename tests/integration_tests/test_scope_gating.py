"""Scope gating through the real `MCPServer`, not just config validation.

docs/threat-model.md §5.5's claim is specifically that a disabled scope's tools
are never *constructed* — they must be entirely absent from `list_tools()`, not
merely present-but-rejected at call time. These tests build a real server for
each scope combination and inspect its actual tool list, which is the only way
to check that claim rather than just assume `build_server` honors it.
"""

import pytest

from library_mcp.config import AppConfig, LimitsConfig, ScopesConfig
from library_mcp.server import build_server

_ALL_TOOL_NAMES = {
    "search_books",
    "get_book",
    "update_status",
    "list_reading_history",
    "get_reading_stats",
    "search_notes",
    "get_book_notes",
    "add_note",
}

_READ_ONLY_TOOL_NAMES = {
    "search_books",
    "get_book",
    "list_reading_history",
    "get_reading_stats",
    "search_notes",
    "get_book_notes",
}


async def _tool_names(config: AppConfig, db_path) -> set[str]:
    mcp = build_server(config, db_path)
    tools = await mcp.list_tools()
    return {tool.name for tool in tools}


async def test_default_config_registers_only_read_tools(tmp_path):
    db_path = tmp_path / "library.db"
    config = AppConfig()  # defaults: all reads on, both writes off

    assert await _tool_names(config, db_path) == _READ_ONLY_TOOL_NAMES


async def test_all_scopes_off_registers_no_tools(tmp_path):
    db_path = tmp_path / "library.db"
    config = AppConfig(
        scopes=ScopesConfig(
            library_read=False,
            history_read=False,
            notes_read=False,
            notes_write=False,
            library_write=False,
        )
    )

    assert await _tool_names(config, db_path) == set()


async def test_all_scopes_on_registers_every_tool(tmp_path):
    db_path = tmp_path / "library.db"
    config = AppConfig(
        scopes=ScopesConfig(
            library_read=True,
            history_read=True,
            notes_read=True,
            notes_write=True,
            library_write=True,
        )
    )

    assert await _tool_names(config, db_path) == _ALL_TOOL_NAMES


@pytest.mark.parametrize(
    ("scope_field", "expected_tool_names"),
    [
        ("library_read", {"search_books", "get_book"}),
        ("history_read", {"list_reading_history", "get_reading_stats"}),
        ("notes_read", {"search_notes", "get_book_notes"}),
        ("notes_write", {"add_note"}),
        ("library_write", {"update_status"}),
    ],
)
async def test_enabling_one_scope_registers_only_its_own_tools(
    tmp_path, scope_field, expected_tool_names
):
    db_path = tmp_path / "library.db"
    all_off = {
        "library_read": False,
        "history_read": False,
        "notes_read": False,
        "notes_write": False,
        "library_write": False,
    }
    all_off[scope_field] = True
    config = AppConfig(scopes=ScopesConfig(**all_off))

    assert await _tool_names(config, db_path) == expected_tool_names


async def test_add_note_is_absent_without_notes_read_or_notes_write(tmp_path):
    """Writing a note with no way to read it back is a config a user could set,
    even if unusual — add_note must still depend only on notes_write, not on
    notes_read also being on."""
    db_path = tmp_path / "library.db"
    config = AppConfig(
        scopes=ScopesConfig(
            library_read=False,
            history_read=False,
            notes_read=False,
            notes_write=True,
            library_write=False,
        )
    )

    assert await _tool_names(config, db_path) == {"add_note"}


async def test_max_note_length_limit_is_wired_into_add_notes_schema(tmp_path):
    """A regression guard for register_write_tools building its Annotated type
    from config at registration time (tools/notes.py) rather than a baked-in
    constant — if this silently reverted, every call would still "work" but
    ignore the user's configured limit, which a tool-level test wouldn't catch."""
    db_path = tmp_path / "library.db"
    config = AppConfig(
        scopes=ScopesConfig(notes_write=True), limits=LimitsConfig(max_note_length=10)
    )

    mcp = build_server(config, db_path)
    tools = await mcp.list_tools()
    add_note = next(tool for tool in tools if tool.name == "add_note")

    assert add_note.input_schema["properties"]["text"]["maxLength"] == 10
