"""`library-mcp` command-line entrypoint: `serve` and `import <source> <path>`."""

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

from library_mcp.config import data_dir
from library_mcp.importers import IMPORTERS
from library_mcp.importers.base import ImportSourceError, ImportSummary
from library_mcp.server import serve

_console_logger = logging.getLogger("library_mcp.cli")
_console_handler = logging.StreamHandler(sys.stdout)
_console_handler.setFormatter(logging.Formatter("%(message)s"))
_console_logger.addHandler(_console_handler)
_console_logger.setLevel(logging.INFO)
_console_logger.propagate = False


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="library-mcp")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("serve", help="Run the MCP server over stdio.")

    import_parser = subparsers.add_parser("import", help="Import reading data from a source.")
    import_parser.add_argument("source", choices=sorted(IMPORTERS))
    import_parser.add_argument("path", type=Path)

    return parser


def _report_summary(summary: ImportSummary) -> None:
    """Print the totals, then each distinct skip reason and warning with its count."""
    _console_logger.info(
        "%s: imported %d, updated %d, skipped %d",
        summary.source,
        summary.imported,
        summary.updated,
        summary.skipped,
    )
    for reason, count in Counter(summary.skip_reasons).items():
        _console_logger.info("  skipped (%d): %s", count, reason)
    for warning, count in Counter(summary.warnings).items():
        _console_logger.info("  warning (%d): %s", count, warning)


def _run_import(source: str, path: Path) -> int:
    """Run one importer and report its summary. Returns a process exit code.

    An unsafe path or a file that can't be read as UTF-8 is reported as a single
    `error:` line with exit code 1, not a traceback. Any database changes from the
    failed run are rolled back because the connection closes without a commit.
    """
    if not path.exists():
        _console_logger.error("error: %s does not exist", path)
        return 1

    importer_cls = IMPORTERS[source]
    db_path = data_dir() / "library.db"
    try:
        summary = importer_cls().import_file(path, db_path)
    except ImportSourceError as exc:
        _console_logger.error("error: %s", exc)
        return 1
    except UnicodeDecodeError:
        _console_logger.error("error: %s is not valid UTF-8 text", path)
        return 1

    _report_summary(summary)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point registered as the `library-mcp` console script."""
    args = _build_parser().parse_args(argv)

    if args.command == "serve":
        serve()
        return 0

    if args.command == "import":
        return _run_import(args.source, args.path)

    return 1


if __name__ == "__main__":
    sys.exit(main())
