#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run vilna-mcp-reference@<uid>.service as Sandro does and ask it a few things.

For a throwaway systemd container only (reference-tumbleweed.yml): it installs
the unit, listens on the unit's socket and talks MCP over it.
Run as root: python3 reference-unit.py UID QUERY...
"""

import json
import os
import socket
import subprocess
import sys
import time


def main() -> int:
    uid, queries = sys.argv[1], sys.argv[2:]
    folder = f"/run/sandro-tools/{uid}"
    os.makedirs(folder, exist_ok=True)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(f"{folder}/reference.sock")
    listener.listen(1)
    listener.settimeout(30)
    unit = f"vilna-mcp-reference@{uid}.service"
    subprocess.run(["systemctl", "start", unit], check=True)
    try:
        conn, _ = listener.accept()
        conn.settimeout(60)
        stream = conn.makefile("rw", encoding="utf-8")

        def call(number: int, method: str, params: dict) -> dict:
            message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
            stream.write(json.dumps(message) + "\n")
            stream.flush()
            return json.loads(stream.readline())

        call(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        failed = 0
        for number, query in enumerate(queries, 2):
            started = time.monotonic()
            arguments = {"query": query, "lang": "uk"}
            answer = call(number, "tools/call", {"name": "reference_search", "arguments": arguments})
            out = json.loads(answer["result"]["content"][0]["text"])
            titles = [(a["source"], a["title"], len(a["text"])) for a in out.get("articles", [])]
            print(f"{query!r}: {time.monotonic() - started:.2f} s {out.get('reason', '')} {titles}")
            failed += not titles
        return 1 if failed else 0
    finally:
        subprocess.run(["systemctl", "status", "--no-pager", unit], check=False)
        subprocess.run(["journalctl", "--no-pager", "-u", unit, "-n", "40"], check=False)
        subprocess.run(["systemctl", "stop", unit], check=False)


if __name__ == "__main__":
    sys.exit(main())
