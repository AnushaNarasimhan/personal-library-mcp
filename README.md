# Library MCP

[![CI](https://github.com/AnushaNarasimhan/personal-library-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/AnushaNarasimhan/personal-library-mcp/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Ask an AI assistant questions about your own reading life — what you've read, how you
rated it, and the notes or highlights you've saved. Your library lives in a single
SQLite file on your computer; this server doesn't make network calls on its own (see
[Privacy](#privacy) for the one exception: the model you're chatting with).

## What you can ask

- "What did I finish reading in 2025, and which ones did I rate highest?"
- "Find my notes about habit formation."
- "What have I highlighted from my Kindle books this year?"
- "Based on the books I loved, what should I read next?"

That last one isn't a special feature — the assistant answers it the same way it answers
everything else, by reasoning over notes and ratings the server hands it. There's no
built-in book-recommendation lookup and no call out to a books database.

## How it works

You import your reading data once, from a Goodreads export, a StoryGraph export, Kindle
highlights, or a folder of Markdown notes. Then you connect the server to an AI app that
supports MCP. When you ask a question, the assistant calls a tool, gets back a small,
bounded set of results, and writes an answer from those results. Many apps show when a
tool was used, so you can see that your library was searched rather than the AI
guessing — and if nothing matched, the assistant will say so rather than fill in a guess.

## Things to know

- Answers reflect your most recent import. Re-run the import to pick up new books or
  highlights — it's safe to run repeatedly; it won't duplicate existing entries.
- Results are capped in size. Narrow a question by year, status, or topic to get a more
  complete answer.
- Check important numbers against your original export.
- The assistant can't change your library by default. Adding notes or changing a book's
  status requires you to turn those tools on yourself in the config file, and the server
  needs a restart afterward to register them.

## Privacy

The server runs on your computer and makes no internet connections of its own. When you
ask a question, though, the matching results — note text included — are sent to the AI
model you're chatting with so it can write an answer. Those results are then handled
under that provider's terms. If you don't want a private journal shared that way, don't
connect it.

Every tool call is written to a local audit log. The log records what was requested,
when, and how many results came back — not note or query text, unless you turn on debug
logging. See `<data-dir>/library-mcp/audit.log` once the server has run at least once.

## Quickstart

> Setup requires Python 3.11+ and editing a short config file. A packaged installer for
> people who'd rather not use the command line is a planned later addition.

1. **Install** from a clone of this repository (the package isn't published to PyPI yet):

   ```bash
   git clone <repository-url> library-mcp
   cd library-mcp
   python -m venv .venv && . .venv/bin/activate
   pip install .
   ```

2. **Import your data.** Pick whichever sources you have:

   ```bash
   library-mcp import goodreads ~/Downloads/goodreads_library_export.csv
   library-mcp import storygraph ~/Downloads/storygraph_export.csv
   library-mcp import kindle ~/Documents/Kindle/My\ Clippings.txt
   library-mcp import markdown ~/Obsidian/Books/
   ```

   Each import is safe to re-run — existing books and notes are matched and updated, not
   duplicated.

3. **Review the config file.** `library-mcp` writes a default config to
   `<config-dir>/library-mcp/config.toml` on first run. Everything under `[scopes]` is
   read-only until you opt in:

   ```toml
   [scopes]
   library_read = true
   history_read = true
   notes_read = true
   notes_write = false   # turn on to allow add_note
   library_write = false # turn on to allow update_status

   [limits]
   max_calls_per_minute = 60
   max_note_length = 5000
   ```

4. **Connect it to your client.** For an app that runs MCP servers over stdio (for
   example Claude Desktop), add an entry pointing at the installed command:

   ```json
   {
     "mcpServers": {
       "library": {
         "command": "library-mcp",
         "args": ["serve"]
       }
     }
   }
   ```

   Restart the client, then ask it something from [What you can ask](#what-you-can-ask).

## License

MIT — see [LICENSE](LICENSE).
