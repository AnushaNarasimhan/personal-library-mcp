# Security Policy

Library MCP runs entirely on your own machine against your own data. The project's
security assumptions, threat model, and explicitly accepted residual risks are documented
in [docs/threat-model.md](docs/threat-model.md) — read that first; it defines what this
server does and doesn't defend against.

## Reporting a vulnerability

Please do not open a public issue for a suspected vulnerability. Instead, report it
privately via GitHub's "Report a vulnerability" button on this repository's Security tab.
Include:

- The scope/config combination it requires (e.g., "only reproducible with `notes_write =
  true`").
- Whether it's a bypass of a documented mitigation in the threat model, or a new class of
  issue not covered there.
- A minimal reproduction (import file, config, and the tool call sequence).

## Supported versions

This project is pre-1.0; only the latest released version is supported. There is no
long-term support branch yet.

## Scope

In scope: the `library-mcp` server and CLI, the importers, and the default config.
Out of scope: vulnerabilities that require filesystem or config access the threat model
already treats as trusted (see "Explicit non-goals" in the threat model) — those are
documented limitations, not reportable bugs, unless you've found a way to reach them
*without* that access.
