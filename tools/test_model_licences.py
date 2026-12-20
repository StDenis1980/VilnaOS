#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/model_licences.py (D189). All test registers are invented."""

from __future__ import annotations

import ast
import datetime as dt
import json
import os
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import model_licences as ml  # noqa: E402

TOOL = HERE / "model_licences.py"
REGISTER = HERE / "model_licences.toml"
TODAY = dt.date(2026, 12, 20)

BASE = {
    "id": "made-up-1b",
    "family": "Madeup",
    "params_b": 1.0,
    "licence_spdx_or_name": "Apache-2.0",
    "licence_url": "unknown",
    "redistribution": "yes",
    "commercial_use": "yes",
    "attribution_text": "Made-up Authors",
    "languages": ["uk", "en"],
    "sha256_of_gguf": "a" * 64,
    "source_url": "https://example.invalid/made-up.gguf",
    "checked_on": dt.date(2026, 12, 1),
}


def toml_value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    return json.dumps(v, ensure_ascii=False)


def register(*models: dict, top: str = "") -> str:
    out = ["schema = 1", top]
    for m in models:
        out.append("[[model]]")
        for k, v in m.items():
            out.append(f"{json.dumps(k)} = {toml_value(v)}")
    return "\n".join(out) + "\n"


def model(**changes: object) -> dict:
    m = dict(BASE)
    for k, v in changes.items():
        if v is None:
            m.pop(k, None)
        else:
            m[k] = v
    return m


class TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, text: str | bytes, name: str = "reg.toml") -> Path:
        p = self.tmp / name
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
        return p

    def run_tool(self, *args: str, flag: str | None = "1") -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("VILNA_MODEL_LICENCES", None)
        if flag is not None:
            env["VILNA_MODEL_LICENCES"] = flag
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            cwd=self.tmp,
        )

    def check(self, text: str | bytes, today: dt.date = TODAY):
        doc = ml.read_register(self.write(text))
        return ml.validate(doc, today)


def errors(findings) -> list[str]:
    return [f.text for f in findings if f.level == "error"]


class RealRegister(unittest.TestCase):
    def test_shipped_register_is_valid_and_all_allowed(self) -> None:
        entries, findings = ml.validate(ml.read_register(REGISTER), TODAY)
        self.assertEqual(errors(findings), [])
        self.assertEqual(len(entries), 13)
        self.assertTrue(all(e.status == "image" for e in entries))
        self.assertEqual(ml.exit_code(entries, findings), 0)

    def test_register_matches_gloxi_pins(self) -> None:
        """Every licence and GGUF hash in the register is the one pinned in gloxi."""
        if not (ROOT / "gloxi" / "src" / "gloxi" / "engine.py").is_file():
            self.skipTest("not inside the repository")
        doc = tomllib.loads(REGISTER.read_text(encoding="utf-8"))
        pins: dict[str, tuple[str, str, str]] = {}
        for rel in (
            "gloxi/src/gloxi/engine.py",
            "gloxi/src/gloxi/voice/models.py",
            "gloxi/src/gloxi/translate_madlad.py",
        ):
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                    call = node.value
                    fn = call.func
                    fname = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
                    kw = {k.arg: k.value for k in call.keywords}
                    target = node.targets[0]
                    if fname == "ModelFile" and isinstance(target, ast.Name):
                        pins[target.id] = (
                            ast.literal_eval(kw["licence"]),
                            ast.literal_eval(kw["sha256"]),
                            ast.literal_eval(kw["filename"]),
                        )
                    elif fname == "Pack":
                        f = kw.get("file")
                        if isinstance(f, ast.Call):
                            fkw = {k.arg: k.value for k in f.keywords}
                            pins[target.id] = (
                                ast.literal_eval(fkw["licence"]),
                                ast.literal_eval(fkw["sha256"]),
                                ast.literal_eval(fkw["filename"]),
                            )
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Tuple):
                    target = node.targets[0]
                    if isinstance(target, ast.Name) and target.id == "FILES":
                        first = node.value.elts[0]
                        fkw = {k.arg: k.value for k in first.keywords}
                        pins["FILES"] = (
                            ast.literal_eval(fkw["licence"]),
                            ast.literal_eval(fkw["sha256"]),
                            ast.literal_eval(fkw["filename"]),
                        )
        self.assertGreaterEqual(len(pins), 11)
        used = set()
        for m in doc["model"]:
            pin = m["repo_pin"].split(":", 1)[1]
            self.assertIn(pin, pins, m["id"])
            used.add(pin)
            lic, sha, filename = pins[pin]
            self.assertEqual(m["licence_spdx_or_name"], lic, m["id"])
            if "sha256_of_gguf" in m:
                self.assertTrue(filename.endswith(".gguf"), m["id"])
                self.assertEqual(m["sha256_of_gguf"], sha, m["id"])
        pinned = {k for k in pins if k not in ("MODELS", "PACKS", "START_ORDER")}
        self.assertEqual(pinned - used, set(), "a pinned model is missing from the register")

    def test_register_has_no_personal_paths(self) -> None:
        text = REGISTER.read_text(encoding="utf-8")
        self.assertNotIn("/" + "home" + "/", text)


class Validation(TmpCase):
    def test_good_entry(self) -> None:
        entries, findings = self.check(register(model()))
        self.assertEqual(errors(findings), [])
        self.assertEqual(entries[0].status, "image")

    def test_each_required_field_missing(self) -> None:
        for key in ml.REQUIRED:
            with self.subTest(key=key):
                _, findings = self.check(register(model(**{key: None})))
                self.assertIn(f"missing field {key}", errors(findings))

    def test_stale_check_date(self) -> None:
        _, findings = self.check(register(model(checked_on=dt.date(2026, 8, 1))))
        self.assertTrue(any("older than 120 days" in e for e in errors(findings)))

    def test_exactly_120_days_is_fine(self) -> None:
        _, findings = self.check(register(model(checked_on=TODAY - dt.timedelta(days=120))))
        self.assertEqual(errors(findings), [])
        _, findings = self.check(register(model(checked_on=TODAY - dt.timedelta(days=121))))
        self.assertTrue(errors(findings))

    def test_future_date(self) -> None:
        _, findings = self.check(register(model(checked_on=dt.date(2027, 1, 1))))
        self.assertTrue(any("future" in e for e in errors(findings)))

    def test_date_as_text_and_bad_date(self) -> None:
        _, findings = self.check(register(model(checked_on="2026-12-01")))
        self.assertEqual(errors(findings), [])
        for bad in ("01.12.2026", "2026-02-30", "yesterday", 20261201):
            with self.subTest(bad=bad):
                _, findings = self.check(register(model(checked_on=bad)))
                self.assertTrue(any("checked_on" in e for e in errors(findings)))

    def test_datetime_is_not_a_date(self) -> None:
        text = register(model(checked_on=None)) + "checked_on = 2026-12-01T10:00:00Z\n"
        _, findings = self.check(text)
        self.assertTrue(any("checked_on" in e for e in errors(findings)))

    def test_conditional_needs_conditions(self) -> None:
        _, findings = self.check(register(model(redistribution="conditional")))
        self.assertTrue(any("conditions" in e for e in errors(findings)))
        _, findings = self.check(register(model(commercial_use="conditional", conditions=[])))
        self.assertTrue(any("conditions" in e for e in errors(findings)))
        entries, findings = self.check(
            register(model(redistribution="conditional", conditions=["at most 100 users"]))
        )
        self.assertEqual(errors(findings), [])
        self.assertEqual(entries[0].status, "consent")

    def test_duplicate_ids(self) -> None:
        _, findings = self.check(register(model(), model()))
        self.assertTrue(any("duplicate id" in e for e in errors(findings)))

    def test_bad_id(self) -> None:
        for bad in ("Upper", "-lead", "has space", "", "a" * 101):
            with self.subTest(bad=bad):
                _, findings = self.check(register(model(id=bad)))
                self.assertTrue(errors(findings))

    def test_unknown_licence(self) -> None:
        for bad in (
            "Apache-2.0-ish",
            "Free licence",
            "MIT AND",
            "AND MIT",
            "MIT XOR Apache-2.0",
            "MIT AND CC-BY-NC-4.0 OR MIT",
            "Proprietary",
        ):
            with self.subTest(bad=bad):
                entries, findings = self.check(register(model(licence_spdx_or_name=bad)))
                self.assertTrue(any("neither an SPDX" in e for e in errors(findings)), bad)
                self.assertEqual(entries[0].status, "unknown")

    def test_licence_expressions(self) -> None:
        self.assertEqual(ml.classify_licence("MIT OR Apache-2.0"), ("free", True))
        self.assertEqual(ml.classify_licence("MIT AND CC-BY-NC-4.0"), ("noncommercial", True))
        self.assertEqual(ml.classify_licence("CC-BY-NC-4.0 OR MIT"), ("free", True))
        self.assertEqual(ml.classify_licence("gpl-3.0+"), ("free", True))
        self.assertEqual(ml.classify_licence("apache-2.0"), ("free", True))

    def test_noncommercial_licence_overrides_yes(self) -> None:
        entries, findings = self.check(register(model(licence_spdx_or_name="CC-BY-NC-4.0")))
        self.assertEqual(entries[0].status, "no")
        self.assertTrue(any("non-commercial" in e for e in errors(findings)))

    def test_noncommercial_declared_no(self) -> None:
        entries, findings = self.check(
            register(model(licence_spdx_or_name="Qwen Research", commercial_use="no"))
        )
        self.assertEqual(errors(findings), [])
        self.assertEqual(entries[0].status, "no")
        self.assertEqual(ml.exit_code(entries, findings), 1)

    def test_gemma_terms_restricted(self) -> None:
        entries, _ = self.check(register(model(licence_spdx_or_name="Gemma Terms of Use")))
        self.assertEqual(entries[0].status, "no")

    def test_conditional_licence_without_conditions(self) -> None:
        entries, findings = self.check(register(model(licence_spdx_or_name="Open RAIL-D")))
        self.assertEqual(entries[0].status, "consent")
        self.assertTrue(any("conditions" in e for e in errors(findings)))
        entries, findings = self.check(
            register(
                model(
                    licence_spdx_or_name="Open RAIL-D",
                    conditions=["no impersonation", "pass conditions on"],
                )
            )
        )
        self.assertEqual(errors(findings), [])
        self.assertEqual(entries[0].status, "consent")

    def test_redistribution_no_and_unknown(self) -> None:
        entries, findings = self.check(register(model(redistribution="no")))
        self.assertEqual(entries[0].status, "no")
        self.assertEqual(ml.exit_code(entries, findings), 1)
        entries, findings = self.check(register(model(commercial_use="unknown")))
        self.assertEqual(entries[0].status, "unknown")
        self.assertEqual(ml.exit_code(entries, findings), 1)

    def test_bad_tristate(self) -> None:
        for bad in ("Yes", "maybe", "true", "YES"):
            with self.subTest(bad=bad):
                _, findings = self.check(register(model(redistribution=bad)))
                self.assertTrue(any("must be yes, no" in e for e in errors(findings)))
        _, findings = self.check(register(model(redistribution=True)))
        self.assertTrue(any("must be text" in e for e in errors(findings)))

    def test_params(self) -> None:
        for ok in (0.6, 4, "unknown"):
            _, findings = self.check(register(model(params_b=ok)))
            self.assertEqual(errors(findings), [], ok)
        for bad in (0, -1, "4B", True, "many"):
            with self.subTest(bad=bad):
                _, findings = self.check(register(model(params_b=bad)))
                self.assertTrue(errors(findings))
        _, findings = self.check(register(model()).replace('"params_b" = 1.0', '"params_b" = nan'))
        self.assertTrue(errors(findings))
        _, findings = self.check(register(model()).replace('"params_b" = 1.0', '"params_b" = inf'))
        self.assertTrue(errors(findings))

    def test_urls(self) -> None:
        for bad in ("http://example.invalid/l", "javascript:alert(1)", "https://", "ftp://x"):
            with self.subTest(bad=bad):
                _, findings = self.check(register(model(source_url=bad)))
                self.assertTrue(any("source_url" in e for e in errors(findings)))
                _, findings = self.check(register(model(licence_url=bad)))
                self.assertTrue(any("licence_url" in e for e in errors(findings)))
        _, findings = self.check(register(model(licence_url="https://example.invalid/licence")))
        self.assertEqual(errors(findings), [])

    def test_languages(self) -> None:
        _, findings = self.check(register(model(languages=["uk", "pt-PT", "ca@valencia", "eng"])))
        self.assertEqual(errors(findings), [])
        for bad in (["Ukrainian"], ["U"], [1], "uk"):
            with self.subTest(bad=bad):
                _, findings = self.check(register(model(languages=bad)))
                self.assertTrue(errors(findings))
        _, findings = self.check(register(model(languages=[])))
        self.assertEqual(errors(findings), [])

    def test_sha(self) -> None:
        for bad in ("A" * 64, "a" * 63, "zz" * 32, 5):
            with self.subTest(bad=bad):
                _, findings = self.check(register(model(sha256_of_gguf=bad)))
                self.assertTrue(any("sha256" in e for e in errors(findings)))
        entries, findings = self.check(register(model(sha256_of_gguf=None)))
        self.assertEqual(errors(findings), [])

    def test_attribution_required_for_attribution_licences(self) -> None:
        _, findings = self.check(register(model(attribution_text="")))
        self.assertTrue(any("attribution" in e for e in errors(findings)))
        _, findings = self.check(
            register(model(licence_spdx_or_name="CC0-1.0", attribution_text=""))
        )
        self.assertEqual(errors(findings), [])

    def test_unknown_fields_warn_only(self) -> None:
        entries, findings = self.check(register(model(colour="blue"), top="extra = 1"))
        self.assertEqual(errors(findings), [])
        self.assertEqual(sum(f.level == "warning" for f in findings), 2)

    def test_schema_and_shape(self) -> None:
        _, findings = self.check("schema = 2\n")
        self.assertTrue(any("schema" in e for e in errors(findings)))
        _, findings = self.check("model = 3\n")
        self.assertTrue(any("list of tables" in e for e in errors(findings)))
        entries, findings = self.check("schema = 1\n")
        self.assertEqual(entries, [])
        self.assertEqual(ml.exit_code(entries, findings), 0)

    def test_too_many_models(self) -> None:
        text = register(*[model(id=f"m{i}") for i in range(ml.MAX_MODELS + 1)])
        _, findings = self.check(text)
        self.assertTrue(any("more than" in e for e in errors(findings)))


class Hostile(TmpCase):
    def exit_of(self, data: str | bytes, *args: str) -> subprocess.CompletedProcess:
        p = self.write(data)
        return self.run_tool("check", str(p), "--today", "2026-12-20", *args)

    def test_nul_byte(self) -> None:
        r = self.exit_of(register(model()).encode() + b"\x00")
        self.assertEqual(r.returncode, 2)
        self.assertIn("NUL", r.stderr)

    def test_not_utf8(self) -> None:
        r = self.exit_of(b"schema = 1\n# \xff\xfe\n")
        self.assertEqual(r.returncode, 2)

    def test_bom_is_accepted(self) -> None:
        r = self.exit_of(b"\xef\xbb\xbf" + register(model()).encode())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_too_large(self) -> None:
        r = self.exit_of(b"#" + b"x" * (ml.MAX_BYTES + 10))
        self.assertEqual(r.returncode, 2)
        self.assertIn("larger", r.stderr)

    def test_long_line_value(self) -> None:
        r = self.exit_of(register(model(attribution_text="a" * 100_000)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("longer than", r.stdout)

    def test_long_single_line_file(self) -> None:
        r = self.exit_of('x = "' + "y" * 900_000 + '"\n')
        self.assertEqual(r.returncode, 0)
        r = self.exit_of(register(model(family="y" * 900_000)))
        self.assertEqual(r.returncode, 1)

    def test_repeated_key(self) -> None:
        r = self.exit_of(register(model()) + 'id = "other"\n')
        self.assertEqual(r.returncode, 2)
        self.assertIn("TOML", r.stderr)

    def test_repeated_table(self) -> None:
        r = self.exit_of("[model]\nid = 'a'\n[model]\n")
        self.assertEqual(r.returncode, 2)

    def test_deep_nesting(self) -> None:
        r = self.exit_of("x = " + "[" * 3000 + "]" * 3000 + "\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("nested", r.stderr)
        r = self.exit_of("x = " + "{a=" * 50 + "1" + "}" * 50 + "\n")
        self.assertEqual(r.returncode, 2)
        # moderate depth that tomllib itself accepts: only the limit refuses it
        for opener, closer in (("[", "]"), ("{a=", "}")):
            with self.subTest(opener=opener):
                r = self.exit_of(
                    "x = " + opener * 9 + ("1" if opener == "[" else "1") + closer * 9 + "\n"
                )
                self.assertEqual(r.returncode, 2)
                self.assertIn("nested deeper", r.stderr)
                r = self.exit_of("# " + "[" * 40 + "\n" + register(model(note="[" * 3)))
                self.assertIn(r.returncode, (0, 1))
                self.assertNotIn("nested", r.stderr)

    def test_brackets_in_strings_do_not_count(self) -> None:
        text = register(model(attribution_text="[" * 40 + '"""' + "{" * 40))
        self.assertLessEqual(ml.nesting(text), 2)  # [[model]] itself is depth 2
        r = self.exit_of(text)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_unicode_lookalike_licence(self) -> None:
        spoofs = [
            "\u0410pache-2.0",  # Cyrillic A
            "M\u0406T",  # Cyrillic I
            "Apache\u20102.0",  # hyphen
            "\uff2d\uff29\uff34",  # fullwidth MIT
            "MIT\u200b",  # zero width space
            "Apache-2.0\u202e",  # bidi override
        ]
        for s in spoofs:
            with self.subTest(s=ascii(s)):
                r = self.exit_of(register(model(licence_spdx_or_name=s)))
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertNotIn(s, r.stdout)

    def test_control_characters_in_output_are_escaped(self) -> None:
        r = self.exit_of(register(model(id="ok\u001b[31mred")))
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("\u001b", r.stdout)
        self.assertIn("\\u001b", r.stdout)

    def test_bidi_in_attribution_refused(self) -> None:
        r = self.exit_of(register(model(attribution_text="Authors \u202eexe.txt")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("invisible", r.stdout)

    def test_licence_with_spaces(self) -> None:
        r = self.exit_of(register(model(licence_spdx_or_name=" Apache-2.0 ")))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("extra spaces", r.stdout)

    def test_licence_case_spoof_noncommercial(self) -> None:
        r = self.exit_of(register(model(licence_spdx_or_name="cc-by-nc-4.0")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("May not be redistributed (1)", r.stdout)

    def test_directory_and_missing(self) -> None:
        r = self.run_tool("check", str(self.tmp))
        self.assertEqual(r.returncode, 2)
        r = self.run_tool("check", str(self.tmp / "nope.toml"))
        self.assertEqual(r.returncode, 2)

    def test_empty_required_text(self) -> None:
        for key in ("family", "attribution_text"):
            with self.subTest(key=key):
                _, findings = self.check(register(model(**{key: "   "})))
                if key == "family":
                    self.assertTrue(any("family is empty" in e for e in errors(findings)))

    def test_bad_conditions(self) -> None:
        for bad in ("text", [""], [1], ["ok", "  "]):
            with self.subTest(bad=bad):
                _, findings = self.check(
                    register(model(redistribution="conditional", conditions=bad))
                )
                self.assertTrue(errors(findings), bad)

    def test_fifo_does_not_hang(self) -> None:
        p = self.tmp / "fifo"
        os.mkfifo(p)
        r = self.run_tool("check", str(p))
        self.assertEqual(r.returncode, 2)

    def test_symlink_to_register(self) -> None:
        p = self.write(register(model()))
        link = self.tmp / "link.toml"
        link.symlink_to(p)
        r = self.run_tool("check", str(link), "--today", "2026-12-20")
        self.assertEqual(r.returncode, 0)

    def test_many_languages(self) -> None:
        r = self.exit_of(register(model(languages=["uk"] * 1000)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("more than 200", r.stdout)

    def test_unterminated_string(self) -> None:
        r = self.exit_of('[[model]]\nid = "abc\n')
        self.assertEqual(r.returncode, 2)


class CommandLine(TmpCase):
    def test_switched_off_by_default(self) -> None:
        r = self.run_tool("check", flag=None)
        self.assertEqual(r.returncode, 2)
        self.assertIn("switched off", r.stderr)
        r = self.run_tool("check", flag="0")
        self.assertEqual(r.returncode, 2)

    def test_help_without_flag(self) -> None:
        r = self.run_tool("--help", flag=None)
        self.assertEqual(r.returncode, 0)

    def test_usage_errors(self) -> None:
        for args in ((), ("frobnicate",), ("check", "a", "b")):
            with self.subTest(args=args):
                r = self.run_tool(*args)
                self.assertEqual(r.returncode, 2)
        p = self.write(register(model()))
        r = self.run_tool("check", str(p), "--today", "17.12.2026")
        self.assertEqual(r.returncode, 2)
        r = self.run_tool("check", str(p), "--register", str(p))
        self.assertEqual(r.returncode, 2)
        r = self.run_tool("notice", str(p), "--json")
        self.assertEqual(r.returncode, 2)

    def test_default_register(self) -> None:
        r = self.run_tool("check", "--today", "2026-12-20")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_tool("notice")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.startswith("NOTICE"))

    def test_json(self) -> None:
        p = self.write(
            register(
                model(), model(id="nc", licence_spdx_or_name="CC-BY-NC-4.0", commercial_use="no")
            )
        )
        r = self.run_tool("check", "--register", str(p), "--today", "2026-12-20", "--json")
        self.assertEqual(r.returncode, 1)
        data = json.loads(r.stdout)
        self.assertEqual([m["status"] for m in data["models"]], ["image", "no"])

    def test_positional_register(self) -> None:
        p = self.write(register(model()))
        r = self.run_tool("check", str(p), "--today", "2026-12-20")
        self.assertEqual(r.returncode, 0)

    def test_notice_groups_and_conditions(self) -> None:
        p = self.write(
            register(
                model(),
                model(
                    id="rail",
                    licence_spdx_or_name="MIT",
                    redistribution="conditional",
                    conditions=["no fraud"],
                ),
                model(id="nc", licence_spdx_or_name="CC-BY-NC-4.0", commercial_use="no"),
            )
        )
        r = self.run_tool("notice", str(p), "--today", "2026-12-20")
        self.assertEqual(r.returncode, 1)
        self.assertIn("(offered with consent)", r.stdout)
        self.assertIn("Condition: no fraud", r.stdout)
        self.assertIn("Not included", r.stdout)
        self.assertIn("* nc [CC-BY-NC-4.0]", r.stdout)

    def test_notice_refuses_invalid_register(self) -> None:
        p = self.write(register(model(family=None)))
        r = self.run_tool("notice", str(p), "--today", "2026-12-20")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertIn("missing field family", r.stderr)

    def test_flag_values(self) -> None:
        for v in ("1", "true", "YES", "on"):
            self.assertTrue(ml.enabled({"VILNA_MODEL_LICENCES": v}))
        for v in ("", "0", "off", "no"):
            self.assertFalse(ml.enabled({"VILNA_MODEL_LICENCES": v}))

    def test_no_network_or_subprocess(self) -> None:
        src = TOOL.read_text(encoding="utf-8")
        tree = ast.parse(src)
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        self.assertLessEqual(mods, set(sys.stdlib_module_names))
        self.assertFalse(mods & {"subprocess", "socket", "urllib", "http", "httpx", "requests"})


if __name__ == "__main__":
    unittest.main()
