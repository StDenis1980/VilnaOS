# SPDX-License-Identifier: Apache-2.0
"""D324: apps installed for the person only (flatpak --user) are seen as installed (#943).

The "programs" tool lists the system Flatpak installation only. An app the
person installed with `flatpak install --user` lives in
`~/.local/share/flatpak` and was not marked as installed, so search could
offer to install it again.

Nothing real runs: libflatpak is a fake, the user installation is a folder in
`tmp_path`, and `flatpak list` output is a fixture. Tests of the new helper
`user_installs` pass on main. Tests that go through `FlatpakBackend` show the
bug on main and are strict xfail there; the proposed diff removes the marks.
"""

from __future__ import annotations

import importlib
import os
import sys
import types
from pathlib import Path

import pytest

from vilna_mcp_apps import user_installs as ui
from vilna_mcp_apps.apps import Apps, AppsError

DATA = Path(__file__).parent / "data" / "flatpak_list_d324"

USER_ONLY = "org.example.UserOnly"
SYSTEM_ONLY = "org.example.SystemOnly"
BOTH = "org.example.Both"
NEITHER = "org.example.Neither"

# ------------------------------------------------------------ fixtures


def deploy(user_dir: Path, app_id: str, kind: str = "app", current: bool = True) -> Path:
    """An app (or runtime) deployed in a fake installation folder."""
    d = user_dir / kind / app_id
    (d / "x86_64" / "stable").mkdir(parents=True, exist_ok=True)
    if current:
        (d / "current").symlink_to("x86_64/stable")
        (d / "x86_64" / "stable" / "active").mkdir(exist_ok=True)
    return d


class GLibError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


class RefKind:
    APP = "app"
    RUNTIME = "runtime"


class FakeRef:
    def __init__(self, name, origin="flathub", arch="x86_64", branch="stable", kind=RefKind.APP):
        self.name, self.origin, self.arch, self.branch, self.kind = name, origin, arch, branch, kind

    def get_name(self):
        return self.name

    def get_arch(self):
        return self.arch

    def get_origin(self):
        return self.origin

    def get_commit(self):
        return "c0"

    def get_appdata_version(self):
        return "1.0"

    def get_appdata_name(self):
        return self.name

    def get_installed_size(self):
        return 5

    def format_ref(self):
        return f"{self.kind}/{self.name}/{self.arch}/{self.branch}"


class FakeRemote:
    def __init__(self, name, folder):
        self.name, self.folder = name, folder

    def get_name(self):
        return self.name

    def get_disabled(self):
        return False

    def get_default_branch(self):
        return None

    def get_appstream_dir(self, arch):
        return types.SimpleNamespace(get_path=lambda: str(self.folder))


class FakeInstallation:
    def __init__(self):
        self.remotes: list[FakeRemote] = []
        self.installed_refs: list[FakeRef] = []
        self.remote_refs: dict[tuple, object] = {}

    def list_remotes(self):
        return self.remotes

    def get_remote_by_name(self, name, cancellable):
        for r in self.remotes:
            if r.name == name:
                return r
        raise GLibError(f"no remote {name}")

    def update_appstream_sync(self, remote, arch, a, b):
        return True

    def fetch_remote_ref_sync(self, remote, kind, name, arch, branch, cancellable):
        try:
            return self.remote_refs[(remote, name, branch)]
        except KeyError:
            raise GLibError(f"{name} not found on {remote}") from None

    def list_installed_refs_by_kind(self, kind, cancellable):
        return [r for r in self.installed_refs if r.kind == kind]


class FakeTransaction:
    def __init__(self, inst, log):
        self.inst, self.log = inst, log
        self.ops: list[tuple] = []

    def set_no_interaction(self, value):
        pass

    def add_default_dependency_sources(self):
        pass

    def connect(self, signal, handler):
        pass

    def add_install(self, remote, ref, subpaths):
        self.ops.append(("install", remote, ref))

    def add_update(self, ref, subpaths, commit):
        self.ops.append(("update", ref))

    def add_uninstall(self, ref):
        self.ops.append(("uninstall", ref))

    def run(self, cancellable):
        self.log.extend(self.ops)
        for op in self.ops:
            if op[0] == "install":
                _kind, name, arch, branch = op[2].split("/")
                self.inst.installed_refs.append(FakeRef(name, op[1], arch, branch))
            elif op[0] == "uninstall":
                self.inst.installed_refs = [
                    r for r in self.inst.installed_refs if r.format_ref() != op[1]
                ]


class FakeRemoteRef:
    def __init__(self, branch):
        self.branch = branch

    def get_branch(self):
        return self.branch

    def get_commit(self):
        return "c1"

    def get_download_size(self):
        return 10

    def get_installed_size(self):
        return 20

    def get_metadata(self):
        return None


def catalogue_xml(*ids: str) -> bytes:
    body = "".join(
        f'<component type="desktop-application"><id>{i}</id><name>{i}</name>'
        f"<summary>An invented app</summary></component>"
        for i in ids
    )
    return f'<?xml version="1.0"?><components>{body}</components>'.encode()


@pytest.fixture
def libflatpak(monkeypatch, tmp_path):
    """The flatpak module on top of a fake libflatpak, with an invented catalogue."""
    inst = FakeInstallation()
    log: list[tuple] = []

    class Installation:
        @staticmethod
        def new_system(cancellable):
            return inst

    class Transaction:
        @staticmethod
        def new_for_installation(i, cancellable):
            return FakeTransaction(i, log)

    gi = types.ModuleType("gi")
    gi.require_version = lambda *args: None
    repository = types.ModuleType("gi.repository")
    repository.Flatpak = types.SimpleNamespace(
        Installation=Installation,
        Transaction=Transaction,
        RefKind=RefKind,
        get_default_arch=lambda: "x86_64",
    )
    repository.GLib = types.SimpleNamespace(Error=GLibError)
    gi.repository = repository
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    monkeypatch.delitem(sys.modules, "vilna_mcp_apps.flatpak", raising=False)
    module = importlib.import_module("vilna_mcp_apps.flatpak")
    folder = tmp_path / "flathub-catalog"
    folder.mkdir()
    ids = (USER_ONLY, SYSTEM_ONLY, BOTH, NEITHER)
    (folder / "appstream.xml").write_bytes(catalogue_xml(*ids))
    inst.remotes.append(FakeRemote("flathub", folder))
    for i in ids:
        inst.remote_refs[("flathub", i, "stable")] = FakeRemoteRef("stable")
    # The service's own HOME is never the person's.
    monkeypatch.setenv("HOME", str(tmp_path / "service-home"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv(ui.USER_DIR_ENV, raising=False)
    yield types.SimpleNamespace(inst=inst, log=log, module=module, tmp=tmp_path)
    sys.modules.pop("vilna_mcp_apps.flatpak", None)


def person_dir(lib, monkeypatch) -> Path:
    user_dir = lib.tmp / "person" / ".local" / "share" / "flatpak"
    user_dir.mkdir(parents=True)
    monkeypatch.setenv(ui.USER_DIR_ENV, str(user_dir))
    return user_dir


def ids_of(apps: Apps) -> list[str]:
    return [a["app_id"] for a in apps.list_installed()["apps"]]


def found(apps: Apps, query: str) -> dict[str, bool]:
    return {a["app_id"]: a["installed"] for a in apps.search(query)["apps"]}


# ------------------------------------------------------------ the folder (new helper)


def test_user_folder_lists_deployed_apps_only(tmp_path):
    deploy(tmp_path, USER_ONLY)
    deploy(tmp_path, BOTH)
    deploy(tmp_path, "org.example.HalfInstalled", current=False)
    deploy(tmp_path, "org.gnome.Platform", kind="runtime")
    deploy(tmp_path, "org.example.UserOnly.Locale", kind="runtime")
    (tmp_path / "app" / "not an id").mkdir()
    (tmp_path / "app" / "org.example.File").write_text("x")
    assert ui.user_app_ids(tmp_path) == {USER_ONLY, BOTH}


def test_missing_user_folder_is_no_apps(tmp_path):
    assert ui.user_app_ids(tmp_path / "missing") == set()
    assert ui.user_app_ids(None) == set()
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ui.user_app_ids(empty) == set()


def test_user_folder_that_is_a_file_or_unreadable(tmp_path):
    f = tmp_path / "file"
    f.write_text("x")
    assert ui.user_app_ids(f) == set()
    locked = tmp_path / "locked"
    deploy(locked, USER_ONLY)
    (locked / "app").chmod(0)
    try:
        if os.geteuid() != 0:
            assert ui.user_app_ids(locked) == set()
    finally:
        (locked / "app").chmod(0o755)


def test_symbolic_links_are_not_followed_out_of_the_folder(tmp_path):
    outside = tmp_path / "outside"
    deploy(outside, "org.example.Elsewhere")
    user_dir = tmp_path / "user"
    deploy(user_dir, USER_ONLY)
    (user_dir / "app" / "org.example.Linked").symlink_to(outside / "app" / "org.example.Elsewhere")
    assert ui.user_app_ids(user_dir) == {USER_ONLY}
    linked_root = tmp_path / "linked-root"
    linked_root.symlink_to(user_dir)
    assert ui.user_app_ids(linked_root) == set()
    linked_app = tmp_path / "linked-app"
    linked_app.mkdir()
    (linked_app / "app").symlink_to(user_dir / "app")
    assert ui.user_app_ids(linked_app) == set()


def test_broken_current_link_is_not_installed(tmp_path):
    d = tmp_path / "app" / "org.example.Broken"
    d.mkdir(parents=True)
    (d / "current").symlink_to("x86_64/gone")
    assert ui.user_app_ids(tmp_path) == set()


def test_odd_names_in_the_user_folder(tmp_path):
    deploy(tmp_path, USER_ONLY)
    weird = os.fsdecode(b"org.example.\xff\xfe")
    (tmp_path / "app" / weird).mkdir()
    (tmp_path / "app" / "org.example.Tab\there").mkdir()
    (tmp_path / "app" / ("org.example." + "A" * 240)).mkdir()
    assert ui.user_app_ids(tmp_path) == {USER_ONLY}


def test_runtime_ids_under_app_are_not_counted(tmp_path):
    deploy(tmp_path, USER_ONLY)
    deploy(tmp_path, "org.example.Something.Locale")
    deploy(tmp_path, "org.gnome.Platform")
    assert ui.user_app_ids(tmp_path) == {USER_ONLY}


# ------------------------------------------------------------ whose folder


CUNIT = (
    "0::/system.slice/system-vilna\\x2dmcp\\x2dapps.slice/vilna\\x2dmcp\\x2dapps@{uid}.service\n"
)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="uid 0 is never a person")
def test_person_comes_from_the_unit_name_in_the_cgroup(monkeypatch):
    import pwd

    me = pwd.getpwuid(os.getuid())
    text = CUNIT.format(uid=os.getuid())
    assert ui.person_uid_from_cgroup(text) == os.getuid()
    assert ui.person_uid_from_cgroup(CUNIT.replace("\\x2d", "-").format(uid=os.getuid())) == (
        os.getuid()
    )
    got = ui.person_user_dir(environ={"HOME": ui.SERVICE_HOME}, cgroup_text=text)
    assert got == Path(me.pw_dir) / ".local/share/flatpak"


def test_other_units_and_odd_cgroups_give_no_person():
    assert ui.person_uid_from_cgroup("") is None
    assert ui.person_uid_from_cgroup("0::/user.slice/app.slice/app-x.scope") is None
    assert ui.person_uid_from_cgroup(CUNIT.format(uid="0")) is None
    assert ui.person_uid_from_cgroup("vilna-mcp-apps@abc.service") is None
    assert ui.person_uid_from_cgroup(CUNIT.format(uid="9" * 30)) is None
    unknown = CUNIT.format(uid=4294967294)
    assert ui.person_user_dir(environ={"HOME": ui.SERVICE_HOME}, cgroup_text=unknown) is None


def test_service_home_is_not_taken_for_the_person(tmp_path):
    assert ui.person_user_dir(environ={"HOME": ui.SERVICE_HOME}, cgroup_text="") is None
    assert ui.person_user_dir(environ={}, cgroup_text="") is None
    got = ui.person_user_dir(environ={"HOME": str(tmp_path)}, cgroup_text="")
    assert got == tmp_path / ".local/share/flatpak"
    got = ui.person_user_dir(
        environ={"HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path / "data")}, cgroup_text=""
    )
    assert got == tmp_path / "data" / "flatpak"
    named = ui.person_user_dir(environ={ui.USER_DIR_ENV: str(tmp_path / "named")}, cgroup_text="")
    assert named == tmp_path / "named"


# ------------------------------------------------------------ flatpak list output


def fixture(name: str) -> bytes:
    return (DATA / name).read_bytes()


def test_columns_application_and_installation():
    refs = ui.parse_flatpak_list(fixture("columns_application_installation.txt"))
    assert [(r.app_id, r.installation) for r in refs] == [
        (SYSTEM_ONLY, "system"),
        (USER_ONLY, "user"),
        (BOTH, "user"),
    ]
    places = ui.installations_of(refs)
    assert places[BOTH] == {"user", "system"}
    assert places[USER_ONLY] == {"user"}
    assert places[SYSTEM_ONLY] == {"system"}


def test_old_output_without_the_installation_column():
    user = ui.parse_flatpak_list(fixture("old_user_no_installation.txt"), "user")
    system = ui.parse_flatpak_list(fixture("old_system_no_installation.txt"), "system")
    assert {r.app_id for r in user} == {USER_ONLY, BOTH}
    assert all(r.installation == "user" for r in user)
    assert {r.app_id for r in system} == {SYSTEM_ONLY, BOTH}
    merged = ui.installations_of(user + system)
    assert merged[BOTH] == {"user", "system"}
    assert ui.installations_of(ui.parse_flatpak_list(fixture("old_user_no_installation.txt"))) == {
        USER_ONLY: set(),
        BOTH: set(),
    }


def test_refs_tell_apps_from_runtimes():
    refs = ui.parse_flatpak_list(fixture("columns_ref_installation.txt"))
    assert [r.app_id for r in refs] == [USER_ONLY, SYSTEM_ONLY]


def test_default_columns_skip_runtimes_by_their_ids():
    refs = ui.parse_flatpak_list(fixture("default_columns_with_runtimes.txt"))
    assert [r.app_id for r in refs] == [USER_ONLY, SYSTEM_ONLY]


HEADER = "Name\tApplication ID\tVersion\tBranch\tOrigin\tInstallation\n"


def test_header_line_and_crlf_and_space_padded_columns():
    text = HEADER + f"User Only\t{USER_ONLY}\t1.0\tstable\tflathub\tuser\r\n"
    assert [(r.app_id, r.installation) for r in ui.parse_flatpak_list(text)] == [
        (USER_ONLY, "user")
    ]
    padded = f"User Only   {USER_ONLY}   1.0   stable   flathub\n"
    assert [r.app_id for r in ui.parse_flatpak_list(padded, "user")] == [USER_ONLY]


def test_tabs_inside_a_name_do_not_hide_the_app():
    text = f"Odd\tName\t{USER_ONLY}\t1.0\tstable\tflathub\tuser\n"
    assert [(r.app_id, r.installation) for r in ui.parse_flatpak_list(text)] == [
        (USER_ONLY, "user")
    ]


HOSTILE_LISTS = [
    b"",
    b"\n\n",
    b"\xff\xfe\x00\x80",
    b"garbage",
    b"\t\t\t",
    b"../../etc/passwd\tuser",
    b"org.example\tuser",
    b"runtime/org.gnome.Platform/x86_64/47\tsystem",
    b"app/\tuser",
    b"app/org.example.X\tuser",
    "org.example.A\u202e\tuser".encode(),
    b"x" * 100_000,
]


def test_hostile_list_output_gives_no_apps_and_no_crash():
    for raw in HOSTILE_LISTS:
        assert ui.parse_flatpak_list(raw) == [], raw[:40]
        assert ui.parse_flatpak_list(raw.decode("utf-8", "replace")) == [], raw[:40]


def test_huge_list_output_is_bounded():
    raw = (f"{USER_ONLY}\tuser\n" * 300_000).encode()
    refs = ui.parse_flatpak_list(raw)
    assert [r.app_id for r in refs] == [USER_ONLY]
    many = "".join(f"org.example.App{n}\tuser\n" for n in range(150_000))
    assert len(ui.parse_flatpak_list(many)) <= ui.MAX_LIST_LINES


def test_good_lines_survive_bad_neighbours():
    raw = b"\xff\n" + f"{USER_ONLY}\tuser\n".encode() + b"garbage\n\x00\x00\n"
    assert [r.app_id for r in ui.parse_flatpak_list(raw)] == [USER_ONLY]


# ------------------------------------------------------------ the backend (strict xfail on main)


def test_system_install_only_is_unchanged(libflatpak, monkeypatch):
    libflatpak.inst.installed_refs = [FakeRef(SYSTEM_ONLY)]
    person_dir(libflatpak, monkeypatch)
    apps = Apps(libflatpak.module.FlatpakBackend())
    assert ids_of(apps) == [SYSTEM_ONLY]
    assert found(apps, "example")[SYSTEM_ONLY] is True
    with pytest.raises(AppsError, match="already installed"):
        apps.install(SYSTEM_ONLY)


def test_user_install_only_is_listed_and_marked_installed(libflatpak, monkeypatch):
    user_dir = person_dir(libflatpak, monkeypatch)
    deploy(user_dir, USER_ONLY)
    libflatpak.inst.installed_refs = [FakeRef(SYSTEM_ONLY)]
    apps = Apps(libflatpak.module.FlatpakBackend())
    assert ids_of(apps) == sorted([SYSTEM_ONLY, USER_ONLY])
    marks = found(apps, "example")
    assert marks[USER_ONLY] is True
    assert marks[NEITHER] is False


def test_user_install_only_is_not_installed_again(libflatpak, monkeypatch):
    user_dir = person_dir(libflatpak, monkeypatch)
    deploy(user_dir, USER_ONLY)
    apps = Apps(libflatpak.module.FlatpakBackend())
    with pytest.raises(AppsError, match="already installed"):
        apps.install(USER_ONLY)
    assert libflatpak.log == []
    assert apps.install(NEITHER)["installed"] == NEITHER


def test_app_installed_for_the_user_and_system_wide_is_listed_once(libflatpak, monkeypatch):
    user_dir = person_dir(libflatpak, monkeypatch)
    deploy(user_dir, BOTH)
    libflatpak.inst.installed_refs = [FakeRef(BOTH)]
    apps = Apps(libflatpak.module.FlatpakBackend())
    listed = apps.list_installed()["apps"]
    assert [a["app_id"] for a in listed] == [BOTH]
    assert listed[0]["remote"] == "flathub"  # the system record, with its origin
    with pytest.raises(AppsError, match="already installed"):
        apps.install(BOTH)


def test_describe_of_a_user_installed_app_says_installed(libflatpak, monkeypatch):
    user_dir = person_dir(libflatpak, monkeypatch)
    deploy(user_dir, USER_ONLY)
    entry = Apps(libflatpak.module.FlatpakBackend()).describe(USER_ONLY)
    assert entry["installed"] is True
    assert "Download" not in entry["facts"]


def test_changes_stay_with_the_system_installation(libflatpak, monkeypatch):
    user_dir = person_dir(libflatpak, monkeypatch)
    deploy(user_dir, USER_ONLY)
    libflatpak.inst.installed_refs = [FakeRef(SYSTEM_ONLY)]
    apps = Apps(libflatpak.module.FlatpakBackend())
    with pytest.raises(AppsError, match="not installed"):
        apps.uninstall(USER_ONLY)
    assert apps.update()["updated"] == []
    assert all(op[0] != "install" for op in libflatpak.log)
    assert not any(USER_ONLY in op[-1] for op in libflatpak.log)
    assert (user_dir / "app" / USER_ONLY / "current").exists()


def test_missing_user_folder_keeps_the_system_list(libflatpak, monkeypatch):
    monkeypatch.setenv(ui.USER_DIR_ENV, str(libflatpak.tmp / "no-such-user-dir"))
    libflatpak.inst.installed_refs = [FakeRef(SYSTEM_ONLY)]
    assert ids_of(Apps(libflatpak.module.FlatpakBackend())) == [SYSTEM_ONLY]


def test_runtimes_in_the_user_folder_are_not_listed_as_apps(libflatpak, monkeypatch):
    user_dir = person_dir(libflatpak, monkeypatch)
    deploy(user_dir, "org.gnome.Platform", kind="runtime")
    deploy(user_dir, "org.example.UserOnly.Locale", kind="runtime")
    libflatpak.inst.installed_refs = [FakeRef("org.gnome.Platform", kind=RefKind.RUNTIME)]
    assert ids_of(Apps(libflatpak.module.FlatpakBackend())) == []


def test_hostile_user_folder_does_not_break_the_list(libflatpak, monkeypatch):
    user_dir = person_dir(libflatpak, monkeypatch)
    (user_dir / "app").write_text("not a folder")
    libflatpak.inst.installed_refs = [FakeRef(SYSTEM_ONLY)]
    assert ids_of(Apps(libflatpak.module.FlatpakBackend())) == [SYSTEM_ONLY]
