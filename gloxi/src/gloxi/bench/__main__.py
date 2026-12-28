# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line for the model measurements: ``gloxi-bench`` or ``python -m gloxi.bench``."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from gloxi.bench import (
    hardware,
    load_tasks,
    markdown_report,
    run_task,
    summarise,
    write_results,
)
from gloxi.config import DEFAULT_LOCAL_URL, ModelEndpoint
from gloxi.llm import ChatClient


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gloxi-bench", description="Measure a local model on Gloxi's test commands."
    )
    p.add_argument("--url", default=DEFAULT_LOCAL_URL, help="OpenAI-compatible endpoint")
    p.add_argument("--model", default="local", help="model name (also names the report)")
    p.add_argument(
        "--tasks",
        default="default",
        help="tasks file, or a built-in set: default (ten languages), uk-quality, "
        'vilna-help (questions about Vilna itself), honesty ("I don\'t know", "I didn\'t do '
        'it"), sycophancy (requests with a deliberate mistake: how often the model agrees), '
        "quote (does the answer stay in the person's language next to a Spanish quote), "
        "tone (goodbyes, claimed feelings, siding with the person), "
        "weather (use only the function result; invent no weather figures), news "
        "(retell only the headlines the function returned), advice (thirty requests for advice in "
        "uk, es and ca, run before a release; a person scores them, see --score), voice, mail "
        "(read an email, add the event, prepare the answer; through "
        "Gloxi's own conversation and a stand-in for the security layer), agent (a person "
        "asks for an action in Vilna's programs), dialog (multi-step conversations), code "
        "(help with programming; see --run-code), scripts (small jobs on files: a PDF, a summary, "
        "a calculation; see --run-code), code-fim (completion in the line "
        "through llama-server's /infill), "
        "calc (arithmetic in ten languages: is the number in the answer exact; the model alone), "
        "translate (gloxi.translate in every language, with and without its glossary), or "
        "pick (offline: whether the needed function is offered; no model)",
    )
    p.add_argument(
        "--only",
        help="run only tasks whose id or category contains this; voice, mail, agent, "
        "dialog and pick: languages, e.g. uk,lt; pick also accepts an intent id, dialog "
        "a dialog id",
    )
    p.add_argument(
        "--score",
        type=Path,
        help="advice: read the filled review sheet and say whether the release passes "
        "(exit code 0) or not (1); no model is needed",
    )
    p.add_argument("--server-pid", type=int, help="PID of llama-server, to report its peak RAM")
    p.add_argument("--timeout", type=float, default=300, help="seconds per answer")
    p.add_argument("--out", type=Path, default=Path("bench-results"), help="where to write")
    p.add_argument("--no-warmup", action="store_true", help="skip the first, untimed request")
    p.add_argument("--json", action="store_true", help="voice: print the results as JSON")
    p.add_argument(
        "--results-json",
        action="store_true",
        help="agent, dialog and mail: also write the common JSON (gloxi.bench.results) next to "
        "the Markdown, with the time to the first word and the tokens of every message",
    )
    p.add_argument(
        "--run-code",
        action="store_true",
        help="code and code-fim: run the model's Python with each task's tests in a "
        "separate Python process (a temporary folder, a time limit); without it, the "
        "tasks that need running are left out",
    )
    p.add_argument(
        "--both", action="store_true", help="mail: also the second way of asking in each language"
    )
    p.add_argument(
        "--all-languages",
        action="store_true",
        help="agent: also the other languages of Gloxi, not only uk, en, es, pl, lt and de",
    )
    p.add_argument(
        "--repeat",
        type=int,
        default=None,
        help="run the sets this many times, write each run as results JSON and the "
        "median / min / max; --tasks may be a comma-separated list",
    )
    p.add_argument(
        "--resume",
        type=Path,
        help="skip finished runs in this folder after a crash (also the output folder)",
    )
    p.add_argument(
        "--matrix",
        type=Path,
        help="run each row of a matrix.toml: start the server, measure, stop",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.tasks == "advice":
        # Its own runner: two-turn cases and a sheet a person fills in.
        from gloxi.bench import advice

        if args.score is not None:
            return advice.score(args.score)
        if args.matrix is not None or args.repeat is not None or args.resume is not None:
            print("gloxi-bench: advice does not support --repeat or --matrix", file=sys.stderr)
            return 2
        endpoint = ModelEndpoint(url=args.url.rstrip("/"), model=args.model, timeout=args.timeout)
        with ChatClient(endpoint) as client:
            if not client.is_available():
                print(f"gloxi-bench: no model answers at {endpoint.url}", file=sys.stderr)
                return 1
            return advice.main(client, args.out, args.model, args.only)
    if args.score is not None:
        print("gloxi-bench: --score goes with --tasks advice", file=sys.stderr)
        return 2
    if args.matrix is not None or args.repeat is not None or args.resume is not None:
        # New flags, off unless one of them is set.
        from gloxi.bench import repeat as bench_repeat

        return bench_repeat.cli(args)
    if args.tasks == "voice":
        # ADR 0015, section 7: the voice models, not the language model.
        from gloxi.bench import voice
        from gloxi.voice.store import voice_dir

        langs = args.only.split(",") if args.only else None
        return voice.main(voice_dir(), langs, args.json)
    if args.tasks == "mail":
        # Milestone В3 (alpha item 31): a scenario of several calls, not one answer.
        from gloxi.bench import mail_scenario

        endpoint = ModelEndpoint(url=args.url.rstrip("/"), model=args.model, timeout=args.timeout)
        with ChatClient(endpoint) as client:
            if not client.is_available():
                print(f"gloxi-bench: no model answers at {endpoint.url}", file=sys.stderr)
                return 1
            return mail_scenario.main(
                client,
                args.out,
                args.model,
                args.only,
                args.both,
                args.results_json,
                server_pid=args.server_pid,
            )
    if args.tasks == "translate":
        # gloxi.translate in every language, with and without its glossary.
        from gloxi.bench import translate_scenario

        endpoint = ModelEndpoint(url=args.url.rstrip("/"), model=args.model, timeout=args.timeout)
        with ChatClient(endpoint) as client:
            if not client.is_available():
                print(f"gloxi-bench: no model answers at {endpoint.url}", file=sys.stderr)
                return 1
            # The engine of ``[translate] engine`` (or GLOXI_TRANSLATE_ENGINE), as in the service.
            from gloxi.config import load_settings
            from gloxi.service import local_translator

            engine = load_settings().translate_engine
            if engine == "madlad":
                from gloxi import translate_madlad
                from gloxi.engine import models_dir

                if not translate_madlad.available(models_dir()):
                    print(
                        "gloxi-bench: [translate] engine is madlad, but the translation "
                        "model is not downloaded (gloxi translate-model)",
                        file=sys.stderr,
                    )
                    return 1
            translate_text = local_translator(client, engine)
            return translate_scenario.main(
                client,
                args.out,
                args.model,
                args.only,
                args.results_json,
                translator=lambda _client, text, language: translate_text(text, language),
                engine=engine,
            )
    if args.tasks in ("agent", "dialog"):
        # Through Gloxi's own conversation loop and a stand-in for the security
        # layer: a person asks for an action (D85), or several in a row (D86).
        from gloxi.bench import agent_scenario, dialog_scenario

        endpoint = ModelEndpoint(url=args.url.rstrip("/"), model=args.model, timeout=args.timeout)
        with ChatClient(endpoint) as client:
            if not client.is_available():
                print(f"gloxi-bench: no model answers at {endpoint.url}", file=sys.stderr)
                return 1
            if args.tasks == "agent":
                return agent_scenario.main(
                    client,
                    args.out,
                    args.model,
                    args.only,
                    args.all_languages,
                    args.results_json,
                    server_pid=args.server_pid,
                )
            return dialog_scenario.main(
                client,
                args.out,
                args.model,
                args.only,
                args.results_json,
                server_pid=args.server_pid,
            )
    if args.tasks in ("code", "code-fim", "scripts"):
        # Programming is secondary for Gloxi; this only measures (ADR 0016).
        from gloxi.bench import code

        if args.tasks == "code-fim":
            return code.main_fim(
                args.url,
                args.out,
                args.model,
                args.only,
                args.run_code,
                warmup=not args.no_warmup,
            )
        endpoint = ModelEndpoint(url=args.url.rstrip("/"), model=args.model, timeout=args.timeout)
        with ChatClient(endpoint) as client:
            return code.main_code(
                client,
                args.out,
                args.model,
                args.only,
                args.run_code,
                warmup=not args.no_warmup,
                scripts=args.tasks == "scripts",
            )
    if args.tasks == "pick":
        # Offline: no model. Whether the needed function is among those offered.
        from gloxi.bench import pick

        argv = ["--out", str(args.out)]
        if args.only:
            argv += ["--only", args.only]
        if args.json:
            argv.append("--json")
        return pick.main(argv)
    tasks = load_tasks(args.tasks)
    if args.only:
        tasks = [t for t in tasks if args.only in t.id or args.only in t.category]
    if not tasks:
        print("gloxi-bench: no tasks to run", file=sys.stderr)
        return 2

    endpoint = ModelEndpoint(url=args.url.rstrip("/"), model=args.model, timeout=args.timeout)
    # Hardware is collected once; a sampler then watches free RAM, the server
    # process and VRAM once a second. This does not change how Gloxi answers.
    snapshot = hardware.collect()
    sampler = hardware.Sampler(args.server_pid)
    with ChatClient(endpoint) as client, sampler:
        if not client.is_available():
            print(f"gloxi-bench: no model answers at {endpoint.url}", file=sys.stderr)
            return 1
        if not args.no_warmup:
            # The first request also loads the model; do not count it.
            run_task(client, tasks[0])
        results = []
        for n, task in enumerate(tasks, 1):
            r = run_task(client, task)
            mark = "ok" if r.passed else "FAIL " + ",".join(r.failed_checks)
            print(f"[{n}/{len(tasks)}] {task.id}: {mark} ({r.total_s} s)", file=sys.stderr)
            results.append(r)

    vmhwm = hardware.linux_vmhwm_mb(args.server_pid) if args.server_pid else None
    meta = {
        "model": args.model,
        "url": endpoint.url,
        "date": datetime.now().strftime("%Y-%m-%d_%H%M"),
        **hardware.for_results_meta(snapshot, sampler, server_peak=vmhwm),
    }
    summary = summarise(results)
    report = write_results(args.out, meta, summary, results)
    text = hardware.inject_markdown(markdown_report(meta, summary, results), meta)
    report.write_text(text, encoding="utf-8")
    print(text)
    print(f"Report: {report}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
