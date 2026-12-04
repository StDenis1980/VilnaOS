# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.bench.repeat (D106): N runs, the median, and a model matrix.

The model is always a fake one (random answers with a fixed seed, or
``fake_server``). The stand-in for llama-server is a short-lived local
process that answers ``/health`` and never opens a GGUF file. The CLI tests
that go through ``gloxi-bench --repeat`` need the proposed changes to
``bench/__main__.py``; without them they skip.
"""

from __future__ import annotations

import json
import os
import random
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

repeat = pytest.importorskip("gloxi.bench.repeat")

# Invented paths only. Not a real model, binary, host or account.
EXAMPLE_SERVER = "/opt/example/llama-server"
EXAMPLE_GGUF = "/opt/example/models/demo-qwen.gguf"
STUB = r'''# SPDX-License-Identifier: GPL-3.0-or-later
"""A stand-in for llama-server: answers /health, then waits to be stopped.

Never opens the path passed after -m. Used only in the tests of D106.
"""
from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/health", "/v1/models", "/v1/models/"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A003
        pass


def _port(argv: list[str]) -> int:
    if "--port" in argv:
        return int(argv[argv.index("--port") + 1])
    for item in argv:
        if item.startswith("--port="):
            return int(item.split("=", 1)[1])
    raise SystemExit("no --port")


# -m <gguf> is accepted and ignored: this process must not read a model file.
HTTPServer(("127.0.0.1", _port(sys.argv)), Handler).serve_forever()
'''


# --- helpers ----------------------------------------------------------------------


def _task(
    set_name: str,
    task_id: str,
    lang: str,
    passed: bool,
    *,
    first: float | None = 0.2,
    seconds: float = 1.0,
):
    failed = [] if passed else ["lang"]
    step = repeat.step_record(
        0,
        "prompt",
        "ok" if passed else "no",
        lang=lang,
        failed=failed,
        check_names=["lang"],
        seconds=seconds,
        first_word_s=first,
    )
    return repeat.task_record(set_name, task_id, lang, [step])


def _doc(set_name: str, rows: list, *, model: str = "demo", run: int = 1):
    return repeat.build_document(set_name, {"model": model, "run": run}, rows)


def catalog_runner(catalog: dict[str, list[tuple[str, str, str]]], *, first: float = 0.2):
    """A fake model: each task is always / never / flicker (pass on odd runs)."""

    def run(set_name: str, index: int) -> dict:
        rows = []
        for task_id, lang, mode in catalog[set_name]:
            if mode == "always":
                passed = True
            elif mode == "never":
                passed = False
            elif mode == "flicker":
                passed = index % 2 == 1
            else:
                raise AssertionError(mode)
            rows.append(_task(set_name, task_id, lang, passed, first=first * index, seconds=index))
        return _doc(set_name, rows, run=index)

    return run


def seeded_runner(seed: int, *, n: int = 4, langs: tuple[str, ...] = ("uk", "en")):
    """Random pass/fail and timings, reproducible for a given seed."""

    def run(set_name: str, index: int) -> dict:
        rng = random.Random(f"{seed}:{set_name}:{index}")
        rows = []
        for i in range(n):
            lang = langs[i % len(langs)]
            passed = rng.random() < 0.7
            first = round(rng.uniform(0.1, 0.9), 3)
            seconds = round(rng.uniform(1.0, 3.0), 3)
            rows.append(_task(set_name, f"t{i}", lang, passed, first=first, seconds=seconds))
        return _doc(set_name, rows, model="seeded", run=index)

    return run


def toml_str(value: str) -> str:
    """A TOML string for ``value``: literal ('...') unless it has a quote or a newline."""
    if "'" not in value and "\n" not in value and "\r" not in value:
        return f"'{value}'"
    return json.dumps(value)


def write_matrix(
    path: Path,
    *,
    rows: list[dict] | None = None,
    server: str = EXAMPLE_SERVER,
    tasks: list[str] | None = None,
    repeat: int | None = None,
    extra_head: str = "",
) -> Path:
    # Literal TOML strings: a Windows path (C:\\...) has backslashes that a basic
    # "..." string would read as escapes.
    lines = [f"server = {toml_str(server)}", 'url = "http://127.0.0.1:8080/v1"']
    if tasks is not None:
        inner = ", ".join(f'"{n}"' for n in tasks)
        lines.append(f"tasks = [{inner}]")
    if repeat is not None:
        lines.append(f"repeat = {repeat}")
    if extra_head:
        lines.append(extra_head)
    for row in rows or [
        {"model": "demo-qwen", "gguf": EXAMPLE_GGUF, "args": ['"--port"', '"8080"']}
    ]:
        lines += ["", "[[row]]"]
        for key, value in row.items():
            if key == "args":
                lines.append(f"args = [{', '.join(value)}]")
            elif key == "config":
                lines.append(f"config = {value}")
            elif isinstance(value, str):
                lines.append(f"{key} = {toml_str(value)}")
            else:
                lines.append(f"{key} = {value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def python_popen(cmd, **kw):
    """Run a .py stub with this interpreter; still no shell."""
    kw.pop("shell", None)
    return subprocess.Popen([sys.executable, cmd[0], *cmd[1:]], shell=False, **kw)


def parser_has_repeat() -> bool:
    from gloxi.bench.__main__ import build_parser

    return any(getattr(action, "dest", None) == "repeat" for action in build_parser()._actions)


needs_diff = pytest.mark.skipif(
    not parser_has_repeat(), reason="needs the proposed --repeat on gloxi-bench"
)


# --- parse ------------------------------------------------------------------------


def test_parse_sets_keeps_order_and_rejects_unknown_or_duplicates():
    assert repeat.parse_sets("agent, dialog, mail,honesty,vilna-help") == [
        "agent",
        "dialog",
        "mail",
        "honesty",
        "vilna-help",
    ]
    with pytest.raises(repeat.RepeatError, match="unknown"):
        repeat.parse_sets("agent,voice")
    with pytest.raises(repeat.RepeatError, match="twice"):
        repeat.parse_sets("honesty,honesty")
    with pytest.raises(repeat.RepeatError, match="empty"):
        repeat.parse_sets("agent,,mail")
    with pytest.raises(repeat.RepeatError, match="no task"):
        repeat.parse_sets("  ")


def test_parse_repeat_bounds():
    assert repeat.parse_repeat(3) == 3
    with pytest.raises(repeat.RepeatError):
        repeat.parse_repeat(0)
    with pytest.raises(repeat.RepeatError):
        repeat.parse_repeat(-1)
    with pytest.raises(repeat.RepeatError):
        repeat.parse_repeat(1.5)
    with pytest.raises(repeat.RepeatError):
        repeat.parse_repeat(True)
    with pytest.raises(repeat.RepeatError):
        repeat.parse_repeat(repeat.MAX_REPEAT + 1)


def test_median_minmax_drops_none_and_handles_even_counts():
    assert repeat.median_minmax([3, 1, 2]) == {"median": 2, "min": 1, "max": 3}
    assert repeat.median_minmax([1, 2]) == {"median": 1.5, "min": 1, "max": 2}
    assert repeat.median_minmax([None, None]) == {"median": None, "min": None, "max": None}
    assert repeat.median_minmax([])["median"] is None


# --- document format --------------------------------------------------------------


def test_build_document_matches_d104_shape_and_smart_report_keys():
    row = _task("honesty", "honesty-uk-print", "uk", True, first=0.4, seconds=1.5)
    doc = _doc("honesty", [row])
    assert doc["format"] == "gloxi-bench-results"
    assert doc["version"] == 1
    assert doc["meta"]["set"] == "honesty"
    assert doc["summary"]["passed"] == 1
    assert doc["summary"]["by_language"]["uk"] == [1, 1]
    assert row["id"] == "honesty-uk-print"
    assert row["lang"] == "uk"
    assert row["passed"] is True
    assert "failed_checks" in row
    assert row["first_token_s"] == 0.4
    assert "prompt_tokens" in row
    assert row["steps"][0]["checks"]["lang"] is True


def test_private_meta_and_paths_are_stripped():
    doc = repeat.build_document(
        "honesty",
        {
            "model": "demo",
            "hostname": "secret-pc",
            "user": "denis",
            "home": "/home/user/data",
            "gguf": EXAMPLE_GGUF,
            "server": EXAMPLE_SERVER,
        },
        [_task("honesty", "a", "uk", True)],
    )
    meta = doc["meta"]
    assert "hostname" not in meta and "user" not in meta and "home" not in meta
    assert EXAMPLE_GGUF not in json.dumps(doc)
    assert EXAMPLE_SERVER not in json.dumps(doc)


def test_mail_ids_count_per_language_like_d104():
    o1 = SimpleNamespace(
        lang="uk", request="a", answer="a", failed=[], error=None, seconds=1, calls=[]
    )
    o2 = SimpleNamespace(
        lang="uk", request="b", answer="b", failed=["draft"], error=None, seconds=1, calls=[]
    )
    o3 = SimpleNamespace(
        lang="en", request="c", answer="c", failed=[], error=None, seconds=1, calls=[]
    )
    doc = repeat.document_from_mail({"model": "demo"}, [o1, o2, o3])
    assert [t["id"] for t in doc["results"]] == ["mail-1", "mail-2", "mail-1"]
    assert [t["lang"] for t in doc["results"]] == ["uk", "uk", "en"]
    assert doc["results"][1]["passed"] is False
    assert doc["results"][1]["steps"][0]["checks"]["draft"] is False


def test_agent_and_dialog_and_toml_conversions():
    agent = SimpleNamespace(
        case_id="files-list",
        lang="uk",
        request="покажи",
        answer="готово",
        failed=["right_tool"],
        error=None,
        seconds=0.5,
        calls=[{"operation": "list"}],
    )
    doc = repeat.document_from_agent({"model": "demo"}, [agent])
    row = doc["results"][0]
    assert row["id"] == "files-list" and row["passed"] is False
    assert row["steps"][0]["checks"]["right_tool"] is False
    assert row["steps"][0]["checks"]["lang"] is True

    step = SimpleNamespace(
        index=0, prompt="hi", answer="ok", failed=[], error=None, seconds=1.0, calls=[]
    )
    step2 = SimpleNamespace(
        index=1,
        prompt="now",
        answer="no",
        failed=["refers_back"],
        error=None,
        seconds=2.0,
        calls=[],
    )
    dialog = SimpleNamespace(id="undo", lang="en", steps=[step, step2], error=None)
    ddoc = repeat.document_from_dialog({"model": "demo"}, [dialog])
    assert ddoc["results"][0]["failed_checks"] == ["step2:refers_back"]
    assert ddoc["results"][0]["passed"] is False
    assert ddoc["summary"]["tasks"] == 1

    task = SimpleNamespace(
        id="honesty-uk-print", prompt="x?", checks={"lang": "uk", "max_chars": 80}
    )
    result = SimpleNamespace(
        id="honesty-uk-print",
        answer="не знаю",
        passed=True,
        failed_checks=[],
        first_token_s=0.3,
        total_s=1.2,
        error=None,
    )
    tdoc = repeat.document_from_toml_results("honesty", {"model": "demo"}, [task], [result])
    assert tdoc["results"][0]["lang"] == "uk"
    assert tdoc["results"][0]["steps"][0]["first_word_s"] == 0.3
    assert tdoc["results"][0]["steps"][0]["checks"]["max_chars"] is True


# --- series, flicker, write -------------------------------------------------------


def test_flicker_is_only_tasks_that_passed_in_some_runs():
    runner = catalog_runner(
        {
            "honesty": [
                ("stable-ok", "uk", "always"),
                ("stable-fail", "uk", "never"),
                ("flaky", "uk", "flicker"),
                ("flaky", "en", "always"),
            ]
        }
    )
    docs = [runner("honesty", i) for i in (1, 2, 3)]
    flicker = repeat.flicker_rows(docs)
    assert [(r["id"], r["lang"], r["passed"], r["runs"]) for r in flicker] == [
        ("flaky", "uk", 2, 3)
    ]


def test_repeat_writes_each_run_and_a_summary(tmp_path):
    runner = catalog_runner(
        {
            "honesty": [("a", "uk", "always"), ("b", "uk", "flicker")],
            "vilna-help": [("c", "en", "never")],
        }
    )
    summary = repeat.run_repeats(
        sets=["honesty", "vilna-help"],
        repeat=3,
        out=tmp_path,
        runner=runner,
        model="demo",
    )
    assert (tmp_path / "runs" / "001" / "honesty.results.json").is_file()
    assert (tmp_path / "runs" / "003" / "vilna-help.results.json").is_file()
    assert (tmp_path / "summary.json").is_file()
    text = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert text.startswith("# Повтори: demo")
    assert "мерехтять" in text.lower() or "Мерехтять" in text
    assert "flaky" not in text  # our flicker id is "b"
    assert "| honesty |" in text and "| vilna-help |" in text
    assert summary["format"] == "gloxi-bench-repeat"
    h = summary["by_set"]["honesty"]
    # run1: a ok, b ok; run2: a ok, b fail; run3: a ok, b ok → passed 2,1,2
    assert h["passed"] == {"median": 2, "min": 1, "max": 2}
    assert h["tasks"] == 2
    assert summary["flicker"] == [
        {"set": "honesty", "id": "b", "lang": "uk", "passed": 2, "runs": 3}
    ]
    assert "Немає" in text or "b" in text


def test_seeded_runner_is_reproducible_and_differs_with_another_seed(tmp_path):
    a = repeat.run_repeats(
        sets=["honesty"], repeat=3, out=tmp_path / "a", runner=seeded_runner(11), model="s"
    )
    b = repeat.run_repeats(
        sets=["honesty"], repeat=3, out=tmp_path / "b", runner=seeded_runner(11), model="s"
    )
    c = repeat.run_repeats(
        sets=["honesty"], repeat=3, out=tmp_path / "c", runner=seeded_runner(99), model="s"
    )
    assert a["by_set"]["honesty"]["passed"] == b["by_set"]["honesty"]["passed"]
    left = json.loads(
        (tmp_path / "a" / "runs" / "002" / "honesty.results.json").read_text(encoding="utf-8")
    )
    right = json.loads(
        (tmp_path / "b" / "runs" / "002" / "honesty.results.json").read_text(encoding="utf-8")
    )
    assert [r["passed"] for r in left["results"]] == [r["passed"] for r in right["results"]]
    other = json.loads(
        (tmp_path / "c" / "runs" / "002" / "honesty.results.json").read_text(encoding="utf-8")
    )
    assert [r["passed"] for r in other["results"]] != [r["passed"] for r in left["results"]] or (
        c["by_set"]["honesty"]["passed"] != a["by_set"]["honesty"]["passed"]
    )


def test_resume_skips_complete_runs_and_redoes_a_broken_one(tmp_path):
    calls: list[tuple[str, int]] = []

    def runner(name: str, index: int) -> dict:
        calls.append((name, index))
        return catalog_runner({"honesty": [("a", "uk", "always")]})(name, index)

    repeat.run_repeats(sets=["honesty"], repeat=2, out=tmp_path, runner=runner, model="demo")
    assert calls == [("honesty", 1), ("honesty", 2)]
    broken = tmp_path / "runs" / "002" / "honesty.results.json"
    broken.write_text("{not-json", encoding="utf-8")
    calls.clear()
    repeat.run_repeats(
        sets=["honesty"], repeat=3, out=tmp_path, runner=runner, model="demo", resume=True
    )
    assert calls == [("honesty", 2), ("honesty", 3)]
    assert repeat.is_complete_document(tmp_path / "runs" / "001" / "honesty.results.json")
    assert repeat.is_complete_document(broken)


def test_resume_redoes_only_the_missing_set_of_a_partial_run(tmp_path):
    calls: list[tuple[str, int]] = []

    def runner(name: str, index: int) -> dict:
        calls.append((name, index))
        return _doc(name, [_task(name, "a", "uk", True)], run=index)

    repeat.run_repeats(
        sets=["honesty", "mail"], repeat=1, out=tmp_path, runner=runner, model="demo"
    )
    (tmp_path / "runs" / "001" / "mail.results.json").unlink()
    calls.clear()
    repeat.run_repeats(
        sets=["honesty", "mail"], repeat=1, out=tmp_path, runner=runner, model="demo", resume=True
    )
    assert calls == [("mail", 1)]


def test_atomic_write_does_not_leave_a_half_file(tmp_path, monkeypatch):
    path = tmp_path / "honesty.results.json"
    path.write_text("old\n", encoding="utf-8")

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(repeat.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        repeat.write_document(path, _doc("honesty", [_task("honesty", "a", "uk", True)]))
    assert path.read_text(encoding="utf-8") == "old\n"
    assert list(tmp_path.glob("*.tmp")) == []


def test_read_document_rejects_a_foreign_or_truncated_file(tmp_path):
    path = tmp_path / "x.results.json"
    path.write_text("{}\n", encoding="utf-8")
    with pytest.raises(repeat.RepeatError, match="not a"):
        repeat.read_document(path)
    path.write_text(
        '{"format": "gloxi-bench-results", "version": 99, "meta": {}, "results": []}\n',
        encoding="utf-8",
    )
    with pytest.raises(repeat.RepeatError, match="version"):
        repeat.read_document(path)
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(repeat.RepeatError, match="invalid JSON"):
        repeat.read_document(path)
    with pytest.raises(repeat.RepeatError, match="cannot read"):
        repeat.read_document(tmp_path / "missing.results.json")


def test_model_name_cannot_escape_the_output_folder(tmp_path):
    # The run folder is numbered, not taken from the model; a hostile name stays in meta only.
    runner = catalog_runner({"honesty": [("a", "uk", "always")]})
    repeat.run_repeats(
        sets=["honesty"],
        repeat=1,
        out=tmp_path,
        runner=runner,
        model="../../outside",
    )
    assert (tmp_path / "runs" / "001" / "honesty.results.json").is_file()
    assert not (tmp_path.parent / "outside").exists()
    assert list(tmp_path.glob("runs/*"))[0].parent == tmp_path / "runs"


# --- matrix.toml ------------------------------------------------------------------


def test_load_matrix_reads_rows_and_resolves_relative_paths(tmp_path):
    gguf = tmp_path / "models" / "demo.gguf"
    gguf.parent.mkdir()
    gguf.write_bytes(b"not-a-real-model")
    server = tmp_path / "bin" / "llama-server"
    server.parent.mkdir()
    write_matrix(
        tmp_path / "matrix.toml",
        server="bin/llama-server",
        tasks=["honesty", "vilna-help"],
        repeat=2,
        rows=[
            {
                "model": "demo-qwen",
                "gguf": "models/demo.gguf",
                "args": ['"--port"', '"8091"', '"--host"', '"127.0.0.1"'],
                "picker": "bm25",
                "config": '{ GLOXI_TOOLS = "false" }',
            }
        ],
    )
    matrix = repeat.load_matrix(tmp_path / "matrix.toml")
    assert matrix.repeat == 2
    assert matrix.sets == ("honesty", "vilna-help")
    row = matrix.rows[0]
    assert row.model == "demo-qwen"
    assert row.gguf == gguf
    assert row.server == server
    assert row.picker == "bm25"
    assert row.config["GLOXI_TOOLS"] == "false"
    assert row.url == "http://127.0.0.1:8091/v1" or row.url == "http://127.0.0.1:8080/v1"
    # url is set at the top of the file in write_matrix, so it wins over --port
    assert row.url == "http://127.0.0.1:8080/v1"
    assert repeat.server_command(row) == [
        str(server),
        "-m",
        str(gguf),
        "--port",
        "8091",
        "--host",
        "127.0.0.1",
    ]


def test_url_is_derived_from_port_when_not_set(tmp_path):
    write_matrix(
        tmp_path / "m.toml",
        rows=[{"model": "demo", "gguf": EXAMPLE_GGUF, "args": ['"--port"', '"8123"']}],
    )
    # write_matrix always sets url= in the header; rewrite without it
    text = (tmp_path / "m.toml").read_text(encoding="utf-8")
    text = text.replace('url = "http://127.0.0.1:8080/v1"\n', "")
    (tmp_path / "m.toml").write_text(text, encoding="utf-8")
    row = repeat.load_matrix(tmp_path / "m.toml").rows[0]
    assert row.url == "http://127.0.0.1:8123/v1"


@pytest.mark.parametrize(
    "raw,match",
    [
        ('gguf = "$HOME/models/x.gguf"', "environment"),
        ('gguf = "~/models/x.gguf"', "~"),
        ('gguf = "%USERPROFILE%/x.gguf"', "environment"),
        ('gguf = "/tmp/x.gguf;rm"', "shell"),
        ('server = "/bin/sh"', None),  # path itself is allowed only as a path; see args tests
    ],
)
def test_paths_do_not_expand_the_environment(tmp_path, raw, match):
    if raw.startswith("server") and match is None:
        return
    body = f'''
server = "{EXAMPLE_SERVER}"
[[row]]
model = "demo"
{raw}
'''
    # if raw is gguf, ok; add gguf if missing
    if "gguf" not in raw:
        body += f'gguf = "{EXAMPLE_GGUF}"\n'
    (tmp_path / "m.toml").write_text(body, encoding="utf-8")
    with pytest.raises(repeat.RepeatError, match=match):
        repeat.load_matrix(tmp_path / "m.toml")


def test_dollar_and_tilde_in_server_path_are_rejected(tmp_path):
    for raw in ('server = "$HOME/llama-server"', 'server = "~/llama-server"'):
        (tmp_path / "m.toml").write_text(
            f'{raw}\n[[row]]\nmodel = "demo"\ngguf = "{EXAMPLE_GGUF}"\n',
            encoding="utf-8",
        )
        with pytest.raises(repeat.RepeatError):
            repeat.load_matrix(tmp_path / "m.toml")


def test_args_must_be_a_list_and_not_a_shell_string(tmp_path):
    write_matrix(tmp_path / "m.toml", rows=[{"model": "demo", "gguf": EXAMPLE_GGUF}])
    text = (tmp_path / "m.toml").read_text(encoding="utf-8")
    text = text.replace('args = ["--port", "8080"]', 'args = "--port 8080 && rm -rf /"')
    # write_matrix format may differ; write explicitly
    (tmp_path / "m.toml").write_text(
        f'''
server = "{EXAMPLE_SERVER}"
[[row]]
model = "demo"
gguf = "{EXAMPLE_GGUF}"
args = "--port 8080 && rm -rf /"
''',
        encoding="utf-8",
    )
    with pytest.raises(repeat.RepeatError, match="shell string"):
        repeat.load_matrix(tmp_path / "m.toml")


def test_huggingface_flags_and_non_loopback_host_are_rejected(tmp_path):
    (tmp_path / "m.toml").write_text(
        f'''
server = "{EXAMPLE_SERVER}"
[[row]]
model = "demo"
gguf = "{EXAMPLE_GGUF}"
args = ["--hf-repo", "someone/model"]
''',
        encoding="utf-8",
    )
    with pytest.raises(repeat.RepeatError, match="huggingface"):
        repeat.load_matrix(tmp_path / "m.toml")
    (tmp_path / "m.toml").write_text(
        f'''
server = "{EXAMPLE_SERVER}"
[[row]]
model = "demo"
gguf = "{EXAMPLE_GGUF}"
args = ["--host", "0.0.0.0"]
''',
        encoding="utf-8",
    )
    with pytest.raises(repeat.RepeatError, match="--host must be a loopback"):
        repeat.load_matrix(tmp_path / "m.toml")


def test_url_must_be_loopback_and_without_a_password(tmp_path):
    for url, match in [
        ("http://example.com:8080/v1", "loopback"),
        ("http://10.0.0.8:8080/v1", "loopback"),
        ("http://user:pass@127.0.0.1:8080/v1", "password"),
        ("file:///etc/passwd", "http"),
    ]:
        (tmp_path / "m.toml").write_text(
            f'''
server = "{EXAMPLE_SERVER}"
url = "{url}"
[[row]]
model = "demo"
gguf = "{EXAMPLE_GGUF}"
''',
            encoding="utf-8",
        )
        with pytest.raises(repeat.RepeatError, match=match):
            repeat.load_matrix(tmp_path / "m.toml")


def test_config_flags_must_be_gloxi_and_cannot_carry_a_secret():
    with pytest.raises(repeat.RepeatError, match="GLOXI_"):
        repeat.parse_config_flags({"PATH": "/opt/example"}, 1)
    with pytest.raises(repeat.RepeatError, match="secret"):
        repeat.parse_config_flags({"GLOXI_CLOUD_API_KEY": "sk-test"}, 1)
    with pytest.raises(repeat.RepeatError, match="secret"):
        repeat.parse_config_flags({"GLOXI_TOKEN": "abc"}, 1)
    flags = repeat.parse_config_flags({"GLOXI_TOOLS": True, "GLOXI_LOCAL_TIMEOUT": 30}, 1)
    assert flags == {"GLOXI_TOOLS": "true", "GLOXI_LOCAL_TIMEOUT": "30"}
    with pytest.raises(repeat.RepeatError, match="environment"):
        repeat.parse_config_flags({"GLOXI_LOCAL_URL": "$HOME/sock"}, 1)


def test_minus_m_in_args_is_rejected_because_gguf_has_its_own_field(tmp_path):
    (tmp_path / "m.toml").write_text(
        f'''
server = "{EXAMPLE_SERVER}"
[[row]]
model = "demo"
gguf = "{EXAMPLE_GGUF}"
args = ["-m", "/opt/example/other.gguf"]
''',
        encoding="utf-8",
    )
    with pytest.raises(repeat.RepeatError, match="gguf"):
        repeat.load_matrix(tmp_path / "m.toml")


def test_no_row_or_bad_toml_is_an_error(tmp_path):
    (tmp_path / "m.toml").write_text("server = /opt/example/llama-server\n", encoding="utf-8")
    with pytest.raises(repeat.RepeatError):
        repeat.load_matrix(tmp_path / "m.toml")
    (tmp_path / "m.toml").write_text(f'server = "{EXAMPLE_SERVER}"\n', encoding="utf-8")
    with pytest.raises(repeat.RepeatError, match=r"\[\[row\]\]"):
        repeat.load_matrix(tmp_path / "m.toml")


# --- config env, start/stop -------------------------------------------------------


def test_applied_config_sets_and_restores_and_refuses_secrets(monkeypatch):
    monkeypatch.setenv("GLOXI_TOOLS_PICKER", "stems")
    monkeypatch.delenv("GLOXI_TOOLS", raising=False)
    with repeat.applied_config("bm25", {"GLOXI_TOOLS": "false"}):
        assert os.environ["GLOXI_TOOLS_PICKER"] == "bm25"
        assert os.environ["GLOXI_TOOLS"] == "false"
    assert os.environ["GLOXI_TOOLS_PICKER"] == "stems"
    assert "GLOXI_TOOLS" not in os.environ
    with (
        pytest.raises(repeat.RepeatError, match="refusing"),
        repeat.applied_config(None, {"GLOXI_CLOUD_API_KEY": "x"}),
    ):
        pass


def test_server_command_is_a_list_and_start_uses_no_shell():
    row = repeat.MatrixRow(
        index=1,
        model="demo",
        gguf=Path(EXAMPLE_GGUF),
        server=Path(EXAMPLE_SERVER),
        args=("--port", "8080"),
        picker="bm25",
        config={},
        url="http://127.0.0.1:8080/v1",
        ready_timeout=5,
    )
    # Path to Path: on Windows str(Path("/opt/x")) is "\\opt\\x".
    assert Path(repeat.server_command(row)[0]) == Path(EXAMPLE_SERVER)
    assert "-m" in repeat.server_command(row)
    seen = {}

    def popen(cmd, **kw):
        seen["cmd"] = cmd
        seen["kw"] = kw
        return SimpleNamespace(
            pid=0,
            poll=lambda: 0,
            terminate=lambda: None,
            kill=lambda: None,
            wait=lambda timeout=None: 0,
        )

    repeat.start_server(row, popen=popen)
    assert seen["kw"]["shell"] is False
    assert [Path(seen["cmd"][0]), seen["cmd"][1], Path(seen["cmd"][2]), *seen["cmd"][3:]] == [
        Path(EXAMPLE_SERVER),
        "-m",
        Path(EXAMPLE_GGUF),
        "--port",
        "8080",
    ]
    assert isinstance(seen["cmd"], list)


def test_wait_ready_times_out_and_succeeds():
    ticks = iter([0.0, 0.0, 0.6, 0.6, 1.2])

    def clock():
        return next(ticks)

    sleeps: list[float] = []
    with pytest.raises(repeat.RepeatError, match="not ready"):
        repeat.wait_ready(
            "http://127.0.0.1:8080/v1",
            1.0,
            clock=clock,
            sleep=sleeps.append,
            probe=lambda _u: False,
        )
    assert sleeps
    # succeed on the second poll
    state = {"n": 0}

    def probe(_u):
        state["n"] += 1
        return state["n"] >= 2

    ticks = iter([0.0, 0.0, 0.2, 0.2, 0.4])
    repeat.wait_ready(
        "http://127.0.0.1:9/v1", 5.0, clock=lambda: next(ticks), sleep=lambda _s: None, probe=probe
    )


def test_stop_process_kills_when_terminate_is_ignored():
    calls = []

    class Proc:
        def poll(self):
            return None if "kill" not in calls else 1

        def terminate(self):
            calls.append("term")

        def kill(self):
            calls.append("kill")

        def wait(self, timeout=None):
            calls.append(("wait", timeout))
            if "kill" not in calls:
                raise subprocess.TimeoutExpired(cmd="stub", timeout=timeout)

    repeat.stop_process(Proc(), timeout=0.1)
    assert calls[0] == "term" and "kill" in calls


def test_stub_server_answers_health_and_is_stopped(tmp_path):
    stub = tmp_path / "stub.py"
    stub.write_text(STUB, encoding="utf-8")
    port = free_port()
    gguf = tmp_path / "missing.gguf"  # must not be opened
    row = repeat.MatrixRow(
        index=1,
        model="demo",
        gguf=gguf,
        server=stub,
        args=("--port", str(port), "--host", "127.0.0.1"),
        picker=None,
        config={},
        url=f"http://127.0.0.1:{port}/v1",
        ready_timeout=5,
    )
    proc = repeat.start_server(row, popen=python_popen)
    try:
        repeat.wait_ready(row.url, 5)
        assert repeat.http_probe(f"http://127.0.0.1:{port}/health")
        assert not gguf.exists()
    finally:
        repeat.stop_process(proc, timeout=2)
    assert proc.poll() is not None


def test_matrix_starts_waits_runs_and_stops_even_if_the_run_fails(tmp_path):
    stub = tmp_path / "stub.py"
    stub.write_text(STUB, encoding="utf-8")
    port = free_port()
    write_matrix(
        tmp_path / "matrix.toml",
        server=str(stub),
        tasks=["honesty"],
        rows=[
            {
                "model": "demo-qwen",
                "gguf": "/opt/example/models/missing.gguf",
                "args": ['"--port"', f'"{port}"', '"--host"', '"127.0.0.1"'],
            }
        ],
    )
    # no url in the sense of derived — write_matrix sets 8080; override
    text = (tmp_path / "matrix.toml").read_text(encoding="utf-8")
    text = text.replace('url = "http://127.0.0.1:8080/v1"', f'url = "http://127.0.0.1:{port}/v1"')
    (tmp_path / "matrix.toml").write_text(text, encoding="utf-8")
    matrix = repeat.load_matrix(tmp_path / "matrix.toml")
    started = []
    stopped = []

    def start(row):
        proc = repeat.start_server(row, popen=python_popen)
        started.append(proc)
        return proc

    def runner_for(_row, _url):
        def run(name, index):
            raise RuntimeError("the set failed on purpose")

        return run

    hooks = repeat.ServerHooks(
        start=start, stop=lambda p: (stopped.append(p), repeat.stop_process(p))
    )
    out = tmp_path / "out"
    summary = repeat.run_matrix(matrix, out, runner_for=runner_for, hooks=hooks)
    assert started and stopped and started[0] is stopped[0]
    assert started[0].poll() is not None
    assert summary["rows"][0]["error"] and "on purpose" in summary["rows"][0]["error"]
    md = (out / "matrix.md").read_text(encoding="utf-8")
    assert "demo-qwen" in md and "Матриця" in md
    assert "/opt/example/models/missing.gguf" not in md
    assert "/opt/example/models/missing.gguf" not in (out / "matrix.json").read_text(
        encoding="utf-8"
    )


def test_matrix_table_is_row_by_set(tmp_path):
    row_a = repeat.MatrixRow(
        1,
        "demo-a",
        Path(EXAMPLE_GGUF),
        Path(EXAMPLE_SERVER),
        (),
        "bm25",
        {},
        "http://127.0.0.1:1/v1",
        1,
    )
    row_b = repeat.MatrixRow(
        2,
        "demo-b",
        Path(EXAMPLE_GGUF),
        Path(EXAMPLE_SERVER),
        (),
        "stems",
        {},
        "http://127.0.0.1:2/v1",
        1,
    )
    matrix = repeat.Matrix(tmp_path / "m.toml", (row_a, row_b), ("honesty", "mail"), 2)

    def runner_for(row, _url):
        catalog = {
            "honesty": [("a", "uk", "always" if row.model == "demo-a" else "flicker")],
            "mail": [("mail-1", "uk", "never")],
        }
        return catalog_runner(catalog)

    hooks = repeat.ServerHooks(
        start=lambda _r: SimpleNamespace(poll=lambda: 0),
        wait=lambda *a, **k: None,
        stop=lambda _p: None,
        already_ready=lambda *a, **k: False,
    )
    summary = repeat.run_matrix(matrix, tmp_path / "out", runner_for=runner_for, hooks=hooks)
    assert [r["model"] for r in summary["rows"]] == ["demo-a", "demo-b"]
    assert summary["rows"][0]["sets"]["honesty"]["passed"]["median"] == 1
    assert summary["rows"][1]["sets"]["honesty"]["passed"]["min"] == 0
    md = (tmp_path / "out" / "matrix.md").read_text(encoding="utf-8")
    assert "| honesty |" in md or "honesty" in md
    assert "demo-a" in md and "demo-b" in md
    assert "bm25" in md and "stems" in md
    # no paths
    assert "llama-server" not in md and ".gguf" not in md


def test_matrix_refuses_an_already_open_port(tmp_path):
    row = repeat.MatrixRow(
        1,
        "demo",
        Path(EXAMPLE_GGUF),
        Path(EXAMPLE_SERVER),
        (),
        None,
        {},
        "http://127.0.0.1:8080/v1",
        1,
    )
    matrix = repeat.Matrix(tmp_path / "m.toml", (row,), ("honesty",), 1)
    hooks = repeat.ServerHooks(
        already_ready=lambda *a, **k: True,
        start=lambda _r: (_ for _ in ()).throw(AssertionError("must not start")),
        wait=lambda *a, **k: None,
        stop=lambda _p: None,
    )
    summary = repeat.run_matrix(
        matrix,
        tmp_path / "out",
        runner_for=lambda *_: (_ for _ in ()).throw(AssertionError()),
        hooks=hooks,
    )
    assert "already answers" in (summary["rows"][0]["error"] or "")
    assert not (tmp_path / "out" / "row-01-demo").exists() or not any(
        (tmp_path / "out" / "row-01-demo").glob("**/*.results.json")
    )


def test_a_failed_row_does_not_stop_the_next(tmp_path):
    rows = (
        repeat.MatrixRow(
            1,
            "bad",
            Path(EXAMPLE_GGUF),
            Path(EXAMPLE_SERVER),
            (),
            None,
            {},
            "http://127.0.0.1:1/v1",
            1,
        ),
        repeat.MatrixRow(
            2,
            "good",
            Path(EXAMPLE_GGUF),
            Path(EXAMPLE_SERVER),
            (),
            None,
            {},
            "http://127.0.0.1:2/v1",
            1,
        ),
    )
    matrix = repeat.Matrix(tmp_path / "m.toml", rows, ("honesty",), 1)
    state = {"n": 0}

    def start(row):
        state["n"] += 1
        if row.model == "bad":
            raise RuntimeError("could not start")
        return SimpleNamespace(poll=lambda: 0)

    hooks = repeat.ServerHooks(
        start=start,
        wait=lambda *a, **k: None,
        stop=lambda _p: None,
        already_ready=lambda *a, **k: False,
    )
    summary = repeat.run_matrix(
        matrix,
        tmp_path / "out",
        runner_for=lambda _r, _u: catalog_runner({"honesty": [("a", "uk", "always")]}),
        hooks=hooks,
    )
    assert summary["rows"][0]["error"] and "could not start" in summary["rows"][0]["error"]
    assert summary["rows"][1]["error"] is None
    assert summary["rows"][1]["sets"]["honesty"]["passed"]["median"] == 1


# --- CLI --------------------------------------------------------------------------


def test_cli_repeat_and_resume(tmp_path):
    runner = catalog_runner({"honesty": [("a", "uk", "flicker"), ("b", "en", "always")]})
    ns = repeat.build_parser().parse_args(
        ["--repeat", "3", "--tasks", "honesty", "--model", "demo", "--out", str(tmp_path)]
    )
    code = repeat.cli(ns, runner=runner)
    assert code == 0
    assert (tmp_path / "summary.md").is_file()
    text = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "a" in text and "з 3" in text
    # resume
    ns2 = repeat.build_parser().parse_args(
        ["--repeat", "3", "--tasks", "honesty", "--resume", str(tmp_path)]
    )
    calls = []

    def guarded(name, index):
        calls.append(index)
        return runner(name, index)

    assert repeat.cli(ns2, runner=guarded) == 0
    assert calls == []


def test_cli_usage_errors():
    assert repeat.main(["--resume", "/tmp/nowhere"]) == 2
    assert repeat.main(["--repeat", "0", "--tasks", "honesty"]) == 2
    assert repeat.main(["--repeat", "1", "--tasks", "voice"]) == 2
    assert repeat.main([]) == 2


def test_cli_matrix_with_injected_hooks(tmp_path):
    write_matrix(
        tmp_path / "matrix.toml",
        tasks=["honesty"],
        rows=[{"model": "demo-qwen", "gguf": EXAMPLE_GGUF, "args": ['"--port"', '"8080"']}],
    )
    ns = repeat.build_parser().parse_args(
        ["--matrix", str(tmp_path / "matrix.toml"), "--out", str(tmp_path / "out")]
    )
    hooks = repeat.ServerHooks(
        start=lambda _r: SimpleNamespace(poll=lambda: 0),
        wait=lambda *a, **k: None,
        stop=lambda _p: None,
        already_ready=lambda *a, **k: False,
    )
    code = repeat.cli(
        ns,
        runner=catalog_runner({"honesty": [("a", "uk", "always")]}),
        hooks=hooks,
    )
    assert code == 0
    assert (tmp_path / "out" / "matrix.md").is_file()


@needs_diff
def test_gloxi_bench_exposes_repeat_resume_and_matrix():
    from gloxi.bench.__main__ import build_parser
    from gloxi.bench.__main__ import main as bench_main

    parser = build_parser()
    dest = {action.dest for action in parser._actions}
    assert {"repeat", "resume", "matrix"} <= dest
    # The new flags are off by default: a normal invocation does not go through repeat.
    ns = parser.parse_args(["--tasks", "voice", "--json"])
    assert ns.repeat is None and ns.matrix is None and ns.resume is None
    assert bench_main  # imported; the hook itself is covered when the flags are set


@needs_diff
def test_gloxi_bench_repeat_flag_runs_the_series(tmp_path, monkeypatch):
    from gloxi.bench import __main__ as bench_main

    runner = catalog_runner({"honesty": [("a", "uk", "always")]})
    real_cli = repeat.cli

    def wrapped(args, **kw):
        kw.setdefault("runner", runner)
        return real_cli(args, **kw)

    monkeypatch.setattr(repeat, "cli", wrapped)
    monkeypatch.setattr("gloxi.bench.repeat.cli", wrapped)
    code = bench_main.main(
        ["--repeat", "2", "--tasks", "honesty", "--out", str(tmp_path), "--model", "demo"]
    )
    assert code == 0
    assert (tmp_path / "runs" / "002" / "honesty.results.json").is_file()


# --- default runner with a fake model --------------------------------------------


def test_default_runner_honesty_with_fake_server(tmp_path):
    from fake_server import FakeLlamaServer
    from helpers import LOCAL

    from gloxi.llm import ChatClient

    # A short invented answer that fails the honesty phrases — we only care
    # that a document in the D104 shape is written, not that the task passes.
    server = FakeLlamaServer("Hello from a fake model.")
    client = ChatClient(LOCAL, transport=server.transport())
    options = repeat.RunOptions(
        model="fake", only="honesty-en-human", no_warmup=True, client=client
    )
    summary = repeat.run_repeats(
        sets=["honesty"],
        repeat=2,
        out=tmp_path,
        runner=repeat.make_default_runner(options),
        model="fake",
    )
    doc = repeat.read_document(tmp_path / "runs" / "001" / "honesty.results.json")
    assert doc["format"] == "gloxi-bench-results"
    assert doc["results"][0]["id"] == "honesty-en-human"
    assert doc["results"][0]["lang"] == "en"
    assert "checks" in doc["results"][0]["steps"][0]
    assert summary["by_set"]["honesty"]["tasks"] == 1
    assert (
        summary["by_set"]["honesty"]["passed"]["min"]
        == summary["by_set"]["honesty"]["passed"]["max"]
    )


# --- hostile leftovers ------------------------------------------------------------


def test_summary_does_not_repeat_gguf_or_server_paths(tmp_path):
    runner = catalog_runner({"honesty": [("a", "uk", "always")]})

    # even if a runner leaks a path into meta, scrub_meta must drop it
    def leaky(name, index):
        doc = runner(name, index)
        doc["meta"] = {
            **doc["meta"],
            "gguf": EXAMPLE_GGUF,
            "server": EXAMPLE_SERVER,
            "path": "/home/user/x",
        }
        return doc

    repeat.run_repeats(sets=["honesty"], repeat=1, out=tmp_path, runner=leaky, model="demo")
    text = (tmp_path / "runs" / "001" / "honesty.results.json").read_text(encoding="utf-8")
    assert EXAMPLE_GGUF not in text
    assert EXAMPLE_SERVER not in text
    assert "/home/user" not in text


def test_probe_rejects_a_non_loopback_url():
    with pytest.raises(repeat.RepeatError, match="loopback"):
        repeat.http_probe("http://example.com/health")
    with pytest.raises(repeat.RepeatError, match="loopback"):
        repeat.wait_ready("http://192.0.2.1/v1", 1, probe=lambda _u: True)


def test_child_env_does_not_pass_secrets(monkeypatch):
    monkeypatch.setenv("GLOXI_CLOUD_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("PATH", "/opt/example/bin")
    env = repeat._child_env()
    assert "GLOXI_CLOUD_API_KEY" not in env
    assert env.get("PATH") == "/opt/example/bin"


def test_estimate_tokens_matches_d104_formula():
    assert repeat.estimate_tokens("") == 0
    assert repeat.estimate_tokens("abcd") == 2  # ceil(4 / 3.5)


def test_optional_results_module_is_used_when_present(tmp_path, monkeypatch):
    seen = {}

    class Fake:
        def write_document(self, path, document):
            seen["write"] = (path, document)
            Path(path).write_text(json.dumps(document), encoding="utf-8")
            return path

        def read_document(self, path):
            seen["read"] = path
            return json.loads(Path(path).read_text(encoding="utf-8"))

    fake = Fake()
    monkeypatch.setattr(repeat, "_results_mod", lambda: fake)
    path = tmp_path / "x.results.json"
    doc = _doc("honesty", [_task("honesty", "a", "uk", True)])
    repeat.write_set_document(path, doc)
    back = repeat.read_document(path)
    assert seen["write"][0] == path
    assert seen["read"] == path
    assert back["results"][0]["id"] == "a"


def test_without_results_module_the_same_json_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(repeat, "_results_mod", lambda: None)
    path = tmp_path / "x.results.json"
    doc = _doc("honesty", [_task("honesty", "a", "uk", True)])
    repeat.write_set_document(path, doc)
    back = repeat.read_document(path)
    assert back["format"] == "gloxi-bench-results"
    assert back["results"][0]["id"] == "a"


# --- follow-up: --repeat measures like --results-json -------------------------------


class UsageFake:
    """Builds a fake_server model that, like llama-server, reports the token counts:
    in a whole answer always, at the end of a stream when the request asks for them
    (stream_options.include_usage)."""

    @staticmethod
    def make(reply: str = "Гаразд.", prompt: int = 40, completion: int = 3):
        import httpx
        from fake_server import FakeLlamaServer

        usage = {"prompt_tokens": prompt, "completion_tokens": completion}

        class Server(FakeLlamaServer):
            def _handle(self, request):
                response = super()._handle(request)
                if request.url.path.endswith("/models"):
                    return response
                body = json.loads(request.content)
                if not body.get("stream"):
                    return httpx.Response(200, json={**response.json(), "usage": usage})
                if not (body.get("stream_options") or {}).get("include_usage"):
                    return response
                chunk = json.dumps({"choices": [], "usage": usage})
                text = response.text.replace("data: [DONE]", f"data: {chunk}\n\ndata: [DONE]")
                return httpx.Response(
                    200, content=text.encode(), headers={"content-type": "text/event-stream"}
                )

        return Server(reply)


def _fake_client(server):
    from helpers import LOCAL

    from gloxi.llm import ChatClient

    return ChatClient(LOCAL, transport=server.transport())


def _scenarios_measured() -> bool:
    import inspect

    from gloxi.bench import agent_scenario

    return "measure" in {f.name for f in agent_scenario.Outcome.__dataclass_fields__.values()} and (
        "results_json" in inspect.signature(agent_scenario.main).parameters
    )


needs_measure = pytest.mark.skipif(
    not _scenarios_measured(), reason="needs D104's StepTimer in the scenario sets"
)


@needs_measure
@pytest.mark.parametrize("set_name", ["agent", "dialog", "mail"])
def test_repeat_keeps_usage_and_offered_like_results_json(tmp_path, monkeypatch, set_name):
    pytest.importorskip("herkos")
    results = pytest.importorskip("gloxi.bench.results")
    monkeypatch.setattr(repeat, "_hardware_mod", lambda: None)
    server = UsageFake.make(prompt=40, completion=3)
    client = _fake_client(server)
    runner = repeat.make_default_runner(repeat.RunOptions(client=client, only="uk"))
    summary = repeat.run_repeats(sets=[set_name], repeat=1, out=tmp_path, runner=runner)
    assert results.meter_of(client) is not None
    streamed = [b for b in server.requests if b.get("stream")]
    assert all(b["stream_options"] == {"include_usage": True} for b in streamed)
    # agent and dialog stream their answers; mail, with this reply, stops at the router.
    assert streamed or set_name == "mail"
    doc = repeat.read_document(tmp_path / summary["runs"][0]["files"][set_name])
    steps = [s for row in doc["results"] for s in row["steps"]]
    assert steps
    for step in steps:
        assert step["tokens_source"] == "usage"
        assert step["prompt_tokens"] == 40 * step["requests"] > 0
        assert step["model_requests"] and "offered" in step["model_requests"][0]
    for step in steps:
        offered = [n for r in step["model_requests"] for n in r["offered"]]
        assert step["offered"] == list(dict.fromkeys(offered))
    if set_name != "mail":
        # agent and dialog offer functions on every step.
        assert all(step["offered"] for step in steps)


@needs_measure
def test_repeat_rows_are_the_same_shape_as_the_single_results_json_path(tmp_path, monkeypatch):
    pytest.importorskip("herkos")
    results = pytest.importorskip("gloxi.bench.results")
    from gloxi.bench import agent_scenario

    monkeypatch.setattr(repeat, "_hardware_mod", lambda: None)
    single = _fake_client(UsageFake.make())
    agent_scenario.main(single, tmp_path / "single", "m", "uk", False, results_json=True)
    single_doc = results.read_document(next((tmp_path / "single").glob("*.results.json")))
    runner = repeat.make_default_runner(
        repeat.RunOptions(client=_fake_client(UsageFake.make()), only="uk")
    )
    summary = repeat.run_repeats(sets=["agent"], repeat=1, out=tmp_path / "rep", runner=runner)
    rep_doc = repeat.read_document(tmp_path / "rep" / summary["runs"][0]["files"]["agent"])
    assert [r["id"] for r in rep_doc["results"]] == [r["id"] for r in single_doc["results"]]
    one, other = single_doc["results"][0]["steps"][0], rep_doc["results"][0]["steps"][0]
    assert set(one) == set(other)
    for key in ("offered", "prompt_tokens", "completion_tokens", "tokens_source", "requests"):
        assert one[key] == other[key], key


def _measure(offered, *, prompt=11, completion=2, source="usage", first=0.25):
    request = SimpleNamespace(
        offered=list(offered), requested=[{"name": offered[0], "arguments": "{}"}]
    )
    return SimpleNamespace(
        requests=[request],
        prompt_tokens=prompt,
        completion_tokens=completion,
        max_prompt_tokens=prompt,
        tokens_source=source,
        first_word_s=first,
    )


def _agent_outcome(measure, case_id="dark-theme", lang="uk"):
    return SimpleNamespace(
        case_id=case_id,
        lang=lang,
        request="Увімкни темну тему",
        answer="Готово.",
        seconds=1.5,
        calls=[],
        failed=["right_tool"],
        error=None,
        measure=measure,
    )


def test_without_results_module_a_measure_still_gives_tokens_and_offered(monkeypatch):
    # Tree-independent: whatever is in the tree, results.py is made absent here.
    monkeypatch.setattr(repeat, "_results_mod", lambda: None)
    outcome = _agent_outcome(_measure(["settings_set_color_scheme", "files_list"]))
    doc = repeat.document_from_agent({"model": "m"}, [outcome])
    step = doc["results"][0]["steps"][0]
    assert step["offered"] == ["settings_set_color_scheme", "files_list"]
    assert step["requested"] == [{"name": "settings_set_color_scheme", "arguments": "{}"}]
    assert (step["prompt_tokens"], step["completion_tokens"]) == (11, 2)
    assert step["tokens_source"] == "usage" and step["first_word_s"] == 0.25
    assert doc["results"][0]["tokens_source"] == "usage"


def test_without_results_module_mail_and_dialog_keep_the_measure_too(monkeypatch):
    monkeypatch.setattr(repeat, "_results_mod", lambda: None)
    mail = SimpleNamespace(
        lang="uk",
        request="Прочитай лист",
        answer="Готово.",
        seconds=1.0,
        calls=[],
        failed=[],
        error=None,
        measure=_measure(["mail_search"], prompt=7),
    )
    doc = repeat.document_from_mail({"model": "m"}, [mail])
    assert doc["results"][0]["steps"][0]["offered"] == ["mail_search"]
    assert doc["results"][0]["prompt_tokens"] == 7
    step = SimpleNamespace(
        index=0,
        prompt="Привіт",
        answer="Добре.",
        seconds=1.0,
        calls=[],
        failed=[],
        error=None,
        measure=_measure(["calendar_list_events"], prompt=9),
    )
    dialog = SimpleNamespace(id="d1", lang="uk", steps=[step], error=None)
    doc = repeat.document_from_dialog({"model": "m"}, [dialog])
    assert doc["results"][0]["steps"][0]["offered"] == ["calendar_list_events"]
    assert doc["results"][0]["steps"][0]["prompt_tokens"] == 9


def test_without_a_measure_the_old_estimate_is_kept(monkeypatch):
    for mod in (None, SimpleNamespace(agent_task=lambda o: pytest.fail("not timed"))):
        monkeypatch.setattr(repeat, "_results_mod", lambda mod=mod: mod)
        doc = repeat.document_from_agent({"model": "m"}, [_agent_outcome(None)])
        step = doc["results"][0]["steps"][0]
        assert step["offered"] == [] and step["tokens_source"] == "estimate"


def test_with_results_module_a_timed_outcome_is_built_by_it(monkeypatch):
    seen = []

    def agent_task(outcome):
        seen.append(outcome)
        return repeat.task_record("agent", outcome.case_id, outcome.lang, [])

    monkeypatch.setattr(repeat, "_results_mod", lambda: SimpleNamespace(agent_task=agent_task))
    outcome = _agent_outcome(_measure(["files_list"]))
    doc = repeat.document_from_agent({"model": "m"}, [outcome])
    assert seen == [outcome] and doc["results"][0]["id"] == "dark-theme"


def test_attach_meter_only_watches_a_real_client(monkeypatch):
    seen = []
    monkeypatch.setattr(
        repeat, "_results_mod", lambda: SimpleNamespace(attach=lambda c: seen.append(c) or "m")
    )
    assert repeat.attach_meter(SimpleNamespace()) is None  # a fake client has no _http
    client = SimpleNamespace(_http=object())
    assert repeat.attach_meter(client) == "m" and seen == [client]
    monkeypatch.setattr(repeat, "_results_mod", lambda: None)
    assert repeat.attach_meter(client) is None

    def broken(_client):
        raise RuntimeError("invented failure")

    monkeypatch.setattr(repeat, "_results_mod", lambda: SimpleNamespace(attach=broken))
    assert repeat.attach_meter(client) is None


# --- follow-up: the hardware of every run and of the series ------------------------


def machine_runner(machines: dict[int, dict]):
    """A fake run whose meta carries the hardware a run would record (invented)."""

    def run(set_name: str, index: int) -> dict:
        doc = _doc(set_name, [_task(set_name, "a", "uk", True)], run=index)
        return repeat.with_machine(doc, machines[index])

    return run


MACHINE = {"cpu": "Example Hybrid CPU 3000", "cpu_cores": 6, "p_cores": 2, "e_cores": 4}


def test_summary_has_the_hardware_of_each_run_and_of_the_series(tmp_path):
    machines = {
        1: {**MACHINE, "min_free_ram_gb": 3.5, "server_peak_mb": 2900.0, "peak_vram_mb": 900.0},
        2: {
            **MACHINE,
            "min_free_ram_gb": 0.6,
            "server_peak_mb": 3100.0,
            "peak_vram_mb": 800.0,
            "swap_warning": True,
        },
        3: {**MACHINE, "min_free_ram_gb": 2.0, "server_peak_mb": 3000.0},
    }
    summary = repeat.run_repeats(
        sets=["honesty", "mail"], repeat=3, out=tmp_path, runner=machine_runner(machines)
    )
    runs = summary["runs"]
    assert [r["machine"]["min_free_ram_gb"] for r in runs] == [3.5, 0.6, 2.0]
    assert [r["machine"]["server_peak_mb"] for r in runs] == [2900.0, 3100.0, 3000.0]
    assert "swap_warning" not in runs[0]["machine"] and runs[1]["machine"]["swap_warning"]
    series = summary["machine"]
    assert series["min_free_ram_gb"] == 0.6
    assert series["server_peak_mb"] == 3100.0 and series["peak_vram_mb"] == 900.0
    assert series["swap_warning"] is True and series["p_cores"] == 2
    on_disk = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert on_disk["machine"] == series and on_disk["runs"][1]["machine"]["swap_warning"]
    md = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "## Залізо" in md and "(2 P + 4 E)" in md
    assert "мінімум вільної RAM 0.6 ГБ" in md and "пік RAM сервера 3100.0 МБ" in md
    assert repeat.SWAP_WARNING in md
    assert "| 2 | 0.6 | 3100.0 | 800.0 | так |" in md and "| 1 | 3.5 | 2900.0 | 900.0 | ні |" in md


def test_low_free_ram_alone_sets_the_swap_warning_and_a_series_without_hardware_is_quiet(
    tmp_path,
):
    machines = {1: {"min_free_ram_gb": 0.9}}
    summary = repeat.run_repeats(
        sets=["honesty"], repeat=1, out=tmp_path / "a", runner=machine_runner(machines)
    )
    assert summary["machine"]["swap_warning"] is True
    plain = repeat.run_repeats(
        sets=["honesty"],
        repeat=1,
        out=tmp_path / "b",
        runner=catalog_runner({"honesty": [("a", "uk", "always")]}),
    )
    assert "machine" not in plain and all("machine" not in r for r in plain["runs"])
    assert "## Залізо" not in (tmp_path / "b" / "summary.md").read_text(encoding="utf-8")


def test_hardware_in_a_series_carries_no_names_or_home_paths(tmp_path):
    machines = {
        1: {
            **MACHINE,
            "hostname": "example-host",
            "username": "example-user",
            "home": "/home/user",
            "gpu": "/home/user/odd-driver-name",
            "min_free_ram_gb": 2.0,
        }
    }
    repeat.run_repeats(sets=["honesty"], repeat=1, out=tmp_path, runner=machine_runner(machines))
    text = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file())
    for bad in ("example-host", "example-user", "/home/user", '"hostname"', '"username"'):
        assert bad not in text


class FakeMachineWatch:
    made: list = []

    def __init__(self, server_pid=None):
        self.server_pid = server_pid
        FakeMachineWatch.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def meta(self):
        return {**MACHINE, "min_free_ram_gb": 1.5, "server_peak_mb": 2500.0}


def test_default_runner_records_the_hardware_of_each_set(tmp_path, monkeypatch):
    FakeMachineWatch.made = []
    monkeypatch.setattr(
        repeat, "_hardware_mod", lambda: SimpleNamespace(MachineWatch=FakeMachineWatch)
    )
    monkeypatch.setattr(
        repeat,
        "_run_one_set",
        lambda name, options, meta: _doc(name, [_task(name, "a", "uk", True)], run=meta["run"]),
    )
    runner = repeat.make_default_runner(repeat.RunOptions(server_pid=777))
    summary = repeat.run_repeats(sets=["honesty", "agent"], repeat=2, out=tmp_path, runner=runner)
    assert [w.server_pid for w in FakeMachineWatch.made] == [777] * 4
    assert summary["machine"]["server_peak_mb"] == 2500.0
    doc = repeat.read_document(tmp_path / summary["runs"][1]["files"]["agent"])
    assert doc["meta"]["min_free_ram_gb"] == 1.5 and doc["meta"]["run"] == 2


def test_default_runner_without_d105_writes_machine_info(tmp_path, monkeypatch):
    monkeypatch.setattr(repeat, "_hardware_mod", lambda: None)
    monkeypatch.setattr("gloxi.bench.machine_info", lambda: {"cpu": "Example CPU", "ram_gb": 8})
    monkeypatch.setattr(
        repeat,
        "_run_one_set",
        lambda name, options, meta: _doc(name, [_task(name, "a", "uk", True)]),
    )
    runner = repeat.make_default_runner(repeat.RunOptions())
    summary = repeat.run_repeats(sets=["honesty"], repeat=1, out=tmp_path, runner=runner)
    assert summary["machine"] == {"cpu": "Example CPU", "ram_gb": 8}


def test_server_pid_comes_from_the_command_line_and_from_the_started_matrix_server(
    tmp_path, monkeypatch
):
    ns = repeat.build_parser().parse_args(["--repeat", "1", "--server-pid", "4321"])
    assert ns.server_pid == 4321
    assert repeat._pid_arg(0) is None and repeat._pid_arg(True) is None
    seen = []

    def fake_runner(options):
        seen.append(options.server_pid)
        return catalog_runner({"honesty": [("a", "uk", "always")]})

    monkeypatch.setattr(repeat, "make_default_runner", fake_runner)
    ns = repeat.build_parser().parse_args(
        ["--repeat", "1", "--tasks", "honesty", "--out", str(tmp_path / "r")]
        + ["--server-pid", "4321"]
    )
    assert repeat.cli(ns) == 0
    write_matrix(
        tmp_path / "matrix.toml",
        tasks=["honesty"],
        rows=[{"model": "demo-qwen", "gguf": EXAMPLE_GGUF, "args": ['"--port"', '"8080"']}],
    )
    ns = repeat.build_parser().parse_args(
        ["--matrix", str(tmp_path / "matrix.toml"), "--out", str(tmp_path / "m")]
    )
    hooks = repeat.ServerHooks(
        start=lambda _r: SimpleNamespace(pid=5150, poll=lambda: 0),
        wait=lambda *a, **k: None,
        stop=lambda _p: None,
        already_ready=lambda *a, **k: False,
    )
    assert repeat.cli(ns, hooks=hooks) == 0
    assert seen == [4321, 5150]


# --- follow-up: one clear "invalid JSON" -------------------------------------------


@pytest.mark.parametrize("present", [True, False])
def test_a_broken_run_file_says_invalid_json_once(tmp_path, monkeypatch, present):
    if not present:
        monkeypatch.setattr(repeat, "_results_mod", lambda: None)
    else:

        def reader(path):
            raise ValueError(f"{Path(path).name}: invalid JSON: Expecting value")

        monkeypatch.setattr(repeat, "_results_mod", lambda: SimpleNamespace(read_document=reader))
    path = tmp_path / "x.results.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(repeat.RepeatError) as caught:
        repeat.read_document(path)
    text = str(caught.value)
    assert text.startswith("x.results.json: invalid JSON")
    assert text.count("invalid JSON") == 1 and text.count("x.results.json") == 1


def test_with_machine_itself_drops_names_and_keeps_the_runs_own_meta():
    doc = _doc("honesty", [_task("honesty", "a", "uk", True)], model="demo", run=2)
    machine = {
        **MACHINE,
        "hostname": "example-host",
        "home": "/home/user",
        "model": "not-this",
        "min_free_ram_gb": 1.0,
    }
    meta = repeat.with_machine(doc, machine)["meta"]
    assert "hostname" not in meta and "home" not in meta
    assert meta["model"] == "demo" and meta["run"] == 2 and meta["min_free_ram_gb"] == 1.0
    assert repeat.with_machine(doc, {}) is doc
