#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the snapper snapshot policy for undoing a Gloxi action (D193).

The tool reads snapper configuration files from a folder given on the
command line (a copy of /etc/snapper/configs; the system folder is never
read by default) and, if given, a saved listing of the snapshots: the text
of ``snapper list`` (with or without the userdata column) or the JSON of
``snapper --jsonout list``. It never runs snapper and never writes anything.

It checks, for every config of a person's home (a config named
``mitos-<uid>``, or one whose SUBVOLUME is /home or below it):

* before/after: the listing has pairs of a ``pre`` snapshot and the ``post``
  snapshot that names it, made for a Gloxi action (description starting
  with ``Mitos: before`` / ``Mitos: after``, or userdata ``mitos=``);
* retention: the snapshots are not cleaned earlier than N hours
  (``--hours``, 24 by default): NUMBER_MIN_AGE, and TIMELINE_MIN_AGE when
  the timeline cleanup is on. EMPTY_PRE_POST_CLEANUP removes only pairs in
  which the action changed nothing, so it is reported, not counted;
* space: SPACE_LIMIT and FREE_LIMIT are shares between 0 and 1, QGROUP,
  when set, is a qgroup name;
* the /home subvolume: some config takes snapshots of /home or of a home
  below it, or the root config is on a system where /home is not a
  separate subvolume (only known from ``--home-subvolume``);
* secrets: a config whose subvolume holds the keyring or other secrets is
  reported; descriptions and userdata in the output are hidden when they
  name a keyring, a secret, a password or a token.

Verdict, "enough for undo within 24 hours": yes, no or unknown. Exit code:
0 yes, 1 no, 2 unknown, bad input, over a limit, a wrong call, or switched
off. The command line works only with VILNA_SNAPSHOT_POLICY=1; --help works
always. Symbolic links are not followed.

Run: python3 tools/check_snapshot_policy.py check --configs DIR [--list FILE]
"""

from __future__ import annotations

import argparse
import gettext
import json
import math
import os
import re
import shlex
import stat
import sys
import unicodedata
from dataclasses import dataclass, field

sys.dont_write_bytecode = True

DOMAIN = "check_snapshot_policy"
ENV_FLAG = "VILNA_SNAPSHOT_POLICY"
MAX_CONFIG_BYTES = 1024 * 1024
MAX_LIST_BYTES = 50 * 1024 * 1024
MAX_CONFIGS = 1000
MAX_LINE = 64 * 1024
MAX_JSON_DEPTH = 64
MAX_ROWS = 500_000
MAX_SHOWN = 200

N_ = gettext.gettext

# Snapper defaults (snapper 0.11, the template of create-config).
DEFAULTS = {
    "NUMBER_CLEANUP": "yes",
    "NUMBER_MIN_AGE": "1800",
    "NUMBER_LIMIT": "50",
    "TIMELINE_CREATE": "yes",
    "TIMELINE_CLEANUP": "yes",
    "TIMELINE_MIN_AGE": "1800",
    "EMPTY_PRE_POST_CLEANUP": "no",
    "EMPTY_PRE_POST_MIN_AGE": "1800",
    "SPACE_LIMIT": "0.5",
    "FREE_LIMIT": "0.2",
    "QGROUP": "",
}

KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
SECRET_WORDS = re.compile(
    r"keyring|key-ring|secret|password|passwd|token|credential|гаманець|пароль",
    re.IGNORECASE,
)
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


class InputError(Exception):
    """The input cannot be read; exit code 2."""


def enabled(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def shown(value: object, limit: int = MAX_SHOWN) -> str:
    """Text safe for a terminal: hidden characters as escapes, cut when long."""
    text = value if isinstance(value, str) else str(value)
    out = []
    for ch in text:
        if ch != " " and (unicodedata.category(ch) in _HIDDEN or not ch.isprintable()):
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(ch)
    result = "".join(out)
    return result[:limit] + "..." if len(result) > limit else result


def read_regular(path: str, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError(f"{shown(path)}: no such file") from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):
            raise InputError(f"{shown(path)}: not a regular file (a symbolic link?)") from None
        raise InputError(f"{shown(path)}: cannot read ({type(e).__name__})") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(f"{shown(path)}: not a regular file")
        if st.st_size > limit:
            raise InputError(f"{shown(path)}: larger than {limit} bytes")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError(f"{shown(path)}: larger than {limit} bytes")
            chunks.append(chunk)
        data = b"".join(chunks)
    except OSError as e:
        raise InputError(f"{shown(path)}: cannot read ({type(e).__name__})") from None
    finally:
        os.close(fd)
    if b"\x00" in data:
        raise InputError(f"{shown(path)}: contains NUL bytes")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data


def decode(data: bytes, path: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError(f"{shown(path)}: not UTF-8") from None


# --- configs -----------------------------------------------------------------------------


def parse_config(text: str, path: str) -> dict[str, str]:
    """KEY=VALUE lines in the sysconfig style; quotes as the shell reads them."""
    values: dict[str, str] = {}
    for number, line in enumerate(text.split("\n"), 1):
        if len(line) > MAX_LINE:
            raise InputError(f"{shown(path)}: line {number}: longer than {MAX_LINE} characters")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise InputError(f"{shown(path)}: line {number}: not KEY=VALUE")
        key, raw = stripped.split("=", 1)
        key = key.strip()
        if not KEY_RE.match(key):
            raise InputError(f"{shown(path)}: line {number}: bad key {shown(key, 40)}")
        if key in values:
            raise InputError(f"{shown(path)}: line {number}: {key} is set twice")
        raw = raw.strip()
        try:
            parts = shlex.split(raw, posix=True) if raw else [""]
        except ValueError:
            raise InputError(f"{shown(path)}: line {number}: unclosed quote") from None
        if len(parts) > 1 and raw[:1] not in ("'", '"'):
            # Unquoted words with spaces: snapper keeps them as written.
            parts = [raw]
        values[key] = parts[0] if parts else ""
    return values


@dataclass
class Config:
    name: str
    values: dict[str, str]

    def get(self, key: str) -> str:
        return self.values.get(key, DEFAULTS.get(key, ""))

    @property
    def subvolume(self) -> str | None:
        sub = self.values.get("SUBVOLUME")
        return sub.rstrip("/") or "/" if sub is not None else None


def read_configs(folder: str) -> list[Config]:
    try:
        st = os.lstat(folder)
    except OSError:
        raise InputError(f"{shown(folder)}: no such folder") from None
    if not stat.S_ISDIR(st.st_mode):
        raise InputError(f"{shown(folder)}: not a folder (a symbolic link?)")
    try:
        names = sorted(os.listdir(folder))
    except OSError as e:
        raise InputError(f"{shown(folder)}: cannot list ({type(e).__name__})") from None
    if len(names) > MAX_CONFIGS:
        raise InputError(f"{shown(folder)}: more than {MAX_CONFIGS} entries")
    configs = []
    for name in names:
        path = os.path.join(folder, name)
        if not stat.S_ISREG(os.lstat(path).st_mode):
            continue  # folders, links and devices are not configs
        if not NAME_RE.match(name):
            raise InputError(f"{shown(path)}: not a snapper config name")
        configs.append(
            Config(name, parse_config(decode(read_regular(path, MAX_CONFIG_BYTES), path), path))
        )
    return configs


# --- listing -----------------------------------------------------------------------------


@dataclass
class Row:
    config: str | None
    number: int
    kind: str
    pre: int | None
    description: str
    userdata: str


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit() and len(value.strip()) < 12:
        return int(value.strip())
    return None


def parse_json_list(text: str, path: str) -> list[Row]:
    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        seen: set[str] = set()
        for key, _ in items:
            if key in seen:
                raise InputError(f"{shown(path)}: key {shown(key, 40)} is given twice")
            seen.add(key)
        return dict(items)

    def constant(name: str) -> object:
        raise InputError(f"{shown(path)}: {name} is not allowed")

    try:
        obj = json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except InputError:
        raise
    except RecursionError:
        raise InputError(f"{shown(path)}: nested too deeply") from None
    except ValueError as e:
        raise InputError(f"{shown(path)}: not valid JSON ({shown(str(e), 80)})") from None
    depth, stack = 0, [(obj, 1)]
    while stack:
        node, d = stack.pop()
        depth = max(depth, d)
        if depth > MAX_JSON_DEPTH:
            raise InputError(f"{shown(path)}: nested deeper than {MAX_JSON_DEPTH}")
        if isinstance(node, dict):
            stack.extend((v, d + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, d + 1) for v in node)
    if not isinstance(obj, dict):
        raise InputError(f"{shown(path)}: the JSON listing is not an object")
    rows: list[Row] = []
    for config, items in obj.items():
        if not isinstance(items, list):
            raise InputError(f"{shown(path)}: {shown(config, 40)} is not a list")
        for item in items:
            if not isinstance(item, dict):
                raise InputError(f"{shown(path)}: a snapshot entry is not an object")
            number = _int(item.get("number"))
            if number is None:
                raise InputError(f"{shown(path)}: a snapshot has no number")
            userdata = item.get("userdata")
            if isinstance(userdata, dict):
                ud = " ".join(f"{k}={v}" for k, v in userdata.items() if isinstance(k, str))
            else:
                ud = userdata if isinstance(userdata, str) else ""
            desc = item.get("description")
            rows.append(
                Row(
                    config=config,
                    number=number,
                    kind=str(item.get("type", "")),
                    pre=_int(item.get("pre-number")),
                    description=desc if isinstance(desc, str) else "",
                    userdata=ud,
                )
            )
            if len(rows) > MAX_ROWS:
                raise InputError(f"{shown(path)}: more than {MAX_ROWS} snapshots")
    return rows


def parse_text_list(text: str, path: str) -> list[Row]:
    """The table of ``snapper list``; the columns come from the header."""
    lines = text.split("\n")
    rows: list[Row] = []
    columns: list[str] | None = None
    config: str | None = None
    for number, line in enumerate(lines, 1):
        if len(line) > MAX_LINE:
            raise InputError(f"{shown(path)}: line {number}: longer than {MAX_LINE} characters")
        if not line.strip():
            continue
        head = re.match(r"^\s*(?:Config|config)\s*:\s*(\S+)\s*$", line)
        if head:
            config = head.group(1)
            columns = None
            continue
        if "|" not in line:
            continue
        cells = [c.strip() for c in line.split("|")]
        if columns is None:
            lowered = [c.lower() for c in cells]
            if "type" in lowered and any(c in ("#", "number") for c in lowered):
                columns = lowered
            continue

        def cell(*names: str, cols: list[str] = columns, row: list[str] = cells) -> str:
            for n in names:
                if n in cols:
                    i = cols.index(n)
                    if i < len(row):
                        return row[i]
            return ""

        num = _int(cell("#", "number"))
        if num is None:
            raise InputError(f"{shown(path)}: line {number}: the snapshot number is not a number")
        rows.append(
            Row(
                config=config,
                number=num,
                kind=cell("type").lower(),
                pre=_int(cell("pre #", "pre")),
                description=cell("description"),
                userdata=cell("userdata"),
            )
        )
        if len(rows) > MAX_ROWS:
            raise InputError(f"{shown(path)}: more than {MAX_ROWS} snapshots")
    if columns is None and not rows:
        raise InputError(f"{shown(path)}: not a snapper listing (no header with # and Type)")
    return rows


def read_list(path: str) -> list[Row]:
    text = decode(read_regular(path, MAX_LIST_BYTES), path)
    if text.lstrip().startswith(("{", "[")):
        return parse_json_list(text, path)
    return parse_text_list(text, path)


# --- checks ------------------------------------------------------------------------------


@dataclass
class Finding:
    level: str  # "fail", "unknown", "note"
    check: str
    text: str


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    configs: list[str] = field(default_factory=list)

    def add(self, level: str, check: str, text: str) -> None:
        self.findings.append(Finding(level, check, text))

    def verdict(self) -> str:
        levels = {f.level for f in self.findings}
        if "fail" in levels:
            return "no"
        if "unknown" in levels:
            return "unknown"
        return "yes"


def is_home(config: Config) -> bool:
    sub = config.subvolume
    if config.name.startswith("mitos-"):
        return True
    return sub is not None and (sub == "/home" or sub.startswith("/home/"))


def seconds(value: str) -> int | None:
    v = value.strip()
    if not v.isdigit() or len(v) > 12:
        return None
    return int(v)


def share(value: str) -> float | None:
    try:
        f = float(value.strip())
    except ValueError:
        return None
    if not math.isfinite(f) or not 0.0 < f <= 1.0:
        return None
    return f


def yes(value: str) -> bool | None:
    v = value.strip().lower()
    if v in ("yes", "true", "1"):
        return True
    if v in ("no", "false", "0"):
        return False
    return None


def hidden_text(text: str) -> str:
    return "(hidden: names secrets)" if SECRET_WORDS.search(text) else shown(text)


def is_before(row: Row) -> bool:
    d = row.description.strip().lower()
    return row.kind == "pre" and (
        d.startswith("mitos: before") or re.search(r"(^|\s)mitos=", row.userdata) is not None
    )


def is_after(row: Row) -> bool:
    d = row.description.strip().lower()
    return row.kind == "post" and (
        d.startswith("mitos: after") or re.search(r"(^|\s)mitos=", row.userdata) is not None
    )


def check(
    configs: list[Config],
    rows: list[Row] | None,
    hours: float,
    home_subvolume: str,
) -> Report:
    rep = Report(configs=[c.name for c in configs])
    need = int(hours * 3600)
    homes = [c for c in configs if is_home(c)]

    # /home
    if homes:
        rep.add("note", "home", f"snapshots of homes: {', '.join(shown(c.name) for c in homes)}")
    elif home_subvolume == "no" and any(c.name == "root" or c.subvolume == "/" for c in configs):
        rep.add("note", "home", "/home is not a separate subvolume; the root snapshots include it")
        homes = [c for c in configs if c.name == "root" or c.subvolume == "/"]
    elif any(c.subvolume is None for c in configs):
        rep.add(
            "unknown",
            "home",
            "a config has no SUBVOLUME; cannot tell whether homes are snapshotted",
        )
    else:
        rep.add("fail", "home", "no snapper config takes snapshots of /home or a home below it")

    for c in homes:
        name = shown(c.name)
        # retention
        for cleanup, age in (
            ("NUMBER_CLEANUP", "NUMBER_MIN_AGE"),
            ("TIMELINE_CLEANUP", "TIMELINE_MIN_AGE"),
        ):
            on = yes(c.get(cleanup))
            if on is None:
                rep.add(
                    "unknown",
                    "retention",
                    f"{name}: {cleanup}={shown(c.get(cleanup), 40)} is not yes or no",
                )
                continue
            if not on:
                continue
            secs = seconds(c.get(age))
            if secs is None:
                rep.add(
                    "unknown",
                    "retention",
                    f"{name}: {age}={shown(c.get(age), 40)} is not a number of seconds",
                )
            elif secs < need:
                rep.add(
                    "fail",
                    "retention",
                    f"{name}: {cleanup} is on and {age}={secs} s, less than {need} s ({hours:g} h)",
                )
        empty = yes(c.get("EMPTY_PRE_POST_CLEANUP"))
        if empty:
            secs = seconds(c.get("EMPTY_PRE_POST_MIN_AGE"))
            if secs is not None and secs < need:
                rep.add(
                    "note",
                    "retention",
                    f"{name}: empty pre/post pairs (nothing changed) are removed after {secs} s",
                )
        limit = c.get("NUMBER_LIMIT").strip()
        if not re.fullmatch(r"\d+(-\d+)?", limit):
            rep.add(
                "unknown",
                "retention",
                f"{name}: NUMBER_LIMIT={shown(limit, 40)} is not a number or a range",
            )
        elif yes(c.get("NUMBER_CLEANUP")) and int(limit.split("-")[-1]) < 1:
            rep.add(
                "fail", "retention", f"{name}: NUMBER_LIMIT={limit} keeps no numbered snapshots"
            )
        for key in sorted(k for k in c.values if k.startswith("TIMELINE_LIMIT_")):
            if not c.values[key].strip().isdigit():
                rep.add(
                    "unknown",
                    "retention",
                    f"{name}: {key}={shown(c.values[key], 40)} is not a number",
                )

        # space
        for key in ("SPACE_LIMIT", "FREE_LIMIT"):
            if share(c.get(key)) is None:
                rep.add(
                    "fail",
                    "space",
                    f"{name}: {key}={shown(c.get(key), 40)} is not a share above 0 and up to 1",
                )
        qgroup = c.get("QGROUP").strip()
        if qgroup and not re.fullmatch(r"\d+/\d+", qgroup):
            rep.add(
                "fail", "space", f"{name}: QGROUP={shown(qgroup, 40)} is not a qgroup name like 1/5"
            )

        # secrets
        sub = c.subvolume or ""
        if SECRET_WORDS.search(sub):
            rep.add(
                "fail",
                "secrets",
                f"{name}: the subvolume {shown(sub)} holds secrets and is snapshotted",
            )

    for c in configs:
        if c not in homes and SECRET_WORDS.search(c.subvolume or ""):
            rep.add(
                "fail",
                "secrets",
                f"{shown(c.name)}: the subvolume {shown(c.subvolume)} holds secrets",
            )

    # before/after pairs
    if rows is None:
        rep.add(
            "unknown",
            "pairs",
            "no snapshot listing given (--list); cannot tell whether pairs are made",
        )
    else:
        names = {c.name for c in homes}
        mine = [r for r in rows if r.config is None or r.config in names or not names]
        leaked = [
            r for r in rows if SECRET_WORDS.search(r.description) or SECRET_WORDS.search(r.userdata)
        ]
        if leaked:
            rep.add(
                "fail",
                "secrets",
                f"{len(leaked)} snapshot descriptions or userdata name secrets (hidden here)",
            )
        befores = {r.number: r for r in mine if is_before(r)}
        afters = [r for r in mine if is_after(r)]
        paired = [a for a in afters if a.pre is not None and a.pre in befores]
        if not befores and not afters:
            rep.add("fail", "pairs", "the listing has no before/after snapshots of Gloxi actions")
        elif not paired:
            rep.add(
                "fail",
                "pairs",
                f"{len(befores)} before and {len(afters)} after snapshots, but no complete pair",
            )
        else:
            lonely = len(befores) - len({a.pre for a in paired})
            rep.add("note", "pairs", f"{len(paired)} complete before/after pairs of Gloxi actions")
            if lonely > 0:
                rep.add("note", "pairs", f"{lonely} before snapshots without an after snapshot")
    return rep


# --- output ------------------------------------------------------------------------------


def render(rep: Report, hours: float, as_json: bool) -> str:
    verdict = rep.verdict()
    if as_json:
        doc = {
            "format": "vilna-snapshot-policy/1",
            "verdict": verdict,
            "hours": hours,
            "configs": rep.configs,
            "findings": [
                {"level": f.level, "check": f.check, "text": f.text} for f in rep.findings
            ],
        }
        return json.dumps(doc, ensure_ascii=True, indent=2) + "\n"
    words = {
        "yes": "yes",
        "no": "no",
        "unknown": "unknown",
    }
    lines = [f"Enough for undo within {hours:g} h: {words[verdict]}", ""]
    for f in rep.findings:
        lines.append(f"{f.level:7} {f.check:9} {f.text}")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="check_snapshot_policy.py",
        description=(
            "Check the snapper snapshot policy. Switched off unless VILNA_SNAPSHOT_POLICY=1."
        ),
    )
    p.add_argument("command", nargs="?", help="check")
    p.add_argument(
        "paths", nargs="*", help="a folder of configs, or files (a folder, then a listing)"
    )
    p.add_argument("--configs", help="folder with snapper configs (a copy of /etc/snapper/configs)")
    p.add_argument("--list", dest="listing", help="saved output of snapper list (text or JSON)")
    p.add_argument("--hours", type=float, default=24.0, help="N hours, 24 by default")
    p.add_argument(
        "--home-subvolume",
        choices=("yes", "no", "unknown"),
        default="unknown",
        help="whether /home is a subvolume of its own",
    )
    p.add_argument("--json", action="store_true", help="JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    if not enabled():
        print(f"{DOMAIN}: switched off. Set {ENV_FLAG}=1 to use it.", file=sys.stderr)
        return 2
    try:
        if args.command != "check":
            raise InputError("the command is: check")
        folder, listing = args.configs, args.listing
        for path in args.paths:
            if folder is None and os.path.isdir(path) and not os.path.islink(path):
                folder = path
            elif listing is None:
                listing = path
            else:
                raise InputError("too many paths")
        if folder is None:
            raise InputError("give the folder of the snapper configs (--configs DIR)")
        if not (math.isfinite(args.hours) and 0 < args.hours <= 24 * 366):
            raise InputError("--hours must be above 0 and at most 8784")
        configs = read_configs(folder)
        rows = read_list(listing) if listing is not None else None
        if not configs:
            print(f"{DOMAIN}: {shown(folder)}: no snapper configs", file=sys.stderr)
            return 2
        rep = check(configs, rows, args.hours, args.home_subvolume)
    except InputError as err:
        print(f"{DOMAIN}: {err}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError) as err:
        print(f"{DOMAIN}: cannot check ({type(err).__name__})", file=sys.stderr)
        return 2
    sys.stdout.write(render(rep, args.hours, args.json))
    return {"yes": 0, "no": 1, "unknown": 2}[rep.verdict()]


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
