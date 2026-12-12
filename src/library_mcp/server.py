"""Server entrypoint: builds an MCP server with only the tools its config allows.

Scopes are read once, at startup, and decide which tool functions are ever
constructed and attached to the MCPServer instance — see docs/threat-model.md §5.5
for why this, and not a per-call permission check inside each tool, is the
enforcement point. A scope flipped on in the config file takes effect only on the
next server start; this is a documented limitation (README "Things to know"), not a
bug.
"""

from pathlib import Path

import structlog
from mcp.server.mcpserver import MCPServer

from library_mcp.audit import configure_audit_logger, make_audit_middleware
from library_mcp.config import AppConfig, data_dir, load_config
from library_mcp.tools import books as books_tools
from library_mcp.tools import history as history_tools
from library_mcp.tools import notes as notes_tools


def build_server(
    config: AppConfig,
    db_path: Path,
    audit_logger: structlog.stdlib.BoundLogger | None = None,
    *,
    audit_debug: bool = False,
) -> MCPServer:
    """Construct an MCPServer, registering only the tool groups the config enables.

    Args:
        config: The loaded, validated app config.
        db_path: Path to the SQLite database to query against.
        audit_logger: When given, every `tools/call` request that arrives over the
            transport is written to this audit log (see audit.make_audit_middleware).
            Omitted in-process callers (tests, evals) get no audit trail.
        audit_debug: Log raw free-text argument values instead of their lengths.
            Off by default — see docs/threat-model.md §5.3.

    Returns:
        An MCPServer with exactly the tools `config.scopes` allows — a scope that's
        off means its tools were never constructed, not merely hidden.
    """
    mcp = MCPServer("library-mcp")
    if audit_logger is not None:
        mcp.middleware.append(make_audit_middleware(audit_logger, debug=audit_debug))

    if config.scopes.library_read:
        books_tools.register_read_tools(mcp, db_path)
    if config.scopes.history_read:
        history_tools.register_read_tools(mcp, db_path)
    if config.scopes.notes_read:
        notes_tools.register_read_tools(mcp, db_path)
    if config.scopes.notes_write:
        notes_tools.register_write_tools(
            mcp, db_path, max_note_length=config.limits.max_note_length
        )
    if config.scopes.library_write:
        books_tools.register_write_tools(mcp, db_path)

    return mcp


def serve(config_path: Path | None = None, db_path: Path | None = None) -> None:
    """Load config, build the server, and run it over stdio.

    Args:
        config_path: Overrides the default config file location (mainly for tests).
        db_path: Overrides the default SQLite file location (mainly for tests).
    """
    config = load_config(config_path)
    resolved_db_path = db_path if db_path is not None else data_dir() / "library.db"
    audit_logger = configure_audit_logger(resolved_db_path.parent / "audit.log")
    mcp = build_server(config, resolved_db_path, audit_logger=audit_logger)
    mcp.run(transport="stdio")
