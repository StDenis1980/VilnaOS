#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the picks and the showcase of the Vilna store together (ADR 0012, ADR 0037).

The two package builders already check their own files:
``build_picks.py check`` (picks.toml: reverse-DNS ids, no id twice, at most 12
non-default apps per section, no non-free licence in the picks) and
``build_store.py check`` (sections, banners, hidden apps, the store's texts).
This check runs both of them on the same files (it imports their rules, it does
not copy them) and adds the rules that need all the files at once:

* every licence is an SPDX expression of known SPDX ids, or «proprietary»;
  an old SPDX id (``GPL-3.0`` instead of ``GPL-3.0-only``) is a warning,
  an error with ``--strict``;
* every app on a banner has a known licence: from picks.toml, from the
  metainfo of a Vilna wrapper (``thirdparty/*/<id>.metainfo.xml``) or, for a
  closed program, the «nonfree» trust mark of texts.toml;
* a non-free program (Steam and the like) is only on an ``editorial`` slot
  and only with the «nonfree» mark («Невільна програма», ADR 0037 point 5);
  never in the picks, never on a ``vilna-pick`` or ``sponsored`` slot;
* no id with letters outside ASCII (a Cyrillic «е» in «Office» only looks
  like the real id), no two ids that differ only in case, no id longer
  than 255 characters;
* no more apps doing the same job in one section than allowed
  (``tools/store_picks_jobs.toml``);
* every app has a description: the Ukrainian ``why`` of picks.toml, and an
  app on a banner a text of texts.toml (hook and reasons in uk and en).

Nothing here uses the network. Exit codes: 0 when all is well (warnings may
be printed), 1 when a rule is broken or a file cannot be read, 2 for a bad call.

Run: python3 tools/check_store_picks.py [--strict]
"""

from __future__ import annotations

import argparse
import gettext
import importlib.util
import os
import re
import stat
import sys
import tomllib
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True  # never write __pycache__ into the package folders

ROOT = Path(__file__).resolve().parent.parent
PICKS = ROOT / "obs" / "packages" / "vilna-software-picks" / "picks.toml"
STORE = ROOT / "obs" / "packages" / "vilna-store-content"
# The rules of the builders always come from this repository, whatever files are checked.
PICKS_BUILDER = ROOT / "obs" / "packages" / "vilna-software-picks" / "build_picks.py"
STORE_BUILDER = STORE / "build_store.py"
JOBS = ROOT / "tools" / "store_picks_jobs.toml"
THIRDPARTY = ROOT / "thirdparty"

MAX_BYTES = 2 * 1024 * 1024  # the real files are tens of kilobytes
MAX_ID = 255  # Flatpak refuses longer application ids
DEFAULT_SAME_JOB = 2
SHOWN = 80  # characters of a value from the files quoted in a message
SHOWN_LINE = 300  # characters of a whole message of a package builder

APP_ID = re.compile(r"^[A-Za-z_][\w-]*(\.[A-Za-z_][\w-]*){2,}$", re.ASCII)
JOB_ID = re.compile(r"^[a-z][a-z0-9-]*$")
CYRILLIC = re.compile(r"[\u0400-\u04FF]")
PROJECT_LICENSE = re.compile(r"<project_license>([^<]{1,500})</project_license>")

PROPRIETARY = frozenset({"proprietary", "LicenseRef-proprietary"})

# SPDX license ids (https://spdx.org/licenses/) that free and common programs
# use. Not the whole list: an id missing here is reported, and it is added to
# this set once someone checks it on spdx.org.
SPDX_IDS = frozenset(
    {
        "0BSD",
        "AFL-3.0",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "Apache-1.1",
        "Apache-2.0",
        "APSL-2.0",
        "Artistic-1.0",
        "Artistic-2.0",
        "BlueOak-1.0.0",
        "BSD-1-Clause",
        "BSD-2-Clause",
        "BSD-2-Clause-Patent",
        "BSD-3-Clause",
        "BSD-3-Clause-Clear",
        "BSD-4-Clause",
        "BSL-1.0",
        "CC-BY-3.0",
        "CC-BY-4.0",
        "CC-BY-SA-3.0",
        "CC-BY-SA-4.0",
        "CC0-1.0",
        "CDDL-1.0",
        "CECILL-2.1",
        "CECILL-B",
        "CECILL-C",
        "EPL-1.0",
        "EPL-2.0",
        "EUPL-1.1",
        "EUPL-1.2",
        "FSFAP",
        "FTL",
        "GFDL-1.3-only",
        "GFDL-1.3-or-later",
        "GPL-1.0-or-later",
        "GPL-2.0-only",
        "GPL-2.0-or-later",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "HPND",
        "IJG",
        "ISC",
        "LGPL-2.0-only",
        "LGPL-2.0-or-later",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "LPPL-1.3c",
        "MIT",
        "MIT-0",
        "MPL-1.1",
        "MPL-2.0",
        "MS-PL",
        "MS-RL",
        "MulanPSL-2.0",
        "NCSA",
        "ODbL-1.0",
        "OFL-1.1",
        "OpenSSL",
        "OSL-3.0",
        "PHP-3.01",
        "PostgreSQL",
        "PSF-2.0",
        "Python-2.0",
        "Ruby",
        "SGI-B-2.0",
        "Sleepycat",
        "Unicode-3.0",
        "Unicode-DFS-2016",
        "Unlicense",
        "UPL-1.0",
        "Vim",
        "W3C",
        "WTFPL",
        "X11",
        "Zlib",
        "ZPL-2.1",
    }
)
# Old SPDX ids: still on the list, marked deprecated. Which new id is meant
# ("-only" or "-or-later") only the authors of the program can say.
SPDX_DEPRECATED = {
    "AGPL-3.0": "AGPL-3.0-only or AGPL-3.0-or-later",
    "GPL-2.0": "GPL-2.0-only or GPL-2.0-or-later",
    "GPL-2.0+": "GPL-2.0-or-later",
    "GPL-3.0": "GPL-3.0-only or GPL-3.0-or-later",
    "GPL-3.0+": "GPL-3.0-or-later",
    "LGPL-2.0": "LGPL-2.0-only or LGPL-2.0-or-later",
    "LGPL-2.1": "LGPL-2.1-only or LGPL-2.1-or-later",
    "LGPL-2.1+": "LGPL-2.1-or-later",
    "LGPL-3.0": "LGPL-3.0-only or LGPL-3.0-or-later",
    "LGPL-3.0+": "LGPL-3.0-or-later",
    "GFDL-1.3": "GFDL-1.3-only or GFDL-1.3-or-later",
}
SPDX_EXCEPTIONS = frozenset(
    {
        "Autoconf-exception-3.0",
        "Bison-exception-2.2",
        "Classpath-exception-2.0",
        "Font-exception-2.0",
        "GCC-exception-3.1",
        "LLVM-exception",
        "OpenSSL-exception",
        "Qt-GPL-exception-1.0",
        "Qt-LGPL-exception-1.1",
        "WxWindows-exception-3.1",
    }
)
SPDX_TOKEN = re.compile(r"\(|\)|[A-Za-z0-9.+-]+")

# Closed programs on Flathub that people look for in a store. Not complete: it
# only catches a well-known closed program that came in without the mark.
KNOWN_NONFREE = frozenset(
    {
        "com.valvesoftware.Steam",
        "com.discordapp.Discord",
        "com.spotify.Client",
        "com.slack.Slack",
        "us.zoom.Zoom",
        "com.google.Chrome",
        "com.microsoft.Edge",
        "com.skype.Client",
        "com.visualstudio.code",
        "com.dropbox.Client",
        "com.anydesk.Anydesk",
        "com.wps.Office",
    }
)

JOB_FIELDS = {"id", "title", "max", "why", "apps"}


def _(text: str) -> str:
    return gettext.dgettext("vilna-store-tools", text)


class Unreadable(Exception):
    """A file that cannot be used; the message says why."""


def show(value: object, limit: int = SHOWN) -> str:
    """A value from the files, safe to print: quoted, no control or bidi characters, short."""
    text = value if isinstance(value, str) else repr(value)
    out = []
    for ch in text[: limit + 1]:
        cat = unicodedata.category(ch)
        if ch in ("\\", '"'):
            out.append("\\" + ch)
        elif cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    shown = "".join(out[:limit]) + "…" if len(text) > limit else "".join(out)
    return f'"{shown}"'


def read_text(path: Path) -> str:
    """The text of a small regular file; never follows a symbolic link."""
    try:
        if path.is_symlink():
            raise Unreadable(
                _("{file}: is a symbolic link; the check reads only real files").format(
                    file=path.name
                )
            )
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise Unreadable(_("{file}: not found").format(file=path)) from None
    except OSError as err:
        raise Unreadable(
            _("{file}: cannot be opened ({why})").format(file=path.name, why=err.strerror)
        ) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Unreadable(_("{file}: not a regular file").format(file=path.name))
        if info.st_size > MAX_BYTES:
            raise Unreadable(
                _("{file}: {size} bytes; a store file over {limit} bytes is not a real one").format(
                    file=path.name, size=info.st_size, limit=MAX_BYTES
                )
            )
        data = os.read(fd, MAX_BYTES + 1)
    finally:
        os.close(fd)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise Unreadable(
            _("{file}: not UTF-8 text (byte {at})").format(file=path.name, at=err.start)
        ) from None


def read_toml(path: Path) -> dict:
    text = read_text(path)
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise Unreadable(
            _("{file}: not valid TOML: {why}").format(file=path.name, why=show(str(err)))
        ) from None


def load_builder(path: Path, name: str) -> object:
    """Import a package builder by its path, so its rules are used, not copied."""
    read_text(path)  # the same refusals as for the data files
    spec = importlib.util.spec_from_file_location(f"_store_picks_{name}", path)
    if spec is None or spec.loader is None:
        raise Unreadable(_("{file}: cannot be imported").format(file=path.name))
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as err:  # noqa: BLE001 - a broken builder is reported, not a traceback
        raise Unreadable(
            _("{file}: cannot be imported ({why})").format(
                file=path.name, why=show(type(err).__name__)
            )
        ) from None
    return module


# --- licences ------------------------------------------------------------------------------


def licence_problem(expr: object) -> tuple[str | None, list[str]]:
    """(error, old ids) for one licence; error is None when the expression is good."""
    if not isinstance(expr, str) or not expr.strip():
        return _("the licence is empty"), []
    if expr.strip() in PROPRIETARY:
        return None, []
    tokens = SPDX_TOKEN.findall(expr)
    if "".join(tokens) != re.sub(r"\s+", "", expr):
        return _("the licence {value} has characters an SPDX expression does not").format(
            value=show(expr)
        ), []
    old: list[str] = []
    depth = 0
    want_id = True  # an id or "(" comes next, else an operator or ")"
    after_with = False
    for tok in tokens:
        if want_id:
            if tok == "(":
                depth += 1
                continue
            if after_with:
                if tok not in SPDX_EXCEPTIONS:
                    return _("{value} is not a known SPDX exception").format(value=show(tok)), old
                after_with = False
            elif tok in SPDX_DEPRECATED:
                old.append(tok)
            elif tok.startswith("LicenseRef-"):
                return _("{value}: only «LicenseRef-proprietary» is accepted").format(
                    value=show(tok)
                ), old
            elif tok not in SPDX_IDS and not (tok.endswith("+") and tok[:-1] in SPDX_IDS):
                return _("{value} is not an SPDX licence id (https://spdx.org/licenses/)").format(
                    value=show(tok)
                ), old
            want_id = False
        elif tok == ")":
            depth -= 1
            if depth < 0:
                return _("the licence {value} has an unmatched «)»").format(value=show(expr)), old
        elif tok in ("AND", "OR", "WITH"):
            after_with = tok == "WITH"
            want_id = True
        else:
            return _("the licence {value} needs AND, OR or WITH between ids").format(
                value=show(expr)
            ), old
    if want_id or depth != 0:
        return _("the licence {value} is not a whole SPDX expression").format(value=show(expr)), old
    return None, old


def metainfo_licence(thirdparty: Path, app_id: str) -> str | None:
    """The project_license of a Vilna wrapper in thirdparty/, if there is one."""
    try:
        folders = sorted(p for p in thirdparty.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return None
    for folder in folders:
        path = folder / f"{app_id}.metainfo.xml"
        if path.is_file():
            try:
                found = PROJECT_LICENSE.search(read_text(path))
            except Unreadable:
                return None
            return found.group(1).strip() if found else None
    return None


# --- the rules -----------------------------------------------------------------------------


def as_list(value: object) -> list:
    return value if isinstance(value, list) else []


def tables(value: object) -> list[dict]:
    return [v for v in as_list(value) if isinstance(v, dict)]


def check_ids(picks: dict, texts: dict, showcase: dict, hidden: dict) -> list[str]:
    errors: list[str] = []
    seen: dict[str, str] = {}
    for where, items, key in (
        ("picks.toml", tables(picks.get("app")), "id"),
        ("texts.toml", tables(texts.get("app")), "id"),
        ("showcase.toml", tables(showcase.get("slot")), "app"),
        ("hidden.toml", tables(hidden.get("app")), "id"),
    ):
        for item in items:
            app_id = item.get(key)
            if not isinstance(app_id, str):
                continue
            if not app_id.isascii():
                errors.append(
                    _(
                        "{file}: the id {id} has letters outside ASCII; a Flatpak id is "
                        "A-Z, a-z, 0-9, _ and - only, so this one only looks like a real id"
                    ).format(file=where, id=show(app_id))
                )
            if len(app_id) > MAX_ID:
                errors.append(
                    _(
                        "{file}: the id {id} is longer than {n} characters, which Flatpak refuses"
                    ).format(file=where, id=show(app_id), n=MAX_ID)
                )
            other = seen.setdefault(app_id.casefold(), app_id)
            if other != app_id:
                errors.append(
                    _("{file}: {id} and {other} differ only in case; Flatpak ids are exact").format(
                        file=where, id=show(app_id), other=show(other)
                    )
                )
    return errors


def check_licences(picks: dict, strict: bool) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    for app in tables(picks.get("app")):
        app_id = show(app.get("id", "?"))
        error, old = licence_problem(app.get("license"))
        if error:
            errors.append(_("picks.toml: {id}: {why}").format(id=app_id, why=error))
        for tok in old:
            msg = _(
                "picks.toml: {id}: {old} is an old SPDX id; write {new}, as the authors mean it"
            ).format(id=app_id, old=tok, new=SPDX_DEPRECATED[tok])
            (errors if strict else warnings).append(msg)
    return errors, warnings


def banner_apps(showcase: dict) -> list[tuple[str, str, str]]:
    """(app, kind, page) of every slot with a string app."""
    return [
        (s["app"], str(s.get("kind", "")), str(s.get("page", "")))
        for s in tables(showcase.get("slot"))
        if isinstance(s.get("app"), str)
    ]


def check_nonfree(picks: dict, texts: dict, showcase: dict, thirdparty: Path) -> list[str]:
    errors: list[str] = []
    licences = {
        a["id"]: a.get("license") for a in tables(picks.get("app")) if isinstance(a.get("id"), str)
    }
    trust = {
        t["id"]: [m for m in as_list(t.get("trust")) if isinstance(m, str)]
        for t in tables(texts.get("app"))
        if isinstance(t.get("id"), str)
    }
    for app_id in licences:  # a «nonfree» mark on a pick is a rule of build_store.py
        if app_id in KNOWN_NONFREE:
            errors.append(
                _(
                    "picks.toml: {id} is a closed program; the picks take only free ones (ADR 0012)"
                ).format(id=show(app_id))
            )
    slots = banner_apps(showcase)
    for app_id in sorted({a for a, _k, _p in slots} - set(licences)):
        marked = "nonfree" in trust.get(app_id, [])
        licence = metainfo_licence(thirdparty, app_id)
        closed = app_id in KNOWN_NONFREE or (licence is not None and licence in PROPRIETARY)
        if licence is not None:
            error, _old = licence_problem(licence)
            if error:
                errors.append(_("{id}: metainfo licence: {why}").format(id=show(app_id), why=error))
            elif marked and licence not in PROPRIETARY:
                errors.append(
                    _("texts.toml: {id} is marked «nonfree» but its metainfo says {lic}").format(
                        id=show(app_id), lic=show(licence)
                    )
                )
        elif not marked and not closed:
            errors.append(
                _(
                    "showcase.toml: the licence of {id} is unknown: add it to picks.toml, "
                    "give its wrapper a metainfo in thirdparty/, "
                    "or mark it «nonfree» in texts.toml"
                ).format(id=show(app_id))
            )
        if closed and not marked:
            errors.append(
                _(
                    "texts.toml: {id} is a closed program and needs the «nonfree» mark "
                    "(«Невільна програма», ADR 0037 point 5)"
                ).format(id=show(app_id))
            )
        if closed or marked:
            for slot_app, kind, page in slots:
                if slot_app == app_id and kind != "editorial":
                    errors.append(
                        _(
                            "showcase.toml: {id} on {page} is a {kind} slot; a non-free program "
                            "is only an editorial choice (ADR 0037 point 5)"
                        ).format(id=show(app_id), page=show(page), kind=show(kind))
                    )
    return errors


def check_descriptions(picks: dict, texts: dict, showcase: dict) -> list[str]:
    errors: list[str] = []
    for app in tables(picks.get("app")):
        why = app.get("why")
        if isinstance(why, str) and why.strip() and not CYRILLIC.search(why):
            errors.append(
                _("picks.toml: {id}: why must be in Ukrainian; it reads {why}").format(
                    id=show(app.get("id", "?")), why=show(why)
                )
            )
    with_text = {t.get("id") for t in tables(texts.get("app")) if isinstance(t.get("id"), str)}
    for app_id in sorted({a for a, _k, _p in banner_apps(showcase)} - with_text):
        errors.append(
            _(
                "showcase.toml: {id} is on a banner but has no text in texts.toml "
                "(hook and reasons, uk and en)"
            ).format(id=show(app_id))
        )
    return errors


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def check_jobs(jobs: dict, picks: dict) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    default = jobs.get("default_max", DEFAULT_SAME_JOB)
    if not _whole(default):
        errors.append(_("store_picks_jobs.toml: default_max must be a whole number from 1"))
        default = DEFAULT_SAME_JOB
    for key in sorted(set(jobs) - {"default_max", "job"}):
        errors.append(_("store_picks_jobs.toml: unknown field {key}").format(key=show(key)))
    category = {
        a["id"]: a.get("category") for a in tables(picks.get("app")) if isinstance(a.get("id"), str)
    }
    seen: set[str] = set()
    for n, job in enumerate(as_list(jobs.get("job")), 1):
        if not isinstance(job, dict):
            errors.append(_("store_picks_jobs.toml: job {n} is not a table").format(n=n))
            continue
        jid = job.get("id")
        where = _("store_picks_jobs.toml: job {n} ({id})").format(n=n, id=show(jid))
        if not isinstance(jid, str) or not JOB_ID.match(jid):
            errors.append(_("{where}: bad id").format(where=where))
        elif jid in seen:
            errors.append(_("{where}: listed twice").format(where=where))
        else:
            seen.add(jid)
        for key in sorted(set(job) - JOB_FIELDS):
            errors.append(_("{where}: unknown field {key}").format(where=where, key=show(key)))
        limit = job.get("max", default)
        if not _whole(limit):
            errors.append(_("{where}: max must be a whole number from 1").format(where=where))
            continue
        apps = job.get("apps")
        if not isinstance(apps, list) or not all(
            isinstance(a, str) and APP_ID.match(a) for a in apps
        ):
            errors.append(_("{where}: apps must be a list of application ids").format(where=where))
            continue
        by_category: dict[str, list[str]] = {}
        for app_id in apps:
            if app_id not in category:
                warnings.append(
                    _("{where}: {id} is not in picks.toml; remove it if it was dropped").format(
                        where=where, id=show(app_id)
                    )
                )
                continue
            by_category.setdefault(str(category[app_id]), []).append(app_id)
        for cat, members in sorted(by_category.items()):
            if len(members) > limit:
                errors.append(
                    _(
                        "picks.toml: section {cat} has {n} apps for the same job ({job}), "
                        "{limit} allowed: {apps}"
                    ).format(
                        cat=show(cat),
                        n=len(members),
                        job=show(job.get("title", jid)),
                        limit=limit,
                        apps=", ".join(members),
                    )
                )
    return errors, warnings


def run_builders(data: dict) -> list[str]:
    """The rules the package builders already have, on the same files."""
    build_picks = load_builder(PICKS_BUILDER, "build_picks")
    build_store = load_builder(STORE_BUILDER, "build_store")
    errors: list[str] = []
    try:
        errors += [f"picks.toml: {p}" for p in build_picks.validate(data["picks"])]
        picked = build_store.picked_apps(data["picks"])
        sections_errors = build_store.validate_sections(data["sections"])
        errors += sections_errors
        if not sections_errors:
            errors += build_store.validate_showcase(data["showcase"], data["sections"], picked)
        errors += build_store.validate_hidden(data["hidden"], data["showcase"], picked)
        errors += build_store.validate_texts(
            data["texts"], data["hidden"], build_store.pick_sources(data["picks"])
        )
    except (AttributeError, KeyError, TypeError, ValueError) as err:
        errors.append(
            _(
                "the files have a shape the package builders do not expect ({why}); "
                "run their own check"
            ).format(why=show(type(err).__name__))
        )
    return [show(e, SHOWN_LINE)[1:-1] for e in errors]


def check(
    picks_path: Path, store: Path, jobs_path: Path, thirdparty: Path, strict: bool
) -> tuple[list[str], list[str]]:
    data = {
        "picks": read_toml(picks_path),
        "sections": read_toml(store / "sections.toml"),
        "showcase": read_toml(store / "showcase.toml"),
        "hidden": read_toml(store / "hidden.toml"),
        "texts": read_toml(store / "texts.toml"),
    }
    jobs = read_toml(jobs_path)
    errors = run_builders(data)
    warnings: list[str] = []
    errors += check_ids(data["picks"], data["texts"], data["showcase"], data["hidden"])
    more, warn = check_licences(data["picks"], strict)
    errors += more
    warnings += warn
    errors += check_nonfree(data["picks"], data["texts"], data["showcase"], thirdparty)
    errors += check_descriptions(data["picks"], data["texts"], data["showcase"])
    more, warn = check_jobs(jobs, data["picks"])
    errors += more
    warnings += warn
    if strict:
        errors += warnings
        warnings = []
    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=_("Check the picks and the showcase of the Vilna store together.")
    )
    p.add_argument("--picks", type=Path, default=PICKS, help=_("picks.toml of the picks"))
    p.add_argument("--store", type=Path, default=STORE, help=_("the folder of vilna-store-content"))
    p.add_argument("--jobs", type=Path, default=JOBS, help=_("which apps do the same job"))
    p.add_argument(
        "--thirdparty", type=Path, default=THIRDPARTY, help=_("the Vilna wrappers with metainfo")
    )
    p.add_argument("--strict", action="store_true", help=_("warnings are errors too"))
    try:
        args = p.parse_args(argv)
    except SystemExit as err:
        return 0 if err.code == 0 else 2
    try:
        errors, warnings = check(args.picks, args.store, args.jobs, args.thirdparty, args.strict)
    except Unreadable as err:
        print(_("error: {why}").format(why=err), file=sys.stderr)
        print(_("store picks: the files cannot be checked"), file=sys.stderr)
        return 1
    for w in warnings:
        print(_("warning: {why}").format(why=w), file=sys.stderr)
    for e in errors:
        print(_("error: {why}").format(why=e), file=sys.stderr)
    print(
        _("store picks: {e} errors, {w} warnings").format(e=len(errors), w=len(warnings)),
        file=sys.stderr if errors else sys.stdout,
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
