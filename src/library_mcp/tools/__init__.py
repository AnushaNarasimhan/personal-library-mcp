"""Tool modules, one per group from docs/project-plan.md's tool table (step 4).

Each module exposes `register_read_tools(mcp, db_path)` and, where the plan's table
lists a write tool for that group, `register_write_tools(...)`. Nothing in here
checks scopes itself — the caller (library_mcp.server.build_server) decides whether
to call a given `register_*` function at all, which is the actual enforcement point;
see docs/threat-model.md §5.5.
"""
