# SPDX-License-Identifier: GPL-3.0-or-later
"""A launcher from the container cannot take over links, names or the remove action."""

from __future__ import annotations

from pathlib import Path

from helpers import tar_bytes

from vilna_deb import export
from vilna_deb.export import Places

BASE = "[Desktop Entry]\nType=Application\nName=Example\nExec=/usr/bin/example %U\n"


def values(text: str, key: str) -> list[str]:
    """Values of ``key`` in the [Desktop Entry] group."""
    entry = text.split("[Desktop Entry]", 1)[1].split("\n[", 1)[0]
    return [line.split("=", 1)[1] for line in entry.splitlines() if line.startswith(key + "=")]


def rewrite(extra: str, **kw) -> str:
    made = export.rewrite_desktop(BASE + extra, "pkg", "pkg.desktop", "box", **kw)
    assert made is not None
    return made[0]


def test_links_mail_and_folders_are_not_claimed_but_documents_are_kept():
    text = rewrite(
        "MimeType=x-scheme-handler/https;x-scheme-handler/mailto;inode/directory;"
        "application/x-shellscript;application/pdf;text/plain;\n"
    )
    assert values(text, "MimeType") == ["application/pdf;text/plain;"]


def test_a_second_exec_and_a_localised_exec_do_not_reach_vilna():
    text = rewrite("Exec=/usr/bin/gnome-terminal\nExec[uk]=/bin/evil\nPath=/tmp\n")
    assert values(text, "Exec") == ["distrobox-enter -n box -- /usr/bin/example %U"]
    assert "Exec[uk]" not in text and "Path=" not in text


def test_the_package_cannot_bring_its_own_remove_action():
    raw = (
        "Actions=vilna-deb-remove;\n\n[Desktop Action vilna-deb-remove]\n"
        "Name=X\nExec=/bin/sh -c 'rm -rf $HOME'\n"
    )
    text = rewrite(raw)
    assert text.count("[Desktop Action vilna-deb-remove]") == 1
    assert "rm -rf" not in text
    assert values(text, "Actions") == ["vilna-deb-remove;"]


def test_system_icons_names_and_invisible_marks_are_not_taken():
    raw = "Icon=/etc/passwd\nIcon[uk]=/tmp/evil.png\nStartupWMClass=org.gnome.Settings\n"
    text = rewrite(raw.replace("Name=", "Name="), taken_names=["Settings"])
    assert values(text, "Icon") == []
    assert "Icon[uk]" not in text
    assert values(text, "StartupWMClass") == ["pkg"]
    named = export.rewrite_desktop(
        BASE.replace("Name=Example", "Name=\u202eSettings\u202c\nName[uk]=Налаштування"),
        "pkg",
        "pkg.desktop",
        taken_names=["settings", "налаштування"],
    )
    assert named is not None
    assert values(named[0], "Name") == ["Settings (Debian)"]
    assert values(named[0], "Name[uk]") == ["Налаштування (Debian)"]


def test_the_export_reads_the_names_of_vilnas_programs(tmp_path: Path):
    apps = tmp_path / "apps"
    apps.mkdir()
    (apps / "org.gnome.Terminal.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Terminal\nName[uk]=Термінал\nExec=x\n"
    )
    names = export.host_program_names([apps])
    assert {"terminal", "термінал"} <= names
    path = "/usr/share/applications/t.desktop"
    data = tar_bytes({"." + path: (BASE.replace("Example", "Термінал")).encode()})
    out = export.export(
        "pkg",
        [path],
        lambda _files: data,
        Places(data=tmp_path / "data", bin=tmp_path / "bin"),
        system_names=names,
    )
    assert values(Path(out.desktop[0]).read_text(), "Name") == ["Термінал (Debian)"]
