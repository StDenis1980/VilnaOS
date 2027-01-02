#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that the design system v1.0 and the product code say the same values.

``docs/design/system/tokens.json`` lists the colours, radii and motion values
of Vilna. This compares them, both ways where a file defines a whole set, with
the files the programs ship, and compares the value tables of the design
system document with the tokens. Only files of the repository are read.

Run: python3 tools/check_design_tokens.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = "docs/design/system"
STYLE = "docs/design/style"
INSTALLER = "installer/src/vilna_installer/data/style"
EXTENSION = "shell-extension/vilna@stdenis1980.github.io"
SHELL = f"{EXTENSION}/stylesheet.css"
SITE = "site/public/assets/site.css"

# (file, selector, property, token): the property of that rule is the token.
RULES = [
    *((f"{STYLE}/vilna.css", sel, "border-radius", tok) for sel, tok in (
        (".vilna-risk", "radius.chip"),
        (".vilna-warning", "radius.control"),
        (".vilna-facts", "radius.control"),
        (".vilna-action-card", "radius.card"),
        (".vilna-consent-card", "radius.card"),
    )),
    (SHELL, ".vilna-gloxi-dock", "background-color", "color.shell.light.surface"),
    (SHELL, ".vilna-gloxi-dock", "color", "color.shell.light.text"),
    (SHELL, ".vilna-dark .vilna-gloxi-dock", "background-color", "color.shell.dark.surface"),
    (SHELL, ".vilna-dark .vilna-gloxi-dock", "color", "color.shell.dark.text"),
    (SHELL, ".vilna-gloxi-state", "color", "color.shell.light.muted"),
    (SHELL, ".vilna-dark .vilna-gloxi-state", "color", "color.shell.dark.muted"),
    (SHELL, ".vilna-dark .dash-label", "background-color", "color.shell.dark.surface_raised"),
    (SHELL, ".vilna-light #dashtodockContainer .app-grid-running-dot", "background-color",
     "color.shell.light.running_dot"),
    (SHELL, ".vilna-dark #dashtodockContainer .app-grid-running-dot", "background-color",
     "color.shell.dark.running_dot"),
    *((SHELL, f"{prefix}.vilna-gloxi-caption.where-{where}", "color",
       f"color.shell.{mode}.where_{where}")
      for mode, prefix in (("light", ""), ("dark", ".vilna-dark "))
      for where in ("local", "masked", "cloud")),
    (SHELL, ".vilna-light .vilna-face-rule", "background-color", "color.shell.light.face_accent"),
    (SHELL, ".vilna-face-rule", "background-color", "color.shell.dark.face_accent"),
    (SHELL, ".vilna-gloxi-field:focus", "border", "color.shell.focus"),
    *((SHELL, f".vilna-alert-{level}", "background-color", f"color.shell.alert_{level}")
      for level in ("yellow", "orange", "red")),
    *((SITE, ":root", f"--{name}", f"color.site.{name}") for name in (
        "text", "muted", "bg", "surface", "soft", "line", "link", "blue", "gold")),
    (SITE, ":root", "--radius", "radius.site"),
]


def without_comments(text: str) -> str:
    # An unclosed comment runs to the end, as in CSS; looking for its end
    # again from every later "/*" would be quadratic.
    return re.sub(r"/\*(?:.*?\*/|.*)", "", text, flags=re.S)


def css_rules(text: str):
    """(selectors, {property: value}) of a flat style sheet."""
    text = without_comments(text)
    # The look-behind starts a match only at the start or after a brace:
    # from every other position a text without braces would be quadratic.
    for selectors, body in re.findall(r"(?<![^{}])([^{}]+)\{([^{}]*)\}", text):
        # @define-color lines end up before the first selector.
        selectors = selectors.split(";")[-1]
        decls = {}
        for decl in body.split(";"):
            name, colon, value = decl.partition(":")
            if colon:
                decls[name.strip()] = value.strip()
        yield [" ".join(s.split()) for s in selectors.split(",")], decls


def defined_colours(text: str) -> dict[str, str]:
    text = without_comments(text)
    return dict(re.findall(r"@define-color\s+(\w+)\s+(#[0-9A-Fa-f]{6})\s*;", text))


def flatten(value, prefix=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from flatten(item, f"{prefix}.{key}" if prefix else key)
    else:
        yield prefix, value


def norm(value) -> str:
    return str(value).strip().lower()


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []

    def read(path: str) -> str:
        try:
            return (root / path).read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"{path}: cannot read ({exc.strerror})")
        except UnicodeDecodeError:
            errors.append(f"{path}: not UTF-8 text")
        return ""

    try:
        tokens = json.loads(read(f"{SYSTEM}/tokens.json"))
        flat = dict(flatten(tokens))
    except (ValueError, RecursionError) as exc:
        errors.append(f"{SYSTEM}/tokens.json: not JSON ({type(exc).__name__})")
        return errors

    def same(path: str, what: str, found, token: str) -> None:
        wanted = flat.get(token)
        if wanted is None:
            errors.append(f"{SYSTEM}/tokens.json: no token {token} (used by {path})")
        elif found is None:
            errors.append(f"{path}: {what} is missing, token {token} is {wanted}")
        elif norm(found) != norm(wanted):
            errors.append(f"{path}: {what} is {found}, token {token} is {wanted}")

    # Files that define a whole set of colours: every colour must be a token.
    for mode, path in (("light", f"{STYLE}/vilna.css"), ("dark", f"{STYLE}/vilna-dark.css")):
        found = defined_colours(read(path))
        group = f"color.window.{mode}."
        names = {k[len(group):] for k in flat if k.startswith(group)} | set(found)
        for name in sorted(names):
            same(path, name, found.get(name), group + name)
    # The installer's surfaces: the listed ones (the other names repeat them).
    for mode in ("light", "dark"):
        path = f"{INSTALLER}/installer-{mode}.css"
        found = defined_colours(read(path))
        group = f"color.installer.{mode}."
        for token in [k for k in flat if k.startswith(group)]:
            same(path, token[len(group):], found.get(token[len(group):]), token)

    sheets: dict[str, list] = {}
    for path, selector, prop, token in RULES:
        if path not in sheets:
            sheets[path] = list(css_rules(read(path)))
        found = None
        for selectors, decls in sheets[path]:
            if selector in selectors and prop in decls:
                found = decls[prop]
        if found is not None:
            if token.startswith("color."):
                colour = re.search(r"#[0-9A-Fa-f]{6}", found)
                found = colour.group(0) if colour else found
            else:
                found = found.removesuffix("px")
        same(path, f"{selector} {prop}", found, token)

    # Brand colours: the brief's table and the boot screen.
    brief = {c.upper() for c in re.findall(
        r"^\|[^|\n]*\|[^|\n]*\| `(#[0-9A-Fa-f]{6})`",
        read("docs/design/brief.md"), flags=re.M)}
    brand = {v.upper() for k, v in flat.items() if k.startswith("color.brand.")}
    if brief != brand:
        errors.append(f"docs/design/brief.md: the palette table and color.brand differ: "
                      f"{sorted(brief ^ brand)}")
    plymouth = read("image/plymouth/make_theme.py")
    for name in ("GOLD", "CREAM"):
        match = re.search(rf'^{name} = "(#[0-9A-Fa-f]{{6}})"', plymouth, flags=re.M)
        same("image/plymouth/make_theme.py", name, match and match.group(1),
             f"color.brand.{name.lower()}")

    # Motion: the designer's token file and the window motion of the extension.
    path = "docs/design/motion/tokens.json"
    try:
        motion = dict(flatten(json.loads(read(path))["motion"], "motion"))
    except (ValueError, KeyError, TypeError, RecursionError):
        errors.append(f"{path}: no \"motion\" object")
    else:
        for token in sorted({k for k in flat if k.startswith("motion.")} | set(motion)):
            same(path, token, motion.get(token), token)
    path = f"{EXTENSION}/lib/windowMotion.js"
    script = read(path)
    for const, token in (("MICRO", "micro"), ("PANEL", "panel"), ("DIALOG", "dialog"),
                         ("EXIT_FACTOR", "exit-factor"), ("REDUCED_FADE", "reduced.fade")):
        match = re.search(rf"^export const {const} = ([\d.]+);", script, flags=re.M)
        same(path, const, match and match.group(1), f"motion.{token}")

    path = f"{EXTENSION}/lib/widgetLook.js"
    match = re.search(r"^export const RADIUS = \{([^}]*)\};", read(path), flags=re.M)
    radii = dict(re.findall(r"(\w+): (\d+)", match.group(1))) if match else {}
    for name in ("square", "round", "extra"):
        same(path, f"RADIUS.{name}", radii.get(name), f"radius.widget.{name}")

    # The document's value tables: | `token` | `value` | ...; a "*" in the
    # token stands for light and dark, with one value column each.
    path = f"{SYSTEM}/README.md"
    for token, cells in re.findall(r"^\| `([\w.*-]+)` \|(.*)\|\s*$", read(path), flags=re.M):
        values = re.findall(r"`([^`]+)`", cells)
        names = [token.replace("*", m) for m in ("light", "dark")] if "*" in token else [token]
        for index, name in enumerate(names):
            same(path, f"the row of {token}", values[index] if index < len(values) else None, name)
    return errors


def main() -> int:
    errors = check()
    for error in errors:
        print(error)
    print(f"check_design_tokens: {len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
