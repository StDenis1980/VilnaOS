# vilna-mcp-speedtest

MCP server (Apache-2.0) that measures the speed of the internet for Gloxi: ping,
jitter, download and upload, against **one** LibreSpeed-compatible test server
(LibreSpeed is free software without tracking; the server can be our own).

| Tool | What it does |
|---|---|
| `speedtest_run` | ping and jitter in ms, download and upload in Mbit/s, the host tested and the megabytes used |

Privacy:

- The tool takes no arguments, so the model cannot point it elsewhere. The server is
  `VILNA_SPEEDTEST_SERVER` (an `https` URL) or `--server`; only that host is
  contacted, only over `https`, redirects are refused. With no server set the answer is
  an honest "no speed test", not a guess.
- Only test bytes go out (zeros) and come back (random data from the server). No
  cookies, no identifiers, no names, no files. The server sees the IP address of the
  connection, as any web server does.
- It uses up to about 50 MB (32 MB down, 16 MB up, 6 seconds each); the result says how
  much was used, so that Gloxi can warn on a metered connection.
- Sandro runs it at level R1: the person confirms each run, and Gloxi offers it only
  when `[tools] speedtest` (or `GLOXI_SPEEDTEST`) is on; it is off by default.

```
cd mcp/speedtest && uv sync && uv run pytest
```
