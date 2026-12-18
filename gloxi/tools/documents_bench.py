# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure the Tinta Texto document steps (``gloxi.document_flow``, ADR 0041, #596).

It builds made-up documents with the real ``wordcraft-cli mcp`` (headless, in a
temporary folder), then runs the real steps against the local models and prints
what to decide the flag on:

* seconds per paragraph, by paragraph length, for translation and for rewriting;
* how many paragraphs came back unchanged (the model or the translator failed);
* whether every number of a paragraph survived (``numbers_kept``);
* the longest document (paragraphs) that finishes in the time you allow.

    python tools/documents_bench.py --cli /abs/path/wordcraft-cli --languages es,uk \
        [--sizes 10,50,100,200] [--out results/documents.tsv]

Needs the models of Gloxi running as usual (``vilna-llm``, and for
``[translate] engine = "madlad"`` the downloaded translation model). Run it on
the laptop with ``MemoryMax`` and without disk swap, one run at a time. All
texts and numbers are made up; nothing leaves the computer.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gloxi import document_flow as df  # noqa: E402
from gloxi.tools import FileTools  # noqa: E402
from gloxi.translate_madlad import numbers_kept  # noqa: E402

SENTENCES = (
    "The meeting is moved to {d} March at {h}:30 in room {r}.",
    "Please bring the report and the list of {n} items before Friday.",
    "The delivery of {n} boxes should arrive between 9:00 and 13:00 on {d} December.",
    "Temperatures will fall to {r} degrees and the road may be closed for {h} hours.",
    "The budget is {n} euros, of which {r} percent is already spent.",
    "Thank you for your help; we will write again on {d} January.",
)
LENGTHS = (1, 2, 4, 8, 14)  # sentences per paragraph: about 60 to 900 characters


def paragraph(i: int) -> str:
    out = []
    for j in range(LENGTHS[i % len(LENGTHS)]):
        s = SENTENCES[(i + j) % len(SENTENCES)]
        out.append(
            s.format(d=1 + (i + j) % 28, h=8 + (i + j) % 10, r=2 + (i + j) % 7, n=10 + 3 * i + j)
        )
    return " ".join(out)


class DirectTexto:
    """Stands in for Sandro: forwards each request to ``wordcraft-cli mcp`` unasked."""

    def __init__(self, cli: str, folder: Path) -> None:
        self.proc = subprocess.Popen(
            [
                cli,
                "mcp",
                "--headless",
                "--automation-read-root",
                str(folder),
                "--automation-write-root",
                str(folder),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.n = 0
        self.rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "documents-bench", "version": "1"},
            },
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.calls: list[dict[str, Any]] = []

    def send(self, msg: dict) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method: str, params: dict) -> dict:
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        assert self.proc.stdout
        return json.loads(self.proc.stdout.readline())

    def tool(self, name: str, arguments: dict) -> Any:
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        result = reply.get("result", {})
        text = result["content"][0]["text"] if result.get("content") else ""
        try:
            return json.loads(text)
        except ValueError:
            return {"message": text, "isError": True}

    # What FileTools asks of Sandro (``gloxi.tools.SandroLike``).
    def tools(self) -> list[dict]:
        schema = {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "doc": {"type": "integer"},
                "command": {"type": "string"},
                "params": {"type": "object"},
            },
            "required": [],
        }
        ops = [
            {
                "name": n,
                "summary": n,
                "level": "R1",
                "returns_external": n != "save_document",
                "resource_args": ["path"] if n in ("open_document", "save_document") else [],
                "input_schema": schema,
            }
            for n in ("open_document", "inspect_document", "execute", "save_document")
        ]
        return [{"tool": df.TEXTO_TOOL, "description": "Tinta Texto", "operations": ops}]

    def request_action(self, **kw: Any) -> dict:
        self.calls.append({"operation": kw["operation"]})
        result = self.tool(kw["operation"], kw.get("arguments") or {})
        if isinstance(result, dict) and result.get("isError"):
            return {
                "decision": "denied",
                "code": "tool_error",
                "message": str(result.get("message")),
            }
        return {
            "decision": "allowed",
            "code": "allowed",
            "message": "allowed",
            "result": result,
            "keros": {"findings": []},
        }

    def close(self) -> None:
        self.proc.terminate()


def make_document(texto: DirectTexto, folder: Path, size: int) -> Path:
    texto.tool("new_document", {"template": "blank"})
    texto.tool(
        "type_text", {"text": "\n".join(paragraph(i) for i in range(size)), "paragraphs": True}
    )
    path = folder / f"bench-{size}.docx"
    texto.tool("save_document", {"path": str(path)})
    return path


def run_one(
    texto: DirectTexto, tools: FileTools, complete, translate, path: Path, request: str
) -> dict:
    flow = df.DocumentFlow(tools, complete, translate, user_turn=1)
    start = time.monotonic()
    said = "".join(flow.run(request))
    seconds = time.monotonic() - start
    return {"seconds": seconds, "said": said}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cli", required=True, help="absolute path of wordcraft-cli")
    ap.add_argument("--languages", default="es,uk")
    ap.add_argument("--sizes", default="10,50,100,200")
    ap.add_argument("--out", default="documents.tsv")
    args = ap.parse_args()

    from gloxi.config import load_settings
    from gloxi.llm import ChatClient
    from gloxi.service import local_translator

    settings = load_settings()
    local = ChatClient(settings.local)
    translate = local_translator(local, settings.translate_engine)

    def complete(messages, schema):
        return local.complete(messages, schema)

    rows = [
        "kind\tparagraphs\tchars\tseconds\tsec_per_paragraph\tchanged\tkept\tnumbers_ok\tnumbers_bad"
    ]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        texto = DirectTexto(args.cli, folder)
        tools = FileTools(lambda: texto, [folder])
        tools.offered()
        for size in (int(s) for s in args.sizes.split(",")):
            path = make_document(texto, folder, size)
            source = [paragraph(i) for i in range(size)]
            requests = [("rewrite", f"Rewrite {path.name} so that it is shorter")] + [
                (f"translate-{lang}", f"Translate {path.name} into {lang_name(lang)}")
                for lang in args.languages.split(",")
            ]
            for kind, request in requests:
                out = run_one(texto, tools, complete, translate, path, request)
                stem = path.stem
                tag = "rewritten" if kind == "rewrite" else kind.split("-")[1]
                result = next(folder.glob(f"{stem}.{tag}*.docx"), None)
                ok = bad = changed = 0
                if result is not None:
                    texto.tool("open_document", {"path": str(result)})
                    blocks = df.paragraphs(texto.tool("inspect_document", {})) or []
                    for b, src in zip(blocks, source, strict=False):
                        if b.text != src:
                            changed += 1
                        if kind != "rewrite":
                            ok, bad = (ok + 1, bad) if numbers_kept(src, b.text) else (ok, bad + 1)
                    result.unlink()
                chars = sum(len(s) for s in source)
                rows.append(
                    f"{kind}\t{size}\t{chars}\t{out['seconds']:.1f}\t{out['seconds'] / size:.2f}"
                    f"\t{changed}\t{size - changed}\t{ok}\t{bad}"
                )
                print(rows[-1], flush=True)
        texto.close()
    Path(args.out).write_text("\n".join(rows) + "\n", encoding="utf-8")
    return 0


def lang_name(code: str) -> str:
    return {
        "es": "Spanish",
        "uk": "Ukrainian",
        "pl": "Polish",
        "de": "German",
        "fr": "French",
        "it": "Italian",
        "ro": "Romanian",
        "cs": "Czech",
        "lt": "Lithuanian",
        "ca": "Catalan",
        "gl": "Galician",
        "eu": "Basque",
        "pt": "Portuguese",
    }[code]


if __name__ == "__main__":
    sys.exit(main())
