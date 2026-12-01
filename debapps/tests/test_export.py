# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

from helpers import tar_bytes

from vilna_deb import export
from vilna_deb.export import Places

DESKTOP = """[Desktop Entry]
Type=Application
Name=Example
Exec=/usr/bin/example %U
TryExec=/usr/bin/example
Icon=example
DBusActivatable=true
Actions=new-window;

[Desktop Action new-window]
Name=New window
Exec=/usr/bin/example --new-window
"""


def test_every_command_of_a_launcher_runs_in_the_container():
    text, shown = export.rewrite_desktop(DESKTOP, "example", "example.desktop", "box")
    groups = dict(export.parse_desktop(text))
    entry, action = groups["Desktop Entry"], groups["Desktop Action new-window"]
    assert ("Exec", "distrobox-enter -n box -- /usr/bin/example %U") in entry
    assert ("Exec", "distrobox-enter -n box -- /usr/bin/example --new-window") in action
    keys = [k for k, *_ in (x for x in entry if not isinstance(x, str))]
    assert "TryExec" not in keys and "DBusActivatable" not in keys
    assert shown


def test_the_window_stays_under_its_icon_and_the_launcher_can_uninstall():
    text, _ = export.rewrite_desktop(DESKTOP, "example", "example.desktop")
    groups = dict(export.parse_desktop(text))
    entry = groups["Desktop Entry"]
    assert ("StartupWMClass", "example") in entry
    assert ("Actions", "new-window;vilna-deb-remove;") in entry
    remove = groups["Desktop Action vilna-deb-remove"]
    assert ("Exec", "vilna-deb remove --gui example") in remove
    assert ("Name[uk]", "Видалити програму") in remove


def test_a_given_startup_class_is_kept():
    text, _ = export.rewrite_desktop(
        DESKTOP.replace("Icon=example", "StartupWMClass=Example-App"), "e", "e.desktop"
    )
    assert "StartupWMClass=Example-App" in text


def test_hidden_launchers_are_exported_without_the_uninstall_action():
    hidden = DESKTOP.replace("Icon=example", "Icon=example\nNoDisplay=true")
    text, shown = export.rewrite_desktop(hidden, "e", "url.desktop")
    assert not shown and "vilna-deb-remove" not in text


def test_what_is_not_a_program_launcher_is_not_exported():
    assert export.rewrite_desktop("[Desktop Entry]\nType=Link\nURL=x\n", "e", "l.desktop") is None
    assert export.rewrite_desktop("garbage", "e", "g.desktop") is None


FS = {
    "/usr/share/applications/example.desktop": DESKTOP.encode(),
    "/usr/share/applications/example-url.desktop": DESKTOP.replace(
        "Icon=example", "NoDisplay=true"
    ).encode(),
    "/usr/share/icons/hicolor/256x256/apps/example.png": b"PNG",
    "/usr/share/pixmaps/example.xpm": b"XPM",
    "/usr/bin/example": b"ELF",
    "/usr/bin/ls": b"ELF",
}
FILES = [
    *FS,
    "/usr/share/doc/example/copyright",
    "/lib/systemd/system/example.service",
    "/usr/share/icons/hicolor/../../../../etc/passwd",
]


def reader(fs):
    return lambda paths: tar_bytes({p.lstrip("/"): fs[p] for p in paths if p in fs})


def no_host_commands(name, path=None):
    return "/usr/bin/ls" if name == "ls" else None


def places(tmp_path):
    return Places(data=tmp_path / "share", bin=tmp_path / "bin")


def test_launchers_icons_and_commands_are_written(tmp_path):
    pl = places(tmp_path)
    out = export.export("example", FILES, reader(FS), pl, which=no_host_commands)
    apps = pl.data / "applications"
    assert (apps / "vilna-deb-example.desktop").is_file()
    assert out.visible == [str(apps / "vilna-deb-example.desktop")]
    assert len(out.desktop) == 2
    assert (pl.data / "icons/hicolor/256x256/apps/example.png").read_bytes() == b"PNG"
    assert (pl.data / "icons/example.xpm").is_file()
    starter = (pl.bin / "example").read_text()
    assert "distrobox-enter -n vilna-debian -- /usr/bin/example" in starter
    assert out.services == ["example.service"]
    assert not (tmp_path / "etc").exists()


def test_a_launcher_with_a_bare_command_name_runs_the_packages_program(tmp_path):
    # The home is shared with the container, so the starter in ~/.local/bin
    # comes first in its PATH; a bare name there found the starter, which
    # needs distrobox-enter, and the menu entry did nothing (VM, 1.12.2026).
    bare = DESKTOP.replace("Exec=/usr/bin/example %U", "Exec=example %U")
    fs = {**FS, "/usr/share/applications/example.desktop": bare.encode()}
    pl = places(tmp_path)
    export.export("example", [*fs], reader(fs), pl, which=no_host_commands)
    text = (pl.data / "applications/vilna-deb-example.desktop").read_text()
    entry = dict(export.parse_desktop(text))["Desktop Entry"]
    assert ("Exec", "distrobox-enter -n vilna-debian -- /usr/bin/example %U") in entry


def test_a_name_the_package_does_not_have_is_left_as_written():
    other = DESKTOP.replace("Exec=/usr/bin/example %U", "Exec=sh -c true")
    text, _ = export.rewrite_desktop(other, "e", "e.desktop", commands=["/usr/bin/example"])
    entry = dict(export.parse_desktop(text))["Desktop Entry"]
    assert ("Exec", "distrobox-enter -n vilna-debian -- sh -c true") in entry


def test_a_starter_run_inside_the_container_does_not_need_distrobox_enter(tmp_path):
    pl = places(tmp_path)
    export.export("example", FILES, reader(FS), pl, which=no_host_commands)
    starter = (pl.bin / "example").read_text()
    inside, _, outside = starter.partition("fi\n")
    assert "/run/.containerenv" in inside and 'exec /usr/bin/example "$@"' in inside
    assert "distrobox-enter" not in inside and "distrobox-enter" in outside


def test_a_command_vilna_has_is_never_hidden(tmp_path):
    pl = places(tmp_path)
    out = export.export("example", FILES, reader(FS), pl, which=no_host_commands)
    assert "ls" not in out.commands and not (pl.bin / "ls").exists()


def test_files_that_are_not_vilnas_are_never_overwritten(tmp_path):
    pl = places(tmp_path)
    (pl.data / "applications").mkdir(parents=True)
    mine = pl.data / "applications" / "vilna-deb-example.desktop"
    mine.write_text("[Desktop Entry]\nName=My own\n")
    icon = pl.data / "icons/hicolor/256x256/apps/example.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(b"MINE")
    pl.bin.mkdir()
    (pl.bin / "example").write_text("#!/bin/sh\necho mine\n")
    out = export.export("example", FILES, reader(FS), pl, which=no_host_commands)
    assert mine.read_text() == "[Desktop Entry]\nName=My own\n"
    assert icon.read_bytes() == b"MINE"
    assert "mine" in (pl.bin / "example").read_text()
    assert str(mine) not in out.files


def test_an_update_removes_what_the_new_version_no_longer_has(tmp_path):
    pl = places(tmp_path)
    first = export.export("example", FILES, reader(FS), pl, which=no_host_commands)
    smaller = {k: v for k, v in FS.items() if "pixmaps" not in k and "url" not in k}
    second = export.export(
        "example",
        list(smaller),
        reader(smaller),
        pl,
        previous=first.files,
        which=no_host_commands,
    )
    assert not (pl.data / "icons/example.xpm").exists()
    assert not (pl.data / "applications/vilna-deb-example-url.desktop").exists()
    assert (pl.data / "applications/vilna-deb-example.desktop").exists()
    assert set(second.files) < set(first.files)


def test_an_icon_given_as_a_path_is_copied_and_pointed_to(tmp_path):
    fs = {
        "/usr/share/applications/opt.desktop": DESKTOP.replace(
            "Icon=example", "Icon=/opt/Example/icon.png"
        ).encode(),
        "/opt/Example/icon.png": b"PNG",
    }
    pl = places(tmp_path)
    export.export("opt-app", ["/usr/share/applications/opt.desktop"], reader(fs), pl)
    copied = pl.data / "vilna-deb/icons/opt-app/icon.png"
    assert copied.read_bytes() == b"PNG"
    text = (pl.data / "applications/vilna-deb-opt.desktop").read_text()
    assert f"Icon={copied}" in text


def test_remove_file_keeps_launchers_someone_else_wrote(tmp_path):
    p = tmp_path / "x.desktop"
    p.write_text("[Desktop Entry]\nName=x\n")
    export.remove_file(p)
    assert p.exists()
    p.write_text(f"[Desktop Entry]\n{export.MARK}=x\n")
    export.remove_file(p)
    assert not p.exists()
    export.remove_file(Path(tmp_path / "missing"))
