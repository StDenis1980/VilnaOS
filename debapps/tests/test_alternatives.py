# SPDX-License-Identifier: GPL-3.0-or-later
import gzip

from vilna_deb import alternatives


def catalogue(root, remote, ids, arch="x86_64"):
    folder = root / "appstream" / remote / arch / "active"
    folder.mkdir(parents=True)
    body = "".join(f"<component><id>{i}</id></component>" for i in ids)
    (folder / "appstream.xml.gz").write_bytes(
        gzip.compress(f"<components>{body}</components>".encode())
    )


def test_a_program_the_catalogue_lists_is_suggested(tmp_path):
    catalogue(tmp_path, "flathub", ["com.google.Chrome"])
    s = alternatives.suggest("google-chrome-stable", [tmp_path], "x86_64")
    assert s is not None and s.app_id == "com.google.Chrome" and not s.installed
    assert s.uri == "appstream://com.google.Chrome"


def test_nothing_is_suggested_when_the_catalogue_does_not_list_it(tmp_path):
    catalogue(tmp_path, "flathub", ["org.other.App"])
    assert alternatives.suggest("google-chrome-stable", [tmp_path], "x86_64") is None


def test_a_vilna_wrapper_is_suggested_only_once_published(tmp_path):
    assert alternatives.suggest("cursor", [tmp_path], "x86_64") is None
    catalogue(tmp_path, "vilna", ["io.github.stdenis1980.Cursor"])
    assert alternatives.suggest("cursor", [tmp_path], "x86_64") is not None


def test_without_any_catalogue_flathub_is_trusted(tmp_path):
    assert alternatives.suggest("zoom", [tmp_path], "x86_64").app_id == "us.zoom.Zoom"


def test_an_installed_flatpak_is_reported_as_installed(tmp_path):
    (tmp_path / "app" / "us.zoom.Zoom").mkdir(parents=True)
    catalogue(tmp_path, "flathub", [])
    assert alternatives.suggest("zoom", [tmp_path], "x86_64").installed


def test_unknown_packages_and_parts_of_vilna():
    assert alternatives.suggest("not-a-known-package", []) is None
    assert alternatives.in_vilna("tailscale") == "Tailscale"
    assert alternatives.in_vilna("example") is None
