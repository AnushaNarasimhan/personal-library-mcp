"""Importer registry — maps a CLI source name to its Importer implementation."""

from library_mcp.importers.base import Importer, ImportSummary
from library_mcp.importers.goodreads import GoodreadsImporter
from library_mcp.importers.kindle import KindleImporter
from library_mcp.importers.markdown import MarkdownImporter
from library_mcp.importers.storygraph import StoryGraphImporter

IMPORTERS: dict[str, type[Importer]] = {
    "goodreads": GoodreadsImporter,
    "storygraph": StoryGraphImporter,
    "kindle": KindleImporter,
    "markdown": MarkdownImporter,
}

__all__ = ["IMPORTERS", "ImportSummary", "Importer"]
