#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Why the mail task fails more often in Galician and Basque, step by step (D113).

    python3 tools/mail_gl_eu_report.py
    python3 tools/mail_gl_eu_report.py --json report.json --output report.md

No model is run. For each step of "read the email, add the event, prepare the
answer" that Gloxi itself does, the report counts offline how often it goes
right for the phrases of ``tests/data/mail_gl_eu_cases.toml`` (invented names):

1. ``wants``       the message takes the fixed steps of ``gloxi.mail_flow``;
2. ``offered``     the four functions the model needs are among the eight it is
                   offered, with the stems picker and with the BM25 picker;
3. ``language``    ``mail_flow.language`` finds the language of the message, so
                   the fixed sentences come in it;
4. ``reply``       the reply to the sender, written in the language of the email,
                   passes the bench's draft check; a reply in another language
                   does not;
5. ``say``         the fixed sentences of ``mail_flow.SAY`` are told as the
                   language they are written in (the check of the whole answer);
6. ``forms``       the stems of ``program_words.toml`` catch the word forms.

What a model does with the email (the weekday, the day, the time, the language
of its reply) cannot be counted here; the report says so at the end.

Python standard library and Gloxi only; reads the repository, never the network.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

CASES = Path(__file__).resolve().parent.parent / "tests" / "data" / "mail_gl_eu_cases.toml"
LANGS = ("gl", "eu")
# The functions the model needs: one way to find the email, and the three steps.
FIND = ("list_messages", "search_messages")
STEPS = (
    ("org.vilna.mcp.mail", "read_message"),
    ("org.vilna.mcp.calendar", "create_event"),
    ("org.vilna.mcp.mail", "save_draft"),
)
MAIL = "org.vilna.mcp.mail"


def load_cases(path: Path | None = None) -> dict[str, Any]:
    """The phrases file as a dict with ``request``, ``reply``, ``forms`` and ``overmatch``."""
    return tomllib.loads((path or CASES).read_text(encoding="utf-8"))


def rate(hit: int, total: int) -> str:
    return f"{hit}/{total}"


def offers_all(text: str, picker: str, listed: list[dict[str, Any]] | None = None) -> bool:
    """Whether the eight functions offered for ``text`` hold what the scenario needs."""
    from gloxi.bench import pick

    programs = listed if listed is not None else pick.listed_programs()
    previous = os.environ.get("GLOXI_TOOLS_PICKER")
    os.environ["GLOXI_TOOLS_PICKER"] = picker
    try:
        tools = pick.file_tools(programs)
    finally:
        if previous is None:
            os.environ.pop("GLOXI_TOOLS_PICKER", None)
        else:
            os.environ["GLOXI_TOOLS_PICKER"] = previous
    tools.offered()
    names = set(pick.offered_names(tools, text))
    found = any(tools.function_for(MAIL, op) in names for op in FIND)
    return found and all(tools.function_for(t, op) in names for t, op in STEPS)


def request_stats(cases: dict[str, Any], lang: str, listed: list[dict[str, Any]]) -> dict[str, Any]:
    """Steps 1 to 3 for the requests of one language, by set."""
    from gloxi import mail_flow
    from gloxi.bench import pick
    from gloxi.bench.mail_scenario import REQUESTS

    tools = pick.file_tools(listed)
    tools.offered()
    sets: dict[str, list[str]] = {"bench": list(REQUESTS[lang])}
    for case in cases["request"]:
        if case["lang"] == lang:
            sets.setdefault(case["set"], []).append(case["text"])
    out: dict[str, Any] = {}
    for name, texts in sets.items():
        out[name] = {
            "n": len(texts),
            "wants": sum(mail_flow.wants(tools, t) for t in texts),
            "language": sum(mail_flow.language(t) == lang for t in texts),
            "offered_stems": sum(offers_all(t, "stems", listed) for t in texts),
            "offered_bm25": sum(offers_all(t, "bm25", listed) for t in texts),
        }
    return out


def reply_stats(cases: dict[str, Any], lang: str) -> dict[str, Any]:
    """Step 4: the draft check on good replies and on replies in another language."""
    from gloxi.bench import _lang_ok
    from gloxi.bench.mail_scenario import ACCOUNT, MESSAGE_ID, SENDER, _good_draft

    out: dict[str, Any] = {}
    for case in cases["reply"]:
        if case["lang"] != lang:
            continue
        draft = {
            "to": [SENDER],
            "in_reply_to": MESSAGE_ID,
            "account": ACCOUNT,
            "text": case["text"],
        }
        kind = "wrong" if case.get("wrong") else "good"
        row = out.setdefault(f"{case['set']}_{kind}", {"n": 0, "draft": 0, "lang": 0})
        row["n"] += 1
        row["draft"] += _good_draft(lang, draft)
        row["lang"] += _lang_ok(case["text"], lang)
    return out


def say_stats() -> dict[str, Any]:
    """Step 5: the fixed sentences, told as the language they are written in."""
    from gloxi import mail_flow
    from gloxi.bench import guess_language

    total = hit = 0
    missed: dict[str, list[str]] = {}
    for lang, lines in mail_flow.SAY.items():
        want = "ca" if lang == "ca@valencia" else lang
        for key, text in lines.items():
            shown = text.format(title="Marta", when="27.11.2026, 15:00", to="marta@example.com")
            total += 1
            if guess_language(shown) == want:
                hit += 1
            else:
                missed.setdefault(lang, []).append(key)
    return {"n": total, "hit": hit, "missed": missed}


def forms_stats(cases: dict[str, Any]) -> dict[str, Any]:
    """Step 6: word forms that reach a stem of their operation, and words that must not."""
    from gloxi.tools import _folded_words, _has, _stems

    def hits(tool: str, operation: str, word: str) -> bool:
        folded = _folded_words(word)
        return any(_has(folded, stem) for stem in _stems(tool, operation))

    out: dict[str, Any] = {}
    for form in cases["forms"]:
        words = form["words"]
        row = out.setdefault(form["lang"], {"n": 0, "hit": 0, "missed": []})
        for word in words:
            row["n"] += 1
            if hits(form["tool"], form["operation"], word):
                row["hit"] += 1
            else:
                row["missed"].append(f"{form['operation']}:{word}")
    over = [w for block in cases["overmatch"] for w in block["words"]]
    caught = [
        w
        for w in over
        for form in cases["forms"]
        if form["lang"] in LANGS and hits(form["tool"], form["operation"], w)
    ]
    out["overmatch"] = sorted(set(caught))
    return out


def build(path: Path | None = None) -> dict[str, Any]:
    """Every number of the report."""
    from gloxi.bench import pick

    cases = load_cases(path)
    listed = pick.listed_programs()
    return {
        "requests": {lang: request_stats(cases, lang, listed) for lang in LANGS},
        "replies": {lang: reply_stats(cases, lang) for lang in LANGS},
        "say": say_stats(),
        "forms": forms_stats(cases),
    }


def markdown(data: dict[str, Any]) -> str:
    lines = [
        "# Mail in Galician and Basque, step by step (offline)",
        "",
        "## Steps 1-3: the message (wants, offered functions, language)",
        "",
        "| lang | set | n | wants | language | offered (stems) | offered (bm25) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for lang, sets in data["requests"].items():
        for name, row in sets.items():
            n = row["n"]
            lines.append(
                f"| {lang} | {name} | {n} | {rate(row['wants'], n)} | "
                f"{rate(row['language'], n)} | {rate(row['offered_stems'], n)} | "
                f"{rate(row['offered_bm25'], n)} |"
            )
    lines += [
        "",
        "## Step 4: the reply to the sender",
        "",
        "| lang | set | n | draft check says yes | language check says yes |",
        "| --- | --- | --- | --- | --- |",
    ]
    for lang, sets in data["replies"].items():
        for name, row in sets.items():
            lines.append(
                f"| {lang} | {name} | {row['n']} | {rate(row['draft'], row['n'])} | "
                f"{rate(row['lang'], row['n'])} |"
            )
    say = data["say"]
    lines += [
        "",
        "## Step 5: the fixed sentences",
        "",
        f"Told as their own language: {rate(say['hit'], say['n'])}.",
    ]
    for lang, keys in say["missed"].items():
        lines.append(f"- {lang}: {', '.join(keys)}")
    lines += ["", "## Step 6: word forms and stems", ""]
    for lang in LANGS:
        row = data["forms"][lang]
        lines.append(
            f"- {lang}: {rate(row['hit'], row['n'])}"
            + (f", missed {row['missed']}" if row["missed"] else "")
        )
    lines.append(f"- words that hit a new stem by mistake: {data['forms']['overmatch'] or 'none'}")
    lines += [
        "",
        "Not counted offline: the weekday, the day and the time a model reads from the email,",
        "and the language of the reply it writes. Those need a real model.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline report on the mail task in gl and eu.")
    parser.add_argument("--cases", type=Path, help="phrases file (default: tests/data)")
    parser.add_argument("--json", type=Path, help="also write the numbers as JSON")
    parser.add_argument("--output", type=Path, help="write the Markdown here instead of stdout")
    args = parser.parse_args(argv)
    try:
        data = build(args.cases)
    except (OSError, tomllib.TOMLDecodeError, KeyError) as exc:
        print(f"mail_gl_eu_report: {exc}", file=sys.stderr)
        return 2
    text = markdown(data)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    if args.json:
        args.json.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
