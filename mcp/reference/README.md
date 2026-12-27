# vilna-mcp-reference

Offline Wikipedia and Wiktionary for Gloxi (Apache-2.0). The files are Kiwix
ZIM files; Kiwix's own `kiwix-serve` (GPL, a separate program) reads them.

| Tool | What it does |
|---|---|
| `reference_search` | finds articles by title and full text; returns text, licence, snapshot month and the article's address |

Downloading is the person's own act, never Gloxi's:

```
vilna-reference get uk      # shows the files and sizes, downloads after "yes"
vilna-reference list
vilna-reference remove uk
```

The set for a language is the 50,000 best Wikipedia articles (introductions
only) and the Wiktionary without pictures; for English the simple Wiktionary.
Files go to `~/.local/share/vilna/reference`, checked against Kiwix's SHA-256.

Gloxi offers the tool only when `[tools] reference` (or `GLOXI_REFERENCE`) is
on; it is off by default. Sandro's unit gives it no network and read-only access.

```
cd mcp/reference && uv sync && uv run pytest   # one test needs kiwix-tools and zim-tools
```
