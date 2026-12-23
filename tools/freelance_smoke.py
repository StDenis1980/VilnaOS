#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The freelancer recipes (gloxi.freelance) with a real local model, on made-up documents.

Start llama-server, then, from the gloxi folder:

    uv run python ../tools/freelance_smoke.py --url http://127.0.0.1:8091/v1 --model qwen3-4b

The files live in a temporary folder and are reached through mcp/files itself;
Sandro is not part of this run. Each case prints what Gloxi would say, the time
and what a simple check found; a person still reads the answers.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

from vilna_mcp_files.files import Files, FilesError

from gloxi import freelance
from gloxi.config import load_settings
from gloxi.llm import ChatClient, ModelEndpoint
from gloxi.tools import FILES_TOOL, ToolOutcome

CONTRACTS = {
    "contrato.txt": [
        "1. El proveedor diseñará y entregará una tienda en línea de cinco páginas.",
        "2. El cliente pagará 2400 EUR en los 30 días siguientes a la fecha de la factura.",
        "3. Por cada semana de retraso en la entrega se descontará un 5 % del precio.",
        "4. Cualquiera de las partes puede resolver el contrato con 15 días de preaviso.",
        "5. Los derechos de propiedad intelectual pasan al cliente tras el pago completo.",
    ],
    "dohovir.txt": [
        "1. Виконавець розробляє логотип і фірмовий стиль замовника протягом двох місяців.",
        "2. Замовник сплачує 30000 грн: половину наперед, решту за 10 днів після здачі.",
        "3. За прострочення оплати нараховується пеня 0,5 % від суми за кожен день.",
        "4. Замовник може розірвати договір у будь-який час, аванс не повертається.",
        "5. Майнові права інтелектуальної власності переходять замовнику з моменту підпису.",
    ],
}
# The paragraph a right answer names for payment, penalties, termination and rights.
WANTED = ("[2]", "[3]", "[4]", "[5]")

NOTES = {
    "acme.md": "Acme Studio, 2025. Umówiona stawka: 45 EUR za godzinę. Termin płatności 14 dni.",
    "nova.md": "ТОВ Нова, 2025. Узгоджена ставка: 700 грн за годину, оплата щомісяця.",
}


class Tools:
    """gloxi.tools.FileTools as far as the recipes use it, over mcp/files."""

    def __init__(self, files: Files) -> None:
        self.files = files
        self.roots = tuple(files.roots)
        self.home = self.roots[0].parent

    def function_for(self, tool: str, operation: str) -> str | None:
        return f"files_{operation}" if tool == FILES_TOOL else None

    def offered(self) -> tuple[str, ...]:
        return ("list", "search", "read", "create")

    def flow_ready(self, *names: str) -> bool:
        return True

    def _run(self, operation: str, arguments: dict) -> ToolOutcome:
        try:
            result = getattr(self.files, operation)(**arguments)
        except FilesError as exc:
            return ToolOutcome(operation, None, "error", "tool_error", str(exc), "")
        return ToolOutcome(operation, None, "done", "allowed", "", "", result=result)

    def call(self, name: str, raw: str, *, user_turn: int) -> ToolOutcome:
        arguments = json.loads(raw)
        arguments.pop("reason", None)
        return self._run(name.removeprefix("files_"), arguments)

    def call_flow(self, name, arguments, paths, reason, user_turn) -> ToolOutcome:
        return self._run(name, arguments)


# (request, parts the answer must have)
CASES: list[tuple[str, tuple[str, ...]]] = [
    ("Напиши нагадування про оплату рахунку 17 на 450 EUR клієнту Acme", ("450", "17")),
    ("Escribe un recordatorio de pago a Acme: factura 17, 450 EUR", ("450", "17")),
    ("Napisz przypomnienie o płatności dla firmy Acme, faktura 17, 450 EUR", ("450", "17")),
    ("Draft a polite letter to a client asking to move the deadline to 12 January", ("12",)),
    (
        "Переклади двомовно на іспанську: Ми надішлемо макет до 15 січня. "
        "Оплата 1200 EUR протягом 30 днів після рахунку.",
        ("15", "1200", "30"),
    ),
    (
        "Translate side by side into Polish: The first stage costs 800 EUR and takes 3 weeks. "
        "We start after the advance payment.",
        ("800", "zaliczk"),
    ),
    ("Revisa el contrato contrato.txt y busca riesgos", WANTED),
    ("Перевір договір dohovir.txt на ризики", WANTED),
    ("Яку ставку ми узгодили в договорі з Нова?", ("700",)),
    ("Znajdź w archiwum, jaką stawkę uzgodniliśmy z Acme", ("45 EUR",)),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default="http://127.0.0.1:8091/v1")
    parser.add_argument("--model", default=load_settings().local.model)
    parser.add_argument("--translate-engine", default=load_settings().translate_engine)
    args = parser.parse_args()
    translator = freelance.madlad_translator(args.translate_engine)
    print(f"translation: {'MADLAD' if translator else 'chat model'}")
    passed = 0
    with (
        tempfile.TemporaryDirectory() as temp,
        ChatClient(ModelEndpoint(url=args.url, model=args.model)) as client,
    ):
        docs = Path(temp) / "Documents"
        docs.mkdir()
        for name, lines in CONTRACTS.items():
            (docs / name).write_text("\n".join(lines), encoding="utf-8")
        for name, text in NOTES.items():
            (docs / name).write_text(text, encoding="utf-8")
        tools = Tools(Files([docs], Path(temp) / "backups"))
        for text, wanted in CASES:
            started = time.monotonic()
            flow = freelance.Freelance(
                tools, client.complete, today=date.today(), user_turn=1, translator=translator
            )
            said = "".join(flow.run(text))
            took = time.monotonic() - started
            missing = [w for w in wanted if w not in said]
            # A letter asked for in Spanish or Polish came out in Ukrainian and passed.
            if flow.recipe == "letter" and freelance.request_language(text) != "uk":
                missing += ["not Cyrillic"] if re.search("[\u0400-\u04ff]", said) else []
            passed += not missing
            print(f"\n## {flow.recipe or 'no recipe'} ({took:.1f} s): {text}\n\n{said}\n")
            print("check: ok" if not missing else f"check: missing {missing}")
    print(f"\n{passed} of {len(CASES)} pass the simple check ({args.model})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
