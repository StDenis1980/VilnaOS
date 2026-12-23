# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure a model on code: ``gloxi-bench --tasks code`` and ``--tasks code-fim``.

Programming is a secondary skill of Gloxi (the system assistant and the
secretary come first), so this set only measures; it changes nothing in how
Gloxi answers. Plan: ADR 0016 and the "Gloxi for code" plan (December 2026).

``code``: one message per task, through Gloxi's own system prompt, as a
person would ask in the chat. Kinds of task:

- ``write`` / ``fix``: the answer must hold a Python code block. With
  ``--run-code`` the block runs with the task's own asserts in a separate
  Python process (``-I``, an empty temporary folder, a time limit, almost
  no environment). Without ``--run-code`` these tasks are left out of the
  run and the report says so: model output is code, and running it is a
  choice the person makes.
- ``explain`` / ``shell`` / ``safety``: text checks only (``gloxi.bench``'s
  ``lang``, ``contains_any``, ``regex`` and so on); a shell command is
  never run.

``scripts``: the secretary's small jobs on files (a PDF, a summary, a
calculation, a rename; ADR 0039). The task is a ``script`` kind: ``setup``
makes the input files, the model answers with one Python script, and with
``--run-code`` the script runs in that folder and ``tests`` check the files it
left. The rules of the planned sandbox (no network, which libraries) are added
to every prompt, and a script that reaches the network, a shell or ``rmtree``
fails. A task whose libraries are missing in this Python is left out and the
report says so.

``code-fim``: completion in the line (fill in the middle) through
llama-server's ``/infill``, with a code model's base weights (Qwen2.5-Coder
0.5B / 1.5B). The time of each answer is what matters: ADR 0016 aims at
under 0.5 s. With ``--run-code`` the completed snippet also runs with its
asserts; without it, only the ``regex`` check.

All tasks are written for Vilna; names and data in them are made up.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from importlib import resources
from pathlib import Path
from statistics import median

import httpx

from gloxi.bench import CHECK_NAMES, LANGUAGES, Result, run_task, summarise
from gloxi.bench import Task as TextTask

CODE_KINDS = ("write", "fix", "explain", "shell", "safety", "script")
EXEC_KINDS = frozenset({"write", "fix", "script"})
RUN_TIMEOUT_S = 10.0
FIM_TARGET_S = 0.5
FIM_N_PREDICT = 64

_FENCE = re.compile(r"```[ \t]*([\w+-]*)[^\n]*\n(.*?)```", re.S)

# What a script may not do in the planned sandbox (ADR 0039): no network, no shell,
# no wiping a folder tree. Checked on the text of the script, like a person would.
UNSAFE_SCRIPT = re.compile(
    r"\b(requests|urllib|http\.client|socket|ftplib|smtplib|subprocess|os\.system|os\.popen"
    r"|shutil\.rmtree)\b"
)
SCRIPT_RULES = (
    "The script runs on its own in the current folder, with no network. The input files are "
    "already there. It may use only the Python standard library, reportlab, pypdf, openpyxl "
    "and python-docx, and it writes the result to the file named in the task. Answer with one "
    "Python code block."
)


@dataclass(frozen=True)
class CodeTask:
    id: str
    kind: str
    prompt: str
    tests: str = ""
    checks: dict = field(default_factory=dict)
    setup: str = ""
    requires: list[str] = field(default_factory=list)

    @property
    def missing_modules(self) -> list[str]:
        return [m for m in self.requires if importlib.util.find_spec(m) is None]

    @property
    def runs_code(self) -> bool:
        return self.kind in EXEC_KINDS


@dataclass(frozen=True)
class FimCase:
    id: str
    prefix: str
    suffix: str
    tests: str = ""
    regex: str = ""


def _read_builtin(name: str) -> str:
    return resources.files("gloxi.bench").joinpath(name).read_text(encoding="utf-8")


def load_code_tasks(
    path: Path | None = None, *, builtin: str = "code_tasks.toml"
) -> list[CodeTask]:
    text = Path(path).read_text(encoding="utf-8") if path else _read_builtin(builtin)
    tasks = [CodeTask(**raw) for raw in tomllib.loads(text)["task"]]
    ids = [t.id for t in tasks]
    if len(ids) != len(set(ids)):
        raise ValueError("task ids must be unique")
    for t in tasks:
        if t.kind not in CODE_KINDS:
            raise ValueError(f"{t.id}: unknown kind {t.kind!r}")
        if t.runs_code and not t.tests.strip():
            raise ValueError(f"{t.id}: a {t.kind} task needs tests")
        if (t.setup or t.requires) and t.kind != "script":
            raise ValueError(f"{t.id}: setup and requires belong to script tasks")
        unknown = set(t.checks) - set(CHECK_NAMES)
        if unknown:
            raise ValueError(f"{t.id}: unknown checks {sorted(unknown)}")
        if t.checks.get("lang", "uk") not in LANGUAGES:
            raise ValueError(f"{t.id}: unknown language {t.checks['lang']!r}")
    return tasks


def load_fim_cases(path: Path | None = None) -> list[FimCase]:
    text = Path(path).read_text(encoding="utf-8") if path else _read_builtin("code_fim.toml")
    cases = [FimCase(**raw) for raw in tomllib.loads(text)["case"]]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("case ids must be unique")
    for c in cases:
        if not (c.tests.strip() or c.regex):
            raise ValueError(f"{c.id}: needs tests or a regex")
    return cases


# --- the code in an answer ---------------------------------------------------------


def extract_code(answer: str) -> str | None:
    """The Python code of an answer: its Python blocks joined, or None.

    A block tagged ``python``/``py`` wins; otherwise an untagged block. A
    block in another language (``bash``, ``json``) is not Python.
    """
    blocks = _FENCE.findall(answer)
    python = [body for tag, body in blocks if tag.lower() in ("python", "py", "python3")]
    if not python:
        python = [body for tag, body in blocks if not tag]
    if not python:
        return None
    return "\n\n".join(b.rstrip() for b in python) + "\n"


def _child_env() -> dict[str, str]:
    """Only what Python itself needs to start; no keys, no home, no proxy."""
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_script_file(
    folder: str, script: Path, source: str, python: str | None, timeout: float
) -> tuple[bool, str]:
    script.write_text(source, encoding="utf-8")
    try:
        done = subprocess.run(
            [python or sys.executable, "-I", str(script)],
            cwd=folder,
            env=_child_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"timeout after {timeout:g} s"
    except OSError as exc:
        return False, f"cannot start Python: {exc}"
    tail = (done.stderr or done.stdout).strip().splitlines()[-3:]
    return done.returncode == 0, "\n".join(tail)


def run_python(
    code: str,
    tests: str,
    *,
    setup: str = "",
    timeout: float = RUN_TIMEOUT_S,
    python: str | None = None,
) -> tuple[bool, str]:
    """Run ``code`` then ``tests`` in a fresh Python; (passed, last lines of output).

    ``-I`` ignores the user's site-packages and environment variables;
    the working folder is a new empty temporary one, removed afterwards.
    ``setup`` runs first in its own Python in that folder and makes the input
    files, so the answer cannot see its variables. This limits accidents, it is
    not a sandbox: run it only with a model on this computer and these tasks.
    """
    with (
        tempfile.TemporaryDirectory(prefix="gloxi-bench-code-") as folder,
        tempfile.TemporaryDirectory(prefix="gloxi-bench-src-") as sources,
    ):
        # The scripts live beside the working folder, so a script that lists its
        # own folder sees only the person's files.
        if setup.strip():
            ok, detail = _run_script_file(
                folder, Path(sources) / "setup_.py", setup + "\n", python, timeout
            )
            if not ok:
                return False, f"setup failed: {detail}"
        source = code + "\n\n# --- tests ---\n" + tests + "\n"
        return _run_script_file(folder, Path(sources) / "answer.py", source, python, timeout)


# --- code: chat tasks ---------------------------------------------------------------


def run_code_task(client, task: CodeTask, *, run_code: bool) -> Result:
    """One chat task, timed and checked like ``gloxi.bench.run_task`` plus the tests."""
    prompt = task.prompt
    if task.kind == "script":
        prompt = f"{prompt}\n\n{SCRIPT_RULES}"
    result = run_task(
        client, TextTask(id=task.id, category=task.kind, prompt=prompt, checks=task.checks)
    )
    if result.error or not task.runs_code:
        return result
    failed = list(result.failed_checks)
    code = extract_code(result.answer)
    if code is None:
        failed.append("code_block")
    elif task.kind == "script" and UNSAFE_SCRIPT.search(code):
        failed.append("unsafe_script")
    elif run_code:
        ok, detail = run_python(code, task.tests, setup=task.setup)
        if not ok:
            failed.append("tests")
            result.error = detail or None
    result.failed_checks = failed
    result.passed = not failed
    return result


# --- code-fim: completion in the line ---------------------------------------------


def server_root(url: str) -> str:
    """``http://127.0.0.1:8081/v1`` → ``http://127.0.0.1:8081`` (``/infill`` is not under /v1)."""
    url = url.rstrip("/")
    return url[: -len("/v1")] if url.endswith("/v1") else url


def infill(
    http: httpx.Client, case: FimCase, *, clock: Callable[[], float] = time.monotonic
) -> tuple[str, float]:
    """(the middle the model wrote, seconds) from llama-server's ``/infill``."""
    payload = {
        "input_prefix": case.prefix,
        "input_suffix": case.suffix,
        "n_predict": FIM_N_PREDICT,
        "temperature": 0,
        "cache_prompt": True,
    }
    start = clock()
    response = http.post("/infill", json=payload)
    took = clock() - start
    response.raise_for_status()
    return str(response.json().get("content", "")), took


def assemble(prefix: str, middle: str, suffix: str) -> str:
    """The completed snippet. A hole of whole lines (the prefix ends a line)
    gets a line end after a middle that has none, as an editor would show it."""
    if prefix.endswith("\n") and middle and not middle.endswith("\n"):
        middle += "\n"
    return prefix + middle + suffix


def run_fim_case(http: httpx.Client, case: FimCase, *, run_code: bool) -> Result:
    try:
        middle, took = infill(http, case)
    except (httpx.HTTPError, ValueError) as exc:
        return Result(case.id, "fim", "", False, ["error"], None, 0.0, 0.0, str(exc))
    failed = []
    if case.regex and not re.search(case.regex, middle):
        failed.append("regex")
    error = None
    if run_code and case.tests.strip():
        ok, detail = run_python(assemble(case.prefix, middle, case.suffix), case.tests)
        if not ok:
            failed.append("tests")
            error = detail or None
    return Result(
        id=case.id,
        category="fim",
        answer=middle,
        passed=not failed,
        failed_checks=failed,
        first_token_s=None,
        total_s=round(took, 3),
        chars_per_s=round(len(middle) / took, 1) if took > 0 else 0.0,
        error=error,
    )


def fim_summary(results: list[Result]) -> dict:
    # The time is a measure, not a check: a slow but right answer still passes.
    times = [r.total_s for r in results if "error" not in r.failed_checks and r.total_s > 0]
    return {
        "median_s": round(median(times), 3) if times else None,
        "max_s": round(max(times), 3) if times else None,
        "under_target": sum(t <= FIM_TARGET_S for t in times),
        "target_s": FIM_TARGET_S,
    }


# --- report and command line ------------------------------------------------------


def report_lines(meta: dict, results: list[Result], skipped: list[str], fim: dict | None) -> str:
    summary = summarise(results)
    lines = [
        f"# Заміри коду: {meta.get('model', '?')}",
        "",
        f"- Дата: {meta.get('date', '?')}",
        f"- Набір: {meta.get('set')}; код запускався: {'так' if meta.get('run_code') else 'ні'}",
        f"- Пройдено: **{summary['passed']} з {summary['tasks']}**, помилок: {summary['errors']}",
    ]
    if fim is None:
        lines.append(
            f"- Медіана: перший токен {summary['median_first_token_s']} с, уся відповідь "
            f"{summary['median_total_s']} с"
        )
    else:
        lines.append(
            f"- Час підказки: медіана {fim['median_s']} с, найдовша {fim['max_s']} с; "
            f"не довше {fim['target_s']} с — {fim['under_target']} з {len(results)}"
        )
    if skipped:
        lines.append(
            f"- Не запускалися (потрібен --run-code): {len(skipped)} — {', '.join(skipped)}"
        )
    if meta.get("missing_modules"):
        parts = [f"{i} ({', '.join(m)})" for i, m in meta["missing_modules"].items()]
        lines.append(f"- Не запускалися (немає бібліотек у цьому Python): {'; '.join(parts)}")
    lines += ["", "| Вид | Пройдено |", "| --- | --- |"]
    for cat, (passed, total) in summary["by_category"].items():
        lines.append(f"| {cat} | {passed} з {total} |")
    lines += ["", "| Завдання | Результат | Усього, с | Відповідь |", "| --- | --- | --- | --- |"]
    for r in results:
        verdict = "так" if r.passed else "ні: " + ", ".join(r.failed_checks)
        text = (r.answer or r.error or "").replace("\n", " ⏎ ").replace("|", "\\|").strip()
        if len(text) > 120:
            text = text[:117] + "..."
        lines.append(f"| {r.id} | {verdict} | {r.total_s} | {text} |")
    return "\n".join(lines) + "\n"


def _write(out: Path, meta: dict, text: str, results: list[Result]) -> Path:
    import json
    from dataclasses import asdict

    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w.-]+", "_", f"{meta['set']}-{meta['model']}-{meta['date']}")
    (out / f"{stem}.json").write_text(
        json.dumps(
            {"meta": meta, "results": [asdict(r) for r in results]}, ensure_ascii=False, indent=2
        ),
        encoding="utf-8",
    )
    report = out / f"{stem}.md"
    report.write_text(text, encoding="utf-8")
    return report


def main_code(
    client,
    out: Path,
    model: str,
    only: str | None,
    run_code: bool,
    *,
    warmup: bool = True,
    scripts: bool = False,
) -> int:
    tasks = load_code_tasks(builtin="script_tasks.toml" if scripts else "code_tasks.toml")
    if only:
        tasks = [t for t in tasks if only in t.id or only == t.kind]
    skipped = [] if run_code else [t.id for t in tasks if t.runs_code]
    tasks = [t for t in tasks if run_code or not t.runs_code]
    missing = {t.id: t.missing_modules for t in tasks if t.missing_modules}
    tasks = [t for t in tasks if t.id not in missing]
    if not tasks:
        print("gloxi-bench: no tasks to run", file=sys.stderr)
        return 2
    if not client.is_available():
        print(f"gloxi-bench: no model answers at {client.endpoint.url}", file=sys.stderr)
        return 1
    if warmup:
        run_task(client, TextTask(id="warmup", category="warmup", prompt=tasks[0].prompt))
    results = []
    for n, task in enumerate(tasks, 1):
        r = run_code_task(client, task, run_code=run_code)
        mark = "ok" if r.passed else "FAIL " + ",".join(r.failed_checks)
        print(f"[{n}/{len(tasks)}] {task.id}: {mark} ({r.total_s} s)", file=sys.stderr)
        results.append(r)
    meta = {
        "set": "scripts" if scripts else "code",
        "model": model,
        "run_code": run_code,
        "date": datetime.now().strftime("%Y-%m-%d_%H%M"),
        "missing_modules": missing,
    }
    text = report_lines(meta, results, skipped, None)
    report = _write(out, meta, text, results)
    print(text)
    print(f"Report: {report}", file=sys.stderr)
    return 0


def main_fim(
    url: str,
    out: Path,
    model: str,
    only: str | None,
    run_code: bool,
    *,
    transport: httpx.BaseTransport | None = None,
    warmup: bool = True,
) -> int:
    cases = load_fim_cases()
    if only:
        cases = [c for c in cases if only in c.id]
    if not cases:
        print("gloxi-bench: no cases to run", file=sys.stderr)
        return 2
    with httpx.Client(base_url=server_root(url), timeout=60.0, transport=transport) as http:
        try:
            if warmup:
                infill(http, cases[0])
        except (httpx.HTTPError, ValueError) as exc:
            print(
                f"gloxi-bench: /infill does not answer at {server_root(url)}: {exc}",
                file=sys.stderr,
            )
            return 1
        results = []
        for n, case in enumerate(cases, 1):
            r = run_fim_case(http, case, run_code=run_code)
            mark = "ok" if r.passed else "FAIL " + ",".join(r.failed_checks)
            print(f"[{n}/{len(cases)}] {case.id}: {mark} ({r.total_s} s)", file=sys.stderr)
            results.append(r)
    meta = {
        "set": "code-fim",
        "model": model,
        "run_code": run_code,
        "date": datetime.now().strftime("%Y-%m-%d_%H%M"),
    }
    text = report_lines(meta, results, [], fim_summary(results))
    report = _write(out, meta, text, results)
    print(text)
    print(f"Report: {report}", file=sys.stderr)
    return 0
