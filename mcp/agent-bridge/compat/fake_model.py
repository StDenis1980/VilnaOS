# SPDX-License-Identifier: Apache-2.0
"""A stand-in for a language model: an OpenAI-compatible endpoint that follows a script.

A real agent product needs a model before it calls any tool. This one needs no key and no
network: in turn, it asks for the tools named in ``script`` and then says it is done. What
the agent sent is kept in ``requests``, so a test sees what a real model would have seen.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeModel:
    """``script`` is a list of (bridge tool name, arguments)."""

    def __init__(self, script: list[tuple[str, dict]]):
        self.script = script
        self.requests: list[dict] = []
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self._json({"object": "list", "data": [{"id": "vilna-test", "object": "model"}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
                message = model._answer(body)
                usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
                finish = "tool_calls" if "tool_calls" in message else "stop"
                head = {"id": "x", "model": "vilna-test", "created": 0}
                if not body.get("stream"):
                    self._json({**head, "object": "chat.completion", "usage": usage, "choices": [
                        {"index": 0, "message": message, "finish_reason": finish}]})
                    return
                delta = dict(message)
                if "tool_calls" in delta:
                    delta["tool_calls"] = [{"index": i, **c} for i, c in enumerate(delta["tool_calls"])]
                chunks = [
                    {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                    {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}], "usage": usage},
                ]
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for chunk in chunks:
                    line = json.dumps({**head, "object": "chat.completion.chunk", **chunk})
                    self.wfile.write(f"data: {line}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

            def _json(self, value):
                data = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def _answer(self, body: dict) -> dict:
        self.requests.append(body)
        # Calls without tools are the agent's own side errands (a session title and the like).
        offered = [t["function"]["name"] for t in body.get("tools") or []]
        done = len(self.tool_results(body))
        if offered and done < len(self.script):
            wanted, arguments = self.script[done]
            # Agents prefix a tool with the extension it came from ("vilna__files_list").
            name = next((n for n in offered if n == wanted or n.endswith("__" + wanted)), wanted)
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"call_{done}", "type": "function",
                 "function": {"name": name, "arguments": json.dumps(arguments)}}]}
        return {"role": "assistant", "content": "done"}

    @staticmethod
    def tool_results(body: dict) -> list[str]:
        out = []
        for message in body.get("messages") or []:
            if message.get("role") == "tool":
                content = message.get("content")
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content)
                out.append(content or "")
        return out

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
