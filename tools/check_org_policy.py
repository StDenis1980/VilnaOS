#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check an organisation policy file for agent tools (issue #638, D376).

An organisation may want to say which tools of the agents its people may use:
which are allowed, which are denied, and which are allowed only after the person
confirms. This check only READS such a policy file (TOML) and says what is wrong
with it. It applies nothing, changes no permission, starts no program, opens no
network connection and writes no file.

The file (TOML, version 1):

    version = 1
    org_id = "example-org"          # optional: a short name, a-z, 0-9, "_" and "-"

    [agent_tools]
    allow = ["org.vilna.mcp.weather.*"]          # allowed
    confirm = ["org.vilna.mcp.files.write"]      # allowed only after a confirmation
    deny = ["org.vilna.mcp.mail.send"]           # never allowed

A tool is named "<server>.<operation>", as in the Sandro manifests, for example
"org.vilna.mcp.files.read". A wildcard is allowed only as the last part:
"org.vilna.mcp.files.*" (every operation of one server) or "*" (every tool).
The three lists are optional, but at least one tool must be named in the file.
A tool that no list names is not decided by the policy; the check says nothing
about it.

The names and the risk levels come from the Sandro manifests of this repository
(sandro/src/sandro/manifests/*.toml and sandro/catalogue/*.toml), read only.
This is not the organisation policy of tools/vilna_policy.py (D174: removable
media, screen lock, apps, VPN ...), which has its own schema and no agent tools.

Errors (exit code 1): bad TOML or text that is not UTF-8; unknown keys or a wrong
type; a version other than 1; an empty policy; a tool name that no manifest has
(with the closest known name as a suggestion); a wildcard that matches no tool;
a tool named twice in one list or put in two lists (also through a wildcard);
a name with a control, invisible or bidirectional character.

Warnings (listed, exit code 0 unless --strict): a dangerous tool (level R3, R4 or
"forbidden" in its manifest) in "allow", that is allowed without confirmation;
a tool that is both allowed by a wildcard and named again in the same list.

--explain prints every error and warning again in Ukrainian, English and Spanish.

The check is off unless VILNA_CHECK_ORG_POLICY=1 is set or --enable is given;
without it the exit code is 2. Without FILE the example
tools/org_policy_example.toml of this repository is checked.

Run: VILNA_CHECK_ORG_POLICY=1 python3 tools/check_org_policy.py [FILE ...]
         [--strict] [--explain] [--json]
Exit code: 0 the file is fine (warnings allowed, unless --strict), 1 problems
found in the content, 2 wrong call, switched off, or a file that cannot be
checked (missing, not a regular file, a symbolic link, over 256 KiB).
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

ENABLE_ENV = "VILNA_CHECK_ORG_POLICY"
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = "tools/org_policy_example.toml"
MANIFEST_DIRS = ("sandro/src/sandro/manifests", "sandro/catalogue")
FORMAT_VERSION = 1
MAX_FILE_BYTES = 256 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_FILES = 100
MAX_ENTRIES = 2000  # tool names in all lists together
MAX_NAME = 200
MAX_PROBLEMS = 200  # more are counted, not listed
LISTS = ("allow", "confirm", "deny")
TOP_KEYS = ("version", "org_id", "agent_tools")
DANGEROUS = frozenset({"R3", "R4", "forbidden"})
ORG_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
TOOL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
LANGS = ("uk", "en", "es")

# Every message in three languages. The English text is also the message key.
TEXTS: dict[str, dict[str, str]] = {
    "bad_toml": {
        "en": "the file is not valid TOML: {detail}",
        "uk": "файл не є правильним TOML: {detail}",
        "es": "el archivo no es TOML válido: {detail}",
    },
    "not_utf8": {
        "en": "the file is not valid UTF-8 (line {line})",
        "uk": "файл не в кодуванні UTF-8 (рядок {line})",
        "es": "el archivo no está en UTF-8 (línea {line})",
    },
    "nul_byte": {
        "en": "the file contains a NUL byte; it is not a text policy",
        "uk": "у файлі є нульовий байт; це не текстова політика",
        "es": "el archivo contiene un byte NUL; no es una política de texto",
    },
    "too_deep": {
        "en": "the file is nested too deeply",
        "uk": "файл вкладений надто глибоко",
        "es": "el archivo está anidado demasiado profundamente",
    },
    "empty_policy": {
        "en": "the policy is empty: name at least one tool in allow, confirm or deny",
        "uk": "політика порожня: назвіть хоча б один інструмент у allow, confirm або deny",
        "es": "la política está vacía: nombre al menos una herramienta en allow, confirm o deny",
    },
    "unknown_key": {
        "en": "unknown key {key}{hint}",
        "uk": "невідомий ключ {key}{hint}",
        "es": "clave desconocida {key}{hint}",
    },
    "bad_version": {
        "en": "version must be the integer {supported}, not {version}",
        "uk": "version має бути цілим числом {supported}, а не {version}",
        "es": "version debe ser el número entero {supported}, no {version}",
    },
    "missing_version": {
        "en": "version is missing; write version = {supported}",
        "uk": "немає version; напишіть version = {supported}",
        "es": "falta version; escriba version = {supported}",
    },
    "bad_org_id": {
        "en": "org_id must be a short name of a-z, 0-9, _ and -, at most 48 characters",
        "uk": "org_id має бути короткою назвою з a-z, 0-9, _ і -, до 48 символів",
        "es": "org_id debe ser un nombre corto de a-z, 0-9, _ y -, de hasta 48 caracteres",
    },
    "not_table": {
        "en": "agent_tools must be a table: [agent_tools]",
        "uk": "agent_tools має бути таблицею: [agent_tools]",
        "es": "agent_tools debe ser una tabla: [agent_tools]",
    },
    "not_list": {
        "en": "{list} must be a list of tool names",
        "uk": "{list} має бути списком назв інструментів",
        "es": "{list} debe ser una lista de nombres de herramientas",
    },
    "not_string": {
        "en": "{list}: entry {index} is not a text",
        "uk": "{list}: запис {index} не є текстом",
        "es": "{list}: la entrada {index} no es un texto",
    },
    "too_many": {
        "en": "more than {n} tool names in the lists",
        "uk": "у списках понад {n} назв інструментів",
        "es": "más de {n} nombres de herramientas en las listas",
    },
    "bad_chars": {
        "en": "{list}: the name {name} has a control, invisible or bidirectional character",
        "uk": "{list}: у назві {name} є керівний, невидимий або двонапрямний символ",
        "es": "{list}: el nombre {name} tiene un carácter de control, invisible o bidireccional",
    },
    "bad_wildcard": {
        "en": "{list}: {name}: a wildcard is allowed only as the last part, as in server.* or *",
        "uk": "{list}: {name}: символ * дозволено лише останньою частиною, як у server.* або *",
        "es": "{list}: {name}: el comodín solo se permite como última parte, como en server.* o *",
    },
    "bad_name": {
        "en": "{list}: {name} is not a tool name (letters, digits, dot, _ and -)",
        "uk": "{list}: {name} не є назвою інструмента (літери, цифри, крапка, _ і -)",
        "es": "{list}: {name} no es un nombre de herramienta (letras, dígitos, punto, _ y -)",
    },
    "unknown_tool": {
        "en": "{list}: unknown tool {name}{hint}",
        "uk": "{list}: невідомий інструмент {name}{hint}",
        "es": "{list}: herramienta desconocida {name}{hint}",
    },
    "unknown_server": {
        "en": "{list}: the wildcard {name} matches no known tool{hint}",
        "uk": "{list}: символ підстановки {name} не відповідає жодному відомому інструменту{hint}",
        "es": "{list}: el comodín {name} no coincide con ninguna herramienta conocida{hint}",
    },
    "did_you_mean": {
        "en": "; did you mean {name}?",
        "uk": "; можливо, ви мали на увазі {name}?",
        "es": "; ¿quizá quiso decir {name}?",
    },
    "duplicate": {
        "en": "{list}: {name} is named twice in this list",
        "uk": "{list}: {name} названо двічі в цьому списку",
        "es": "{list}: {name} aparece dos veces en esta lista",
    },
    "repeated_by_wildcard": {
        "en": "{list}: {name} is already covered by {wild} in the same list",
        "uk": "{list}: {name} уже покрито записом {wild} у тому самому списку",
        "es": "{list}: {name} ya está cubierto por {wild} en la misma lista",
    },
    "two_lists": {
        "en": "{name} is in {first} and {second}; a tool can be in only one list",
        "uk": "{name} є в {first} і в {second}; інструмент може бути лише в одному списку",
        "es": "{name} está en {first} y en {second}; una herramienta solo puede estar en una lista",
    },
    "overlap": {
        "en": (
            "{first}: {a} and {second}: {b} name the same tool ({tool}); a "
            "tool can be in only one list"
        ),
        "uk": (
            "{first}: {a} і {second}: {b} називають той самий інструмент "
            "({tool}); інструмент може бути лише в одному списку"
        ),
        "es": (
            "{first}: {a} y {second}: {b} nombran la misma herramienta "
            "({tool}); una herramienta solo puede estar en una lista"
        ),
    },
    "dangerous_allow": {
        "en": (
            "allow: {name} is dangerous (level {level}) and is allowed "
            "without confirmation; put it in confirm or deny"
        ),
        "uk": (
            "allow: {name} небезпечний (рівень {level}) і дозволений без "
            "підтвердження; перенесіть його в confirm або deny"
        ),
        "es": (
            "allow: {name} es peligrosa (nivel {level}) y está permitida sin "
            "confirmación; pásela a confirm o deny"
        ),
    },
    "dangerous_wildcard": {
        "en": (
            "allow: {name} allows {count} dangerous tool(s) without "
            "confirmation, for example {tool} (level {level}); put them in "
            "confirm or deny"
        ),
        "uk": (
            "allow: {name} дозволяє {count} небезпечних інструментів без "
            "підтвердження, наприклад {tool} (рівень {level}); перенесіть їх "
            "у confirm або deny"
        ),
        "es": (
            "allow: {name} permite {count} herramienta(s) peligrosa(s) sin "
            "confirmación, por ejemplo {tool} (nivel {level}); páselas a confirm o deny"
        ),
    },
    "no_manifests": {
        "en": "no Sandro manifest could be read; tool names and risk levels are not checked",
        "uk": (
            "не вдалося прочитати жоден маніфест Sandro; назви інструментів і "
            "рівні ризику не перевірено"
        ),
        "es": (
            "no se pudo leer ningún manifiesto de Sandro; no se comprueban "
            "nombres ni niveles de riesgo"
        ),
    },
}


def text(msg_key: str, lang: str, **values: object) -> str:
    return TEXTS[msg_key][lang].format(**values)


def show(value: object, limit: int = 80) -> str:
    """Text from an untrusted file, safe to print: no control or invisible characters."""
    out = []
    for ch in str(value)[:limit]:
        if ch.isprintable() and unicodedata.category(ch) not in ("Cf", "Cs", "Co", "Cn"):
            out.append(ch)
        else:
            out.append("?")
    more = "..." if len(str(value)) > limit else ""
    return '"' + "".join(out) + '"' + more


def bad_character(value: str) -> bool:
    return any(
        unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") for ch in value
    )


class InputError(Exception):
    """The file cannot be checked at all (exit code 2)."""


@dataclass
class Problem:
    path: str
    line: int
    rule: str
    warning: bool
    values: dict[str, object] = field(default_factory=dict)

    def message(self, lang: str) -> str:
        values = dict(self.values)
        if "hint_name" in values:
            hint = values.pop("hint_name")
            values["hint"] = text("did_you_mean", lang, name=hint) if hint else ""
        return text(self.rule, lang, **values)

    def format(self, lang: str = "en") -> str:
        kind = "warning" if self.warning else "error"
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {kind}: {self.rule}: {self.message(lang)}"


# --------------------------------------------------------------------------------------
# The known tools, from the Sandro manifests (read only)
# --------------------------------------------------------------------------------------


def _read_small(path: Path, limit: int) -> bytes | None:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return None
            return fh.read(limit + 1)
    except (OSError, ValueError):
        return None


def load_tools(root: Path = ROOT) -> dict[str, str]:
    """{"<server>.<operation>": level} from the manifests; a broken manifest is skipped."""
    tools: dict[str, str] = {}
    for folder in MANIFEST_DIRS:
        directory = root / folder
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names[:500]:
            if not name.endswith(".toml"):
                continue
            data = _read_small(directory / name, MAX_MANIFEST_BYTES)
            if data is None:
                continue
            try:
                doc = tomllib.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError, ValueError):
                continue
            server = doc.get("tool")
            operations = doc.get("operations")
            if not isinstance(server, str) or not isinstance(operations, dict):
                continue
            for op, body in operations.items():
                level = body.get("level") if isinstance(body, dict) else None
                tools[f"{server}.{op}"] = level if isinstance(level, str) else "unknown"
    return tools


def servers_of(tools: dict[str, str]) -> list[str]:
    return sorted({name.rsplit(".", 1)[0] for name in tools})


def is_wildcard(name: str) -> bool:
    return name == "*" or name.endswith(".*")


def matches(pattern: str, tool: str) -> bool:
    if pattern == "*":
        return True
    if pattern.endswith(".*"):
        return tool.startswith(pattern[:-1]) and "." not in tool[len(pattern) - 1 :]
    return pattern == tool


def covered(pattern: str, tools: dict[str, str]) -> list[str]:
    return sorted(t for t in tools if matches(pattern, t))


def closest(name: str, tools: dict[str, str]) -> str:
    pool = list(tools)
    if is_wildcard(name):
        pool = [s + ".*" for s in servers_of(tools)]
    found = difflib.get_close_matches(name, pool, n=1, cutoff=0.6)
    if not found and not is_wildcard(name):
        # a wrong operation on a known server: suggest that server's operations
        server = name.rsplit(".", 1)[0]
        same = [t for t in tools if t.rsplit(".", 1)[0] == server]
        found = difflib.get_close_matches(name, same, n=1, cutoff=0.3)
    return show(found[0]) if found else ""


# --------------------------------------------------------------------------------------
# Reading the policy file
# --------------------------------------------------------------------------------------


def read_policy(path: Path, label: str) -> tuple[str | None, Problem | None]:
    """The text, or a content problem (not UTF-8, NUL); InputError if it cannot be read."""
    try:
        info = path.lstat()
    except OSError as err:
        raise InputError(f"{show(label)}: {err.strerror or 'cannot be read'}") from None
    except ValueError:
        raise InputError(f"{show(label)}: the file name is not valid") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(f"{show(label)}: is a symbolic link; not followed")
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{show(label)}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(f"{show(label)}: larger than {MAX_FILE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            opened = os.fstat(fh.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise InputError(f"{show(label)}: not a regular file")
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as err:
        raise InputError(f"{show(label)}: {err.strerror or 'cannot be read'}") from None
    except ValueError:
        raise InputError(f"{show(label)}: the file name is not valid") from None
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"{show(label)}: larger than {MAX_FILE_BYTES} bytes")
    if b"\x00" in data:
        return None, Problem(label, 0, "nul_byte", False)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        return None, Problem(label, line, "not_utf8", False, {"line": line})


def find_line(lines: list[str], needle: str) -> int:
    for number, line in enumerate(lines, 1):
        if needle in line:
            return number
    return 0


# --------------------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------------------


def check_text(label: str, source: str, tools: dict[str, str]) -> list[Problem]:
    lines = source.split("\n")
    problems: list[Problem] = []

    def add(rule: str, line: int, warning: bool = False, **values: object) -> None:
        problems.append(Problem(label, line, rule, warning, values))

    try:
        doc = tomllib.loads(source)
    except tomllib.TOMLDecodeError as err:
        found = re.search(r"line (\d+)", str(err))
        line = int(found.group(1)) if found else 0
        detail = show(str(err), 160)
        add("bad_toml", line, detail=detail)
        return problems
    except (RecursionError, ValueError):
        add("too_deep", 0)
        return problems

    if not doc:
        add("empty_policy", 0)
        return problems

    for key in doc:
        if key not in TOP_KEYS:
            near = difflib.get_close_matches(key, TOP_KEYS, n=1, cutoff=0.6)
            add(
                "unknown_key",
                find_line(lines, key),
                key=show(key),
                hint_name=show(near[0]) if near else "",
            )
    if "version" not in doc:
        add("missing_version", 0, supported=FORMAT_VERSION)
    elif type(doc["version"]) is not int or doc["version"] != FORMAT_VERSION:
        add(
            "bad_version",
            find_line(lines, "version"),
            supported=FORMAT_VERSION,
            version=show(doc["version"]),
        )
    if "org_id" in doc and not (isinstance(doc["org_id"], str) and ORG_ID.fullmatch(doc["org_id"])):
        add("bad_org_id", find_line(lines, "org_id"))

    table = doc.get("agent_tools", {})
    if not isinstance(table, dict):
        add("not_table", find_line(lines, "agent_tools"))
        return problems
    for key in table:
        if key not in LISTS:
            near = difflib.get_close_matches(key, LISTS, n=1, cutoff=0.6)
            add(
                "unknown_key",
                find_line(lines, key),
                key="agent_tools." + show(key),
                hint_name=show(near[0]) if near else "",
            )

    entries: dict[str, list[str]] = {name: [] for name in LISTS}
    total = 0
    for name in LISTS:
        if name not in table:
            continue
        value = table[name]
        if not isinstance(value, list):
            add("not_list", find_line(lines, name), list=name)
            continue
        for index, item in enumerate(value, 1):
            total += 1
            if total > MAX_ENTRIES:
                add("too_many", 0, n=MAX_ENTRIES)
                return problems
            if not isinstance(item, str):
                add("not_string", find_line(lines, name), list=name, index=index)
                continue
            entries[name].append(item)
    if not any(entries.values()) and not problems:
        add("empty_policy", find_line(lines, "agent_tools"))
        return problems
    if not any(entries.values()):
        add("empty_policy", find_line(lines, "agent_tools"))

    if not tools:
        add("no_manifests", 0, warning=True)

    valid: dict[str, list[str]] = {name: [] for name in LISTS}
    for name in LISTS:
        seen: set[str] = set()
        for item in entries[name]:
            line = find_line(lines, item) if item and item.isprintable() else 0
            if bad_character(item):
                add("bad_chars", line, list=name, name=show(item))
                continue
            if len(item) > MAX_NAME:
                add("bad_name", line, list=name, name=show(item))
                continue
            if "*" in item and not (
                item == "*" or (item.endswith(".*") and "*" not in item[:-2] and len(item) > 2)
            ):
                add("bad_wildcard", line, list=name, name=show(item))
                continue
            if item != "*" and not TOOL_NAME.fullmatch(item.replace(".*", "")):
                add("bad_name", line, list=name, name=show(item))
                continue
            if item in seen:
                add("duplicate", line, list=name, name=show(item))
                continue
            seen.add(item)
            if tools:
                if is_wildcard(item):
                    if not covered(item, tools):
                        add(
                            "unknown_server",
                            line,
                            list=name,
                            name=show(item),
                            hint_name=closest(item, tools),
                        )
                        continue
                elif item not in tools:
                    add(
                        "unknown_tool",
                        line,
                        list=name,
                        name=show(item),
                        hint_name=closest(item, tools),
                    )
                    continue
            valid[name].append(item)
        # a name repeated through a wildcard of the same list
        wilds = [w for w in valid[name] if is_wildcard(w)]
        for item in valid[name]:
            for wild in wilds:
                if wild != item and matches(wild, item if not is_wildcard(item) else item[:-2]):
                    if is_wildcard(item) and wild != "*":
                        continue
                    add(
                        "repeated_by_wildcard",
                        find_line(lines, item),
                        warning=True,
                        list=name,
                        name=show(item),
                        wild=show(wild),
                    )
                    break

    # the same tool in two lists, directly or through a wildcard
    for i, first in enumerate(LISTS):
        for second in LISTS[i + 1 :]:
            for a in valid[first]:
                for b in valid[second]:
                    line = find_line(lines, b)
                    if a == b:
                        add("two_lists", line, name=show(a), first=first, second=second)
                    elif is_wildcard(a) or is_wildcard(b):
                        common = _common(a, b, tools)
                        if common:
                            add(
                                "overlap",
                                line,
                                first=first,
                                a=show(a),
                                second=second,
                                b=show(b),
                                tool=show(common),
                            )

    # dangerous tools allowed without confirmation
    for item in valid["allow"]:
        if not tools:
            break
        if is_wildcard(item):
            risky = [t for t in covered(item, tools) if tools[t] in DANGEROUS]
            # a dangerous tool that confirm or deny names explicitly is taken out again
            taken = set(valid["confirm"]) | set(valid["deny"])
            risky = [t for t in risky if t not in taken]
            if risky:
                add(
                    "dangerous_wildcard",
                    find_line(lines, item),
                    warning=True,
                    name=show(item),
                    count=len(risky),
                    tool=show(risky[0]),
                    level=tools[risky[0]],
                )
        elif tools.get(item) in DANGEROUS:
            add(
                "dangerous_allow",
                find_line(lines, item),
                warning=True,
                name=show(item),
                level=tools[item],
            )
    return problems


def _common(a: str, b: str, tools: dict[str, str]) -> str:
    """One tool named by both entries, when at least one is a wildcard; "" if none."""
    if not is_wildcard(a) and matches(b, a):
        return a
    if not is_wildcard(b) and matches(a, b):
        return b
    if is_wildcard(a) and is_wildcard(b):
        if a == "*" or b == "*":
            return a if b == "*" else b
        if a == b:
            return a
    if tools:
        both = [t for t in tools if matches(a, t) and matches(b, t)]
        return both[0] if both else ""
    return ""


# --------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {show(message, 200)}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: Sequence[str] | None = None) -> int:
    parser = Parser(
        prog="check_org_policy.py",
        description="Check an organisation policy file for agent tools (read only).",
    )
    parser.add_argument("files", nargs="*", metavar="FILE")
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument("--strict", action="store_true", help="warnings also make the exit code 1")
    parser.add_argument("--explain", action="store_true", help="repeat findings in uk, en and es")
    parser.add_argument("--json", action="store_true", help="print the findings as JSON")
    try:
        args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    except SystemExit as err:
        return err.code if isinstance(err.code, int) and err.code in (0, 1, 2) else 2
    if not (args.enable or os.environ.get(ENABLE_ENV, "") == "1"):
        print(
            f"check_org_policy is off: set {ENABLE_ENV}=1 or pass --enable",
            file=sys.stderr,
        )
        return 2
    files = args.files or [DEFAULT_FILE]
    if len(files) > MAX_FILES:
        print(f"more than {MAX_FILES} files", file=sys.stderr)
        return 2
    tools = load_tools(ROOT)
    problems: list[Problem] = []
    checked = 0
    for given in files:
        path = Path(given)
        if not path.is_absolute() and given == DEFAULT_FILE and not path.exists():
            path = ROOT / DEFAULT_FILE
        label = given
        try:
            source, problem = read_policy(path, label)
        except InputError as err:
            print(f"cannot check: {err}", file=sys.stderr)
            return 2
        except RecursionError:
            print("cannot check: input nested too deeply", file=sys.stderr)
            return 2
        if problem is not None:
            problems.append(problem)
        elif source is not None:
            problems.extend(check_text(label, source, tools))
        checked += 1
    errors = sum(not p.warning for p in problems)
    warnings = sum(p.warning for p in problems)
    shown = problems[:MAX_PROBLEMS]
    if args.json:
        print(
            json.dumps(
                {
                    "files": checked,
                    "errors": errors,
                    "warnings": warnings,
                    "known_tools": len(tools),
                    "problems": [
                        {
                            "path": p.path,
                            "line": p.line,
                            "rule": p.rule,
                            "warning": p.warning,
                            **{lang: p.message(lang) for lang in LANGS},
                        }
                        for p in shown
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for p in shown:
            print(p.format("en"), file=sys.stderr)
            if args.explain:
                for lang in LANGS:
                    print(f"    [{lang}] {p.message(lang)}", file=sys.stderr)
        if len(problems) > MAX_PROBLEMS:
            print(f"... {len(problems) - MAX_PROBLEMS} more not listed", file=sys.stderr)
        print(
            f"checked {checked} file(s), {len(tools)} known tool(s): "
            f"{errors} error(s), {warnings} warning(s)"
        )
    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
