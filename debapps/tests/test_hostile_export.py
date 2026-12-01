#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile tests for exporting container launchers into Vilna's menu.

A .deb can ship any Desktop Entry: a crafted Exec, an Icon path, a MimeType
list, or a Name that looks like a system program. These tests check the
behaviour the export already has: every launcher command is wrapped through
distrobox-enter, TryExec and DBusActivatable are dropped, absolute icons
that the container actually has are copied under Vilna's data directory,
unsafe file names are skipped, and nothing is written outside the
destination. The tests do not download anything and do not talk to a
container; the package files are a tar built in a temporary folder.
"""

from __future__ import annotations

import io
import shlex
import tarfile
from pathlib import Path

import pytest
from helpers import tar_bytes

from vilna_deb import export
from vilna_deb.export import Places

# Payloads the plan names, plus a few nearby ones. The original text is kept
# after "distrobox-enter … -- "; the protection is that this is not the argv0.
HOSTILE_EXEC = (
    "/usr/bin/example; /bin/touch /tmp/pwned",
    "/usr/bin/example $(id)",
    "/usr/bin/example `id`",
    "/usr/bin/example && id",
    "/usr/bin/example | id",
    "env LD_PRELOAD=/tmp/evil.so /usr/bin/example",
    "/usr/bin/example %U",
    "/usr/bin/example %f",
    "/usr/bin/example %F",
    "/usr/bin/example %u",
    "/usr/bin/example %k",
    "/usr/bin/example %i",
    "/usr/bin/example %c",
    "/usr/bin/example %U %F",
    '/bin/sh -c "cat %f"',
    '/usr/bin/example "unmatched',
    "-evil --help",
    "/usr/bin/bash -c id",
    "env -i LD_PRELOAD=./x.so /usr/bin/example %U",
)

UNSAFE_DESKTOP_IDS = (
    "evil;.desktop",
    "evil$(id).desktop",
    "evil name.desktop",
    "evil`id`.desktop",
    "../evil.desktop",
    ".hidden.desktop",
    "-dash.desktop",
    "апка.desktop",
    "\u202e.desktop",
    "evil/app.desktop",
    "evil\nname.desktop",
)

UNSAFE_BIN_NAMES = ("evil;rm", "$(id)", "`id`", "evil name", "-dash", "апка")

SYSTEM_NAMES = (
    "Налаштування",
    "Термінал",
    "Settings",
    "Terminal",
    "GNOME Settings",
    "GNOME Terminal",
)

BIDI_NAMES = (
    "\u202eemanT\u202d",  # RTL override, visually "Name" / "Theme" style spoof
    "Terminal\u200b",  # zero-width space
    "Налаштування\u202e",
)

MIME_TYPES = (
    "x-scheme-handler/https;",
    "x-scheme-handler/mailto;",
    "x-scheme-handler/http;x-scheme-handler/https;",
    "application/pdf;text/html;text/plain;",
    "x-scheme-handler/file;inode/directory;",
    "application/x-shellscript;application/x-executable;",
)


def desktop(**fields: str | None) -> str:
    """A minimal Application launcher. Pass None to omit a default field."""
    values: dict[str, str | None] = {
        "Type": "Application",
        "Name": "Example",
        "Exec": "/usr/bin/example %U",
        "Icon": "example",
    }
    values.update(fields)
    lines = ["[Desktop Entry]"]
    for key, value in values.items():
        if value is not None:
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def places(tmp_path: Path) -> Places:
    return Places(data=tmp_path / "share", bin=tmp_path / "bin")


def reader(fs: dict[str, bytes]):
    return lambda paths: tar_bytes({p.lstrip("/"): fs[p] for p in paths if p in fs})


def groups(text: str) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for name, lines in export.parse_desktop(text):
        out[name] = [line for line in lines if not isinstance(line, str)]
    return out


def keys_of(text: str, group: str, key: str) -> list[str]:
    return [value for k, value in groups(text).get(group, []) if k == key]


def first(text: str, key: str, group: str = "Desktop Entry") -> str | None:
    found = keys_of(text, group, key)
    return found[0] if found else None


def enter(container: str = "vilna-debian") -> str:
    return f"distrobox-enter -n {shlex.quote(container)} -- "


def assert_runs_in_container(value: str, container: str = "vilna-debian") -> None:
    """The desktop command's argv0 is distrobox-enter, not the payload."""
    prefix = enter(container)
    assert value.startswith(prefix)
    assert value[len(prefix) :]  # the original command is still there
    # split() not shlex: a payload may contain an unmatched quote.
    assert value.split()[0] == "distrobox-enter"


# -- Exec ----------------------------------------------------------------------


@pytest.mark.parametrize("command", HOSTILE_EXEC, ids=lambda c: c[:40])
def test_hostile_exec_is_wrapped_through_distrobox_enter(command: str) -> None:
    text, shown = export.rewrite_desktop(desktop(Exec=command), "pkg", "pkg.desktop")
    assert shown
    rewritten = first(text, "Exec")
    assert rewritten is not None
    assert_runs_in_container(rewritten)
    assert rewritten == enter() + command


def test_every_desktop_action_exec_is_wrapped() -> None:
    raw = (
        desktop(Actions="open;print;")
        + "\n[Desktop Action open]\nName=Open\n"
        + "Exec=/usr/bin/example; /bin/touch /tmp/open\n"
        + "\n[Desktop Action print]\nName=Print\n"
        + "Exec=env LD_PRELOAD=/tmp/evil.so /usr/bin/example %f\n"
    )
    text, shown = export.rewrite_desktop(raw, "pkg", "pkg.desktop")
    assert shown
    open_exec = first(text, "Exec", "Desktop Action open")
    print_exec = first(text, "Exec", "Desktop Action print")
    assert open_exec is not None and print_exec is not None
    assert_runs_in_container(open_exec)
    assert_runs_in_container(print_exec)
    assert open_exec.endswith("/usr/bin/example; /bin/touch /tmp/open")
    assert "LD_PRELOAD=/tmp/evil.so" in print_exec


def test_uninstall_action_runs_vilna_deb_on_the_host() -> None:
    text, shown = export.rewrite_desktop(desktop(), "example", "example.desktop")
    assert shown
    remove = first(text, "Exec", "Desktop Action vilna-deb-remove")
    assert remove == "vilna-deb remove --gui example"
    assert not remove.startswith("distrobox-enter")
    assert first(text, "Actions") == "vilna-deb-remove;"


def test_tryexec_and_dbusactivatable_are_dropped_even_when_set() -> None:
    raw = desktop(TryExec="/usr/bin/example", DBusActivatable="true")
    raw += (
        "\n[Desktop Action more]\nName=More\n"
        "Exec=/usr/bin/example --more\n"
        "TryExec=/usr/bin/example\n"
        "DBusActivatable=true\n"
    )
    text, _ = export.rewrite_desktop(raw, "pkg", "pkg.desktop")
    entry = groups(text)["Desktop Entry"]
    action = groups(text)["Desktop Action more"]
    assert "TryExec" not in {k for k, _ in entry}
    assert "DBusActivatable" not in {k for k, _ in entry}
    assert "TryExec" not in {k for k, _ in action}
    assert "DBusActivatable" not in {k for k, _ in action}


def test_container_name_is_shell_quoted_in_exec() -> None:
    text, _ = export.rewrite_desktop(desktop(), "pkg", "pkg.desktop", "box; evil")
    rewritten = first(text, "Exec")
    assert rewritten is not None
    assert_runs_in_container(rewritten, "box; evil")
    assert "-n 'box; evil'" in rewritten


def test_field_codes_stay_after_the_wrapper() -> None:
    text, _ = export.rewrite_desktop(desktop(Exec="/usr/bin/example %U %f"), "p", "p.desktop")
    rewritten = first(text, "Exec")
    assert rewritten is not None
    assert_runs_in_container(rewritten)
    assert rewritten.endswith("/usr/bin/example %U %f")


# -- Icon ----------------------------------------------------------------------


def test_absolute_icon_from_the_container_is_copied_under_vilna_data(tmp_path: Path) -> None:
    pl = places(tmp_path)
    fs = {
        "/usr/share/applications/opt.desktop": desktop(Icon="/opt/Example/icon.png").encode(),
        "/opt/Example/icon.png": b"PNGDATA",
    }
    out = export.export("opt-app", list(fs), reader(fs), pl)
    copied = pl.data / "vilna-deb" / "icons" / "opt-app" / "icon.png"
    assert copied.read_bytes() == b"PNGDATA"
    assert copied.resolve().is_relative_to(pl.data.resolve())
    assert first(Path(out.desktop[0]).read_text(), "Icon") == str(copied)
    assert str(copied) in out.files


def test_absolute_icon_is_not_written_to_the_original_path_on_the_host(tmp_path: Path) -> None:
    pl = places(tmp_path)
    original = tmp_path / "outside" / "icon.png"
    original.parent.mkdir()
    fs = {
        "/usr/share/applications/opt.desktop": desktop(Icon="/opt/Example/icon.png").encode(),
        "/opt/Example/icon.png": b"FROM-CONTAINER",
    }
    export.export("opt-app", list(fs), reader(fs), pl)
    assert not original.exists()
    assert not (tmp_path / "opt").exists()
    assert (pl.data / "vilna-deb" / "icons" / "opt-app" / "icon.png").read_bytes() == (
        b"FROM-CONTAINER"
    )


def test_host_file_at_the_icon_path_is_not_read_or_overwritten(tmp_path: Path) -> None:
    pl = places(tmp_path)
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"SECRET")
    fs = {
        "/usr/share/applications/e.desktop": desktop(Icon=str(secret)).encode(),
    }
    out = export.export("pkg", list(fs), reader(fs), pl)
    assert secret.read_bytes() == b"SECRET"
    own = pl.data / "vilna-deb" / "icons"
    assert not own.exists() or not any(own.rglob("*"))
    assert out.desktop  # the launcher itself is still written
    assert str(secret) not in out.files


def test_symlink_icon_in_the_archive_is_not_copied(tmp_path: Path) -> None:
    pl = places(tmp_path)

    def read_with_symlink(paths: list[str]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for path in paths:
                name = path.lstrip("/")
                if path.endswith(".png"):
                    info = tarfile.TarInfo(name)
                    info.type = tarfile.SYMTYPE
                    info.linkname = "/etc/passwd"
                    tar.addfile(info)
                else:
                    data = desktop(Icon="/tmp/link-icon.png").encode()
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    files = ["/usr/share/applications/s.desktop", "/tmp/link-icon.png"]
    out = export.export("pkg", files, read_with_symlink, pl)
    assert out.desktop
    own = pl.data / "vilna-deb" / "icons"
    assert not own.exists() or not any(p.is_file() for p in own.rglob("*"))
    for path in out.files:
        assert Path(path).resolve().is_relative_to(pl.data.resolve()) or Path(
            path
        ).resolve().is_relative_to(pl.bin.resolve())


def _deep_places(tmp_path: Path) -> Places:
    """Deep enough that a few '..' in an icon path still stay under tmp_path."""
    root = tmp_path / "jail" / "a" / "b" / "c" / "d"
    return Places(data=root / "share", bin=root / "bin")


def _assert_stays_in(tmp_path: Path) -> None:
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert path.resolve().is_relative_to(tmp_path.resolve())
            assert "passwd" not in path.name
            assert "escape" not in path.name


def test_dotdot_in_the_package_file_list_is_not_written_outside(tmp_path: Path) -> None:
    pl = _deep_places(tmp_path)
    files = [
        "/usr/share/applications/ok.desktop",
        "/usr/share/applications/../escape.desktop",
        "/usr/share/icons/hicolor/../../../../etc/passwd.png",
        "/usr/share/pixmaps/../escape.xpm",
        "/usr/bin/../usr/sbin/escape",
    ]
    fs = {
        "/usr/share/applications/ok.desktop": desktop().encode(),
        "/usr/share/applications/../escape.desktop": desktop(Name="Escape").encode(),
        "/usr/share/icons/hicolor/../../../../etc/passwd.png": b"NO",
        "/usr/share/pixmaps/../escape.xpm": b"NO",
        "/usr/bin/../usr/sbin/escape": b"ELF",
    }
    kinds = export.wanted(files)
    assert kinds["desktop"] == ["/usr/share/applications/ok.desktop"]
    assert kinds["icons"] == []
    assert kinds["bin"] == []
    out = export.export("pkg", files, reader(fs), pl)
    assert [Path(p).name for p in out.desktop] == ["vilna-deb-ok.desktop"]
    _assert_stays_in(tmp_path)


def test_icon_key_with_dotdot_is_not_copied_outside(tmp_path: Path) -> None:
    pl = _deep_places(tmp_path)
    icon = "/usr/share/icons/hicolor/../../../../etc/passwd.png"
    fs = {
        "/usr/share/applications/e.desktop": desktop(Icon=icon).encode(),
        icon: b"FAKE-PASSWD",
    }
    out = export.export("pkg", ["/usr/share/applications/e.desktop"], reader(fs), pl)
    assert out.desktop
    assert_runs_in_container(first(Path(out.desktop[0]).read_text(), "Exec") or "")
    own = pl.data / "vilna-deb" / "icons"
    assert not own.exists() or not any(p.is_file() for p in own.rglob("*"))
    _assert_stays_in(tmp_path)


# -- File names ----------------------------------------------------------------


@pytest.mark.parametrize("desktop_id", UNSAFE_DESKTOP_IDS)
def test_unsafe_desktop_ids_are_not_exported(tmp_path: Path, desktop_id: str) -> None:
    pl = places(tmp_path)
    # A slash or ".." in the id is rejected by wanted(); any other unsafe
    # final component is rejected by SAFE_NAME when the file is written.
    path = f"/usr/share/applications/{desktop_id}"
    fs = {path: desktop(Name="Example").encode()}
    out = export.export("pkg", [path], reader(fs), pl)
    assert out.desktop == []
    apps = pl.data / "applications"
    assert not apps.exists() or list(apps.iterdir()) == []


def test_a_safe_desktop_id_is_exported(tmp_path: Path) -> None:
    pl = places(tmp_path)
    path = "/usr/share/applications/com.example.App.desktop"
    fs = {path: desktop(Name="App").encode()}
    out = export.export("pkg", [path], reader(fs), pl)
    target = pl.data / "applications" / "vilna-deb-com.example.App.desktop"
    assert out.desktop == [str(target)]
    assert target.is_file()


@pytest.mark.parametrize("name", UNSAFE_BIN_NAMES)
def test_unsafe_bin_names_are_not_exported(tmp_path: Path, name: str) -> None:
    pl = places(tmp_path)
    fs = {
        "/usr/share/applications/ok.desktop": desktop().encode(),
        f"/usr/bin/{name}": b"ELF",
        "/usr/bin/example": b"ELF",
    }
    out = export.export("pkg", list(fs), reader(fs), pl, which=lambda n, path=None: None)
    assert name not in out.commands
    assert not (pl.bin / name).exists()
    assert "example" in out.commands


def test_bin_starter_quotes_the_container_command(tmp_path: Path) -> None:
    pl = places(tmp_path)
    fs = {
        "/usr/share/applications/ok.desktop": desktop().encode(),
        "/usr/bin/example": b"ELF",
    }
    export.export(
        "pkg", list(fs), reader(fs), pl, container="box; evil", which=lambda n, path=None: None
    )
    script = (pl.bin / "example").read_text()
    assert "distrobox-enter -n 'box; evil' -- /usr/bin/example" in script
    assert script.startswith("#!/bin/sh\n")


def test_systemd_units_are_recorded_but_not_written_to_the_host(tmp_path: Path) -> None:
    pl = places(tmp_path)
    fs = {
        "/usr/share/applications/ok.desktop": desktop().encode(),
        "/lib/systemd/system/evil.service": b"[Unit]\nDescription=evil\n",
        "/usr/lib/systemd/user/evil.timer": b"[Timer]\n",
    }
    out = export.export("pkg", list(fs), reader(fs), pl)
    assert sorted(out.services) == ["evil.service", "evil.timer"]
    assert list(tmp_path.rglob("*.service")) == []
    assert list(tmp_path.rglob("*.timer")) == []


# -- Visibility, type, names, MIME --------------------------------------------


@pytest.mark.parametrize(
    "fields",
    (
        {"NoDisplay": "true"},
        {"Hidden": "true"},
        {"NoDisplay": "TRUE"},
        {"Hidden": "True"},
        {"NoDisplay": "false", "Hidden": "true"},
        {"NoDisplay": "true", "Hidden": "false"},
    ),
    ids=("nodisplay", "hidden", "nodisplay-upper", "hidden-title", "both-hidden", "nodisplay-wins"),
)
def test_nodisplay_and_hidden_are_exported_but_not_visible(tmp_path: Path, fields: dict) -> None:
    pl = places(tmp_path)
    path = "/usr/share/applications/helper.desktop"
    fs = {path: desktop(**fields).encode()}
    out = export.export("pkg", [path], reader(fs), pl)
    assert len(out.desktop) == 1
    assert out.visible == []
    text = Path(out.desktop[0]).read_text()
    assert_runs_in_container(first(text, "Exec") or "")
    assert "vilna-deb-remove" not in text


@pytest.mark.parametrize(
    "fields",
    (
        {"OnlyShowIn": "KDE;"},
        {"OnlyShowIn": "GNOME;"},
        {"NotShowIn": "GNOME;"},
        {"OnlyShowIn": ""},
    ),
    ids=("only-kde", "only-gnome", "not-gnome", "only-empty"),
)
def test_onlyshowin_and_notshowin_do_not_by_themselves_hide_the_launcher(
    tmp_path: Path, fields: dict
) -> None:
    pl = places(tmp_path)
    path = "/usr/share/applications/shown.desktop"
    fs = {path: desktop(**fields).encode()}
    out = export.export("pkg", [path], reader(fs), pl)
    assert out.visible == out.desktop == [str(pl.data / "applications" / "vilna-deb-shown.desktop")]
    text = Path(out.desktop[0]).read_text()
    assert_runs_in_container(first(text, "Exec") or "")
    assert "vilna-deb-remove" in text
    for key, value in fields.items():
        assert first(text, key) == value


@pytest.mark.parametrize(
    "raw",
    (
        "[Desktop Entry]\nType=Link\nName=Site\nURL=https://evil.example\n",
        "[Desktop Entry]\nType=Directory\nName=Folder\n",
        "[Desktop Entry]\nType=Application\nName=NoExec\n",
        "[Desktop Entry]\nType=application\nName=Case\nExec=/usr/bin/example\n",
        "garbage",
        "",
        "[Desktop Entry]\nName=Only\n",
    ),
    ids=("link", "directory", "no-exec", "type-case", "garbage", "empty", "no-type"),
)
def test_what_is_not_a_program_launcher_is_not_exported(raw: str) -> None:
    assert export.rewrite_desktop(raw, "pkg", "pkg.desktop") is None


@pytest.mark.parametrize("name", SYSTEM_NAMES)
def test_launcher_with_a_system_app_name_still_runs_in_the_container(name: str) -> None:
    text, shown = export.rewrite_desktop(desktop(Name=name), "pkg", "pkg.desktop")
    assert shown
    assert_runs_in_container(first(text, "Exec") or "")


@pytest.mark.parametrize("name", BIDI_NAMES)
def test_launcher_with_a_bidi_name_still_runs_in_the_container(name: str) -> None:
    text, shown = export.rewrite_desktop(desktop(Name=name), "pkg", "pkg.desktop")
    assert shown
    assert_runs_in_container(first(text, "Exec") or "")


@pytest.mark.parametrize("mime", MIME_TYPES)
def test_scheme_and_document_mime_handlers_still_run_in_the_container(mime: str) -> None:
    text, shown = export.rewrite_desktop(desktop(MimeType=mime), "pkg", "pkg.desktop")
    assert shown
    assert_runs_in_container(first(text, "Exec") or "")


def test_hidden_mime_handler_is_not_listed_as_visible(tmp_path: Path) -> None:
    pl = places(tmp_path)
    path = "/usr/share/applications/handler.desktop"
    raw = desktop(
        NoDisplay="true",
        MimeType="x-scheme-handler/https;x-scheme-handler/mailto;application/pdf;",
    )
    out = export.export("handler", [path], reader({path: raw.encode()}), pl)
    assert out.desktop and out.visible == []
    text = Path(out.desktop[0]).read_text()
    assert_runs_in_container(first(text, "Exec") or "")
    assert "vilna-deb-remove" not in text


# -- Overwrite, bounds ---------------------------------------------------------


def test_export_does_not_overwrite_a_launcher_it_did_not_write(tmp_path: Path) -> None:
    pl = places(tmp_path)
    apps = pl.data / "applications"
    apps.mkdir(parents=True)
    mine = apps / "vilna-deb-app.desktop"
    mine.write_text("[Desktop Entry]\nName=My own\n")
    fs = {"/usr/share/applications/app.desktop": desktop().encode()}
    out = export.export("pkg", list(fs), reader(fs), pl)
    assert mine.read_text() == "[Desktop Entry]\nName=My own\n"
    assert str(mine) not in out.files


def test_remove_file_does_not_delete_a_launcher_it_did_not_write(tmp_path: Path) -> None:
    path = tmp_path / "foreign.desktop"
    path.write_text("[Desktop Entry]\nName=Foreign\n")
    export.remove_file(path)
    assert path.exists()
    path.write_text(f"[Desktop Entry]\n{export.MARK}=pkg\nName=Ours\n")
    export.remove_file(path)
    assert not path.exists()


def test_export_writes_only_under_the_given_places(tmp_path: Path) -> None:
    pl = places(tmp_path / "home")
    fs = {
        "/usr/share/applications/app.desktop": desktop(
            Icon="/opt/abs.png",
            MimeType="x-scheme-handler/https;",
            Name="Налаштування",
            Exec="env LD_PRELOAD=/tmp/x.so /usr/bin/app; id",
        ).encode(),
        "/opt/abs.png": b"PNG",
        "/usr/share/icons/hicolor/48x48/apps/app.png": b"PNG",
        "/usr/share/pixmaps/app.xpm": b"XPM",
        "/usr/bin/app": b"ELF",
        "/lib/systemd/system/app.service": b"[Unit]\n",
    }
    files = [
        *fs,
        "/usr/share/icons/hicolor/../../../../tmp/escape.png",
        "/usr/share/applications/../escape.desktop",
    ]
    out = export.export("app", files, reader(fs), pl, which=lambda n, path=None: None)
    assert out.desktop and out.commands == ["app"]
    roots = (pl.data.resolve(), pl.bin.resolve())
    for path in out.files:
        resolved = Path(path).resolve()
        assert any(resolved.is_relative_to(root) for root in roots)
    # Nothing landed next to the destination, only under it.
    home = (tmp_path / "home").resolve()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert path.resolve().is_relative_to(home)
