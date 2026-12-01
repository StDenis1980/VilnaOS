#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_thirdparty_repos.py.

Every test writes a small tree (a zypp repo, a KIWI image, a packages.yaml,
a pattern spec, a pin script or a Flatpak manifest) into a temporary folder
and checks it the way ``check_files()`` / ``main()`` do.

Run: python3 tools/test_check_thirdparty_repos.py
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_thirdparty_repos as ct  # noqa: E402

REPO = "obs/packages/Vendor-release/vendor.repo"
KEY = "obs/packages/Vendor-release/vendor.asc"
SPEC = "obs/packages/Vendor-release/Vendor-release.spec"
YAML = "image/packages.yaml"
COMPOSITION = "image/docs/composition.md"
KIWI = "obs/images/Demo/Demo.kiwi"
PATTERN = "obs/packages/patterns-vilna/patterns-vilna.spec"
MANIFEST = "thirdparty/demo/io.github.stdenis1980.Demo.yml"
PINS = "tools/cursor_apps.py"

GOOD_FP = "31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE"
GOOD_SHA = "a" * 64
GOOD_SIZE = "12345"
GOOD_URL = "https://downloads.example.com/app.deb"


def zypp(
    *,
    url: str = "https://download.example.com/repo/",
    gpgcheck: str | None = "1",
    gpgkey: str | None = "file:///usr/lib/rpm/gnupg/keys/gpg-pubkey-06386694.asc",
    enabled: str = "1",
    extra: str = "",
    header: str = "[vendor]",
) -> str:
    lines = [header, "name=Vendor", f"baseurl={url}"]
    if gpgcheck is not None:
        lines.append(f"gpgcheck={gpgcheck}")
    if gpgkey is not None:
        lines.append(f"gpgkey={gpgkey}")
    lines.append(f"enabled={enabled}")
    if extra:
        lines.append(extra.rstrip())
    return "\n".join(lines) + "\n"


def spec_with_key() -> str:
    return (
        "Name:           Vendor-release\nVersion:        1\n"
        "License:        GPL-3.0-or-later\n"
        "Source1:        vendor.repo\nSource2:        vendor.asc\n"
        "# fingerprint 0DC0 DF20 38AD A1C1 ABFD 2A67 D5CA DF01 0638 6694\n"
        "%description\nD.\n%install\n"
        "install -D -m 0644 %{SOURCE1} %{buildroot}%{_sysconfdir}/zypp/repos.d/vendor.repo\n"
        "install -D -m 0644 %{SOURCE2} "
        "%{buildroot}%{_prefix}/lib/rpm/gnupg/keys/gpg-pubkey-06386694.asc\n"
        "%files\n/a\n%changelog\n"
    )


def kiwi(
    *,
    packages: str = '<package name="kernel-default"/>',
    repository: str = '<repository type="rpm-md"><source path="obsrepositories:/"/></repository>',
    signatures: str = "<rpm-check-signatures>true</rpm-check-signatures>",
) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<image schemaversion="7.6" name="Demo">\n'
        "  <description type='system'><author>A</author></description>\n"
        f"  <preferences><version>0.0.1</version>{signatures}"
        "<type image='oem'/></preferences>\n"
        f"  {repository}\n"
        f'  <packages type="image">{packages}</packages>\n'
        "</image>\n"
    )


def packages_yaml(*names: str, allow: list[str] | None = None) -> str:
    body = "vilna:\n  packages:\n"
    for name in names or ("vilna-tool",):
        body += f"    - {{name: {name}, license: GPL-3.0-or-later, status: obs}}\n"
    if allow is not None:
        body += "allowed_closed_drivers:\n"
        for item in allow:
            body += f"  - {item}\n"
    return body


def pattern_spec(*requires: str) -> str:
    req = "".join(f"Requires:       {name}\n" for name in requires)
    return (
        "Name:           patterns-vilna\nVersion:        1\n"
        "License:        GPL-3.0-or-later\n%description\nD.\n\n"
        f"%package base\nSummary: Base\nProvides: pattern() = vilna_base\n{req}"
        "%description base\nB.\n%files base\n%changelog\n"
    )


def manifest(*sources: str) -> str:
    body = "\n".join(sources)
    return "id: io.github.stdenis1980.Demo\nmodules:\n  - name: demo\n    sources:\n" + body + "\n"


def extra_data(
    *,
    url: str = GOOD_URL,
    sha256: str | None = GOOD_SHA,
    size: str | None = GOOD_SIZE,
    extra: str = "",
) -> str:
    lines = [f"      - type: extra-data\n        url: {url}"]
    if sha256 is not None:
        lines.append(f"        sha256: {sha256}")
    if size is not None:
        lines.append(f"        size: {size}")
    if extra:
        lines.append(extra)
    return "\n".join(lines)


def pins(
    *,
    repo: str = "https://downloads.example.com/apt",
    key_url: str = "https://downloads.example.com/key.asc",
    fingerprint: str | None = GOOD_FP,
) -> str:
    text = f'REPO = "{repo}"\nKEY_URL = "{key_url}"\n'
    if fingerprint is not None:
        text += f'KEY_FINGERPRINT = "{fingerprint}"\n'
    return text


def tree(**overrides: str | None) -> dict[str, str | None]:
    """A good tree: signed https repo, official KIWI source, pins and extra-data."""
    files: dict[str, str | None] = {
        REPO: zypp(),
        KEY: "-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nmQEN\n-----END PGP PUBLIC KEY BLOCK-----\n",
        SPEC: spec_with_key(),
        YAML: packages_yaml("vilna-tool", "fprintd", "libfprint-2-2"),
        COMPOSITION: "# Composition\n\nNo closed drivers.\n",
        KIWI: kiwi(),
        PATTERN: pattern_spec("fprintd", "libfprint-2-2"),
        MANIFEST: manifest(extra_data()),
        PINS: pins(),
    }
    files.update(overrides)
    return files


def problems_of(files: dict[str, str | None]) -> list[ct.Problem]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tracked: list[str] = []
        for rel, text in files.items():
            if text is None:
                continue
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            tracked.append(rel)
        return ct.check_files(root, tracked)[0]


def errors_of(files: dict[str, str | None]) -> list[str]:
    return [str(p) for p in problems_of(files) if not p.warning]


def warnings_of(files: dict[str, str | None]) -> list[str]:
    return [str(p) for p in problems_of(files) if p.warning]


def checked_of(files: dict[str, str | None]) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tracked: list[str] = []
        for rel, text in files.items():
            if text is None:
                continue
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            tracked.append(rel)
        return ct.check_files(root, tracked)[1]


class GoodTree(unittest.TestCase):
    def test_good_tree_is_clean(self) -> None:
        self.assertEqual(errors_of(tree()), [])
        self.assertEqual(warnings_of(tree()), [])

    def test_open_fingerprint_packages_are_not_closed_drivers(self) -> None:
        self.assertFalse(ct.is_closed_driver("libfprint-2-2"))
        self.assertFalse(ct.is_closed_driver("fprintd"))
        self.assertFalse(ct.is_closed_driver("fprintd-pam"))
        self.assertFalse(ct.is_closed_driver("nvidia-open-driver-G06-signed-kmp-default"))
        self.assertFalse(ct.is_closed_driver("vilna-tool"))

    def test_closed_driver_patterns(self) -> None:
        self.assertTrue(ct.is_closed_driver("libfprint-2-tod"))
        self.assertTrue(ct.is_closed_driver("libfprint-2-tod1-goodix"))
        self.assertTrue(ct.is_closed_driver("libfprint-tod"))
        self.assertTrue(ct.is_closed_driver("nvidia-video-G06"))
        self.assertTrue(ct.is_closed_driver("nvidia-gl-G06"))
        self.assertTrue(ct.is_closed_driver("x11-video-nvidiaG06"))
        self.assertTrue(ct.is_closed_driver("broadcom-wl"))
        self.assertTrue(ct.is_closed_driver("broadcom-wl-kmp-default"))
        self.assertTrue(ct.is_closed_driver("intel-ipu6-proprietary"))
        self.assertTrue(ct.is_closed_driver("ipu6-camera-bins"))


class ZyppRepo(unittest.TestCase):
    def test_http_baseurl_is_an_error(self) -> None:
        found = errors_of(tree(**{REPO: zypp(url="http://download.example.com/repo/")}))
        self.assertTrue(any("https://" in m and REPO in m for m in found), found)

    def test_ftp_baseurl_is_an_error(self) -> None:
        found = errors_of(tree(**{REPO: zypp(url="ftp://download.example.com/repo/")}))
        self.assertTrue(any("https://" in m for m in found), found)

    def test_credentials_in_url_are_an_error(self) -> None:
        found = errors_of(
            tree(**{REPO: zypp(url="https://user:secret@download.example.com/repo/")})
        )
        self.assertTrue(any("user name or password" in m for m in found), found)

    def test_missing_gpgcheck_is_an_error(self) -> None:
        found = errors_of(tree(**{REPO: zypp(gpgcheck=None)}))
        self.assertTrue(any("gpgcheck=1" in m and REPO in m for m in found), found)

    def test_gpgcheck_zero_is_an_error(self) -> None:
        found = errors_of(tree(**{REPO: zypp(gpgcheck="0")}))
        self.assertTrue(any("gpgcheck=1" in m for m in found), found)

    def test_gpgcheck_false_is_an_error(self) -> None:
        found = errors_of(tree(**{REPO: zypp(gpgcheck="false")}))
        self.assertTrue(any("gpgcheck=1" in m for m in found), found)

    def test_missing_gpgkey_is_an_error(self) -> None:
        found = errors_of(tree(**{REPO: zypp(gpgkey=None)}))
        self.assertTrue(any("gpgkey or signed-by" in m for m in found), found)

    def test_key_file_missing_from_the_tree_is_an_error(self) -> None:
        found = errors_of(tree(**{KEY: None, SPEC: None}))
        self.assertTrue(any("not in the repository" in m and REPO in m for m in found), found)

    def test_metalink_https_is_accepted(self) -> None:
        text = (
            "[vendor]\nname=Vendor\n"
            "metalink=https://download.example.com/metalink\n"
            "gpgcheck=1\n"
            "gpgkey=file:///usr/lib/rpm/gnupg/keys/gpg-pubkey-06386694.asc\n"
        )
        self.assertEqual(errors_of(tree(**{REPO: text})), [])

    def test_signed_by_is_accepted(self) -> None:
        text = zypp(gpgkey=None, extra="signed-by=/usr/lib/rpm/gnupg/keys/gpg-pubkey-06386694.asc")
        # signed-by without file:// is a local path; the basename must exist or a
        # sibling key is present (vendor.asc is in the same folder).
        self.assertEqual(
            [m for m in errors_of(tree(**{REPO: text})) if "gpgkey" in m or "signing key" in m],
            [],
        )

    def test_repo_gpgcheck_key_is_parsed(self) -> None:
        text = zypp(extra="repo_gpgcheck=1")
        # Underscores in keys must not be a format error.
        self.assertFalse(any("not a Key=Value" in m for m in errors_of(tree(**{REPO: text}))))

    def test_duplicate_group_is_an_error(self) -> None:
        text = zypp() + zypp()
        self.assertTrue(any("repeated" in m for m in errors_of(tree(**{REPO: text}))))

    def test_empty_repo_file_is_an_error(self) -> None:
        self.assertTrue(
            any("no repository group" in m for m in errors_of(tree(**{REPO: "# only\n"})))
        )

    def test_disabled_repo_still_needs_signing(self) -> None:
        found = errors_of(tree(**{REPO: zypp(gpgcheck="0", enabled="0")}))
        self.assertTrue(any("gpgcheck=1" in m for m in found), found)


class KiwiRepos(unittest.TestCase):
    def test_obsrepositories_are_not_third_party(self) -> None:
        self.assertEqual(
            [m for m in errors_of(tree()) if "obsrepositories" in m or KIWI in m and "https" in m],
            [],
        )

    def test_external_http_repository_is_an_error(self) -> None:
        repo = '<repository type="rpm-md"><source path="http://vendor.example/repo"/></repository>'
        found = errors_of(tree(**{KIWI: kiwi(repository=repo)}))
        self.assertTrue(any(KIWI in m and "https://" in m for m in found), found)

    def test_external_https_repository_needs_a_key(self) -> None:
        repo = '<repository type="rpm-md"><source path="https://vendor.example/repo"/></repository>'
        found = errors_of(tree(**{KIWI: kiwi(repository=repo)}))
        self.assertTrue(any("gpgkey or signed-by" in m and KIWI in m for m in found), found)

    def test_external_https_repository_with_gpgkey_is_clean(self) -> None:
        repo = (
            '<repository type="rpm-md" '
            'gpgkey="file:///usr/lib/rpm/gnupg/keys/gpg-pubkey-06386694.asc">'
            '<source path="https://vendor.example/repo"/>'
            "</repository>"
        )
        found = [m for m in errors_of(tree(**{KIWI: kiwi(repository=repo)})) if KIWI in m]
        self.assertEqual(found, [])

    def test_external_repo_with_signatures_off_is_an_error(self) -> None:
        repo = (
            '<repository type="rpm-md" '
            'gpgkey="file:///usr/lib/rpm/gnupg/keys/gpg-pubkey-06386694.asc">'
            '<source path="https://vendor.example/repo"/>'
            "</repository>"
        )
        found = errors_of(
            tree(
                **{
                    KIWI: kiwi(
                        repository=repo,
                        signatures="<rpm-check-signatures>false</rpm-check-signatures>",
                    )
                }
            )
        )
        self.assertTrue(any("rpm-check-signatures" in m for m in found), found)

    def test_internal_obs_with_signatures_off_is_not_an_error(self) -> None:
        found = errors_of(
            tree(**{KIWI: kiwi(signatures="<rpm-check-signatures>false</rpm-check-signatures>")})
        )
        self.assertFalse(any("rpm-check-signatures" in m for m in found), found)

    def test_closed_driver_package_in_kiwi_is_an_error(self) -> None:
        found = errors_of(
            tree(**{KIWI: kiwi(packages='<package name="libfprint-2-tod1-goodix"/>')})
        )
        self.assertTrue(any("libfprint-2-tod1-goodix" in m and KIWI in m for m in found), found)

    def test_malformed_kiwi_is_an_error(self) -> None:
        found = errors_of(tree(**{KIWI: "<not-xml"}))
        self.assertTrue(any("not well-formed XML" in m for m in found), found)

    def test_repository_without_source_is_an_error(self) -> None:
        found = errors_of(tree(**{KIWI: kiwi(repository='<repository type="rpm-md"/>')}))
        self.assertTrue(any("no <source path>" in m for m in found), found)


class ClosedDrivers(unittest.TestCase):
    def test_tod_package_in_packages_yaml_is_an_error(self) -> None:
        found = errors_of(tree(**{YAML: packages_yaml("vilna-tool", "libfprint-2-tod")}))
        self.assertTrue(any("libfprint-2-tod" in m and YAML in m for m in found), found)

    def test_nvidia_closed_package_in_yaml_is_an_error(self) -> None:
        found = errors_of(tree(**{YAML: packages_yaml("nvidia-video-G06")}))
        self.assertTrue(any("nvidia-video-G06" in m for m in found), found)

    def test_broadcom_in_pattern_spec_is_an_error(self) -> None:
        found = errors_of(tree(**{PATTERN: pattern_spec("broadcom-wl-kmp-default")}))
        self.assertTrue(any("broadcom-wl-kmp-default" in m and PATTERN in m for m in found), found)

    def test_allowlist_in_packages_yaml_permits_the_package(self) -> None:
        found = errors_of(
            tree(**{YAML: packages_yaml("libfprint-2-tod", allow=["libfprint-2-tod"])})
        )
        self.assertFalse(any("libfprint-2-tod" in m for m in found), found)

    def test_allowlist_in_composition_permits_the_package(self) -> None:
        doc = "# Composition\n\n## Closed drivers\n\n- `nvidia-video-G06`\n"
        found = errors_of(tree(**{YAML: packages_yaml("nvidia-video-G06"), COMPOSITION: doc}))
        self.assertFalse(any("nvidia-video-G06" in m for m in found), found)

    def test_allowlist_does_not_permit_a_different_package(self) -> None:
        found = errors_of(
            tree(
                **{
                    YAML: packages_yaml(
                        "libfprint-2-tod", "nvidia-video-G06", allow=["nvidia-video-G06"]
                    )
                }
            )
        )
        self.assertTrue(any("libfprint-2-tod" in m for m in found), found)
        self.assertFalse(any("nvidia-video-G06 is a closed driver" in m for m in found), found)

    def test_inline_allowlist(self) -> None:
        text = packages_yaml("libfprint-2-tod") + "allowed_closed_drivers: [libfprint-2-tod]\n"
        self.assertFalse(any("libfprint-2-tod" in m for m in errors_of(tree(**{YAML: text}))))


class ExtraData(unittest.TestCase):
    def test_missing_sha256_is_an_error(self) -> None:
        found = errors_of(tree(**{MANIFEST: manifest(extra_data(sha256=None))}))
        self.assertTrue(any("no sha256" in m and MANIFEST in m for m in found), found)

    def test_missing_size_is_an_error(self) -> None:
        found = errors_of(tree(**{MANIFEST: manifest(extra_data(size=None))}))
        self.assertTrue(any("size in bytes" in m for m in found), found)

    def test_zero_size_is_an_error(self) -> None:
        found = errors_of(tree(**{MANIFEST: manifest(extra_data(size="0"))}))
        self.assertTrue(any("size in bytes" in m for m in found), found)

    def test_uppercase_sha256_is_an_error(self) -> None:
        found = errors_of(tree(**{MANIFEST: manifest(extra_data(sha256="A" * 64))}))
        self.assertTrue(any("64 lowercase hex" in m for m in found), found)

    def test_short_sha256_is_an_error(self) -> None:
        found = errors_of(tree(**{MANIFEST: manifest(extra_data(sha256="abc"))}))
        self.assertTrue(any("64 lowercase hex" in m for m in found), found)

    def test_sha1_is_not_accepted(self) -> None:
        found = errors_of(
            tree(**{MANIFEST: manifest(extra_data(extra="        sha1: " + "a" * 40))})
        )
        self.assertTrue(any("md5 and sha1" in m for m in found), found)

    def test_http_extra_data_url_is_an_error(self) -> None:
        found = errors_of(
            tree(**{MANIFEST: manifest(extra_data(url="http://example.com/app.deb"))})
        )
        self.assertTrue(any("https://" in m and MANIFEST in m for m in found), found)

    def test_quoted_sha256_is_accepted(self) -> None:
        src = extra_data(sha256=f'"{GOOD_SHA}"')
        self.assertFalse(any("sha256" in m for m in errors_of(tree(**{MANIFEST: manifest(src)}))))

    def test_file_sources_are_ignored(self) -> None:
        src = "      - type: file\n        path: launch.sh\n"
        self.assertFalse(
            any("extra-data" in m for m in errors_of(tree(**{MANIFEST: manifest(src)})))
        )

    def test_json_manifest_extra_data(self) -> None:
        path = "thirdparty/demo/io.github.stdenis1980.Demo.json"
        text = (
            '{"id": "io.github.stdenis1980.Demo", "modules": [{"name": "d", "sources": '
            '[{"type": "extra-data", "url": "' + GOOD_URL + '", "sha256": "' + GOOD_SHA + '"}]}]}'
        )
        found = errors_of(tree(**{MANIFEST: None, path: text}))
        self.assertTrue(any("size in bytes" in m for m in found), found)


class PinScripts(unittest.TestCase):
    def test_http_repo_is_an_error(self) -> None:
        found = errors_of(tree(**{PINS: pins(repo="http://downloads.example.com/apt")}))
        self.assertTrue(any("https://" in m and PINS in m for m in found), found)

    def test_http_key_url_is_an_error(self) -> None:
        found = errors_of(tree(**{PINS: pins(key_url="http://downloads.example.com/key.asc")}))
        self.assertTrue(any("https://" in m and "KEY_URL" in m for m in found), found)

    def test_missing_fingerprint_is_an_error(self) -> None:
        found = errors_of(tree(**{PINS: pins(fingerprint=None)}))
        self.assertTrue(any("KEY_FINGERPRINT" in m for m in found), found)

    def test_short_fingerprint_is_an_error(self) -> None:
        found = errors_of(tree(**{PINS: pins(fingerprint="ABCD")}))
        self.assertTrue(any("40 hexadecimal" in m for m in found), found)

    def test_apt_repo_constants_are_read(self) -> None:
        text = (
            'APT_REPO = "https://downloads.example.com/aptrepo"\n'
            'APT_KEY_URL = "https://downloads.example.com/keys/vendor.asc"\n'
            f'APT_KEY_FINGERPRINT = "{GOOD_FP}"\n'
        )
        self.assertEqual([m for m in errors_of(tree(**{PINS: text})) if PINS in m], [])

    def test_dotted_assignment_is_read(self) -> None:
        text = (
            'cd.REPO = "https://windsurf-stable.example.com/apt"\n'
            'cd.KEY_URL = "https://windsurf-stable.example.com/key.gpg"\n'
            f'cd.KEY_FINGERPRINT = "{GOOD_FP}"\n'
        )
        path = "tools/devin_desktop.py"
        self.assertEqual([m for m in errors_of(tree(**{path: text})) if path in m], [])


class ReadErrors(unittest.TestCase):
    def test_missing_file_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            problems, _ = ct.check_files(root, [YAML])
            self.assertTrue(any("cannot read" in p.message for p in problems))

    def test_non_utf8_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / YAML
            path.parent.mkdir(parents=True)
            path.write_bytes(b"vilna:\n  packages:\n    - {name: \xff}\n")
            problems, _ = ct.check_files(root, [YAML])
            self.assertTrue(any("UTF-8" in p.message for p in problems))

    def test_symlink_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target.yaml"
            target.write_text(packages_yaml(), encoding="utf-8")
            link = root / YAML
            link.parent.mkdir(parents=True)
            link.symlink_to(target)
            problems, _ = ct.check_files(root, [YAML])
            self.assertTrue(any("symbolic link" in p.message for p in problems))

    def test_bom_is_a_warning_and_the_file_is_still_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / YAML
            path.parent.mkdir(parents=True)
            path.write_text("\ufeff" + packages_yaml("vilna-tool"), encoding="utf-8")
            problems, _ = ct.check_files(root, [YAML])
            self.assertTrue(any("byte order mark" in p.message and p.warning for p in problems))
            self.assertFalse(any(not p.warning for p in problems))

    def test_nul_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / YAML
            path.parent.mkdir(parents=True)
            path.write_bytes(b"name: vilna-tool\0more")
            problems, _ = ct.check_files(root, [YAML])
            self.assertTrue(any("UTF-8" in p.message for p in problems))


class ClassifyAndHelpers(unittest.TestCase):
    def test_classify_known_paths(self) -> None:
        self.assertEqual(ct.classify("image/packages.yaml"), "packages")
        self.assertEqual(ct.classify("obs/images/Vilna/Vilna.kiwi"), "kiwi")
        self.assertEqual(ct.classify("obs/packages/Vilna-release/vilna.repo"), "zypp")
        self.assertEqual(ct.classify("obs/packages/patterns-vilna/patterns-vilna.spec"), "pattern")
        self.assertEqual(ct.classify("tools/cursor_apps.py"), "pins")
        self.assertEqual(ct.classify("tools/devin_desktop.py"), "pins")
        self.assertEqual(ct.classify("tools/claude_desktop.py"), "pins")
        self.assertEqual(
            ct.classify("thirdparty/cursor/io.github.stdenis1980.Cursor.yml"), "manifest"
        )
        self.assertEqual(ct.classify("README.md"), None)

    def test_normalise_fingerprint_strips_spaces(self) -> None:
        spaced = "0DC0 DF20 38AD A1C1 ABFD 2A67 D5CA DF01 0638 6694"
        self.assertEqual(
            ct.normalise_fingerprint(spaced), "0dc0df2038ada1c1abfd2a67d5cadf0106386694"
        )

    def test_git_sha_in_url_is_not_a_fingerprint(self) -> None:
        text = "url: https://example.com/production/0925c4b8226c56947c43f0b555fb98e187a7e029/linux/x.deb\n"
        self.assertEqual(ct.fingerprints_in(text), set())

    def test_real_fingerprint_is_collected(self) -> None:
        text = f'KEY_FINGERPRINT = "{GOOD_FP}"\n'
        self.assertEqual(ct.fingerprints_in(text), {GOOD_FP.lower()})

    def test_https_gpgkey_needs_a_local_fingerprint_or_copy(self) -> None:
        text = zypp(gpgkey="https://download.example.com/keys/vendor.asc")
        # The good tree has vendor.asc in the same folder, so this is accepted
        # as a copy? The URL basename is vendor.asc, which is in by_name. Clean.
        self.assertEqual(
            [m for m in errors_of(tree(**{REPO: text})) if "signing key" in m or "gpgkey" in m],
            [],
        )

    def test_https_gpgkey_without_a_copy_or_fingerprint_is_an_error(self) -> None:
        text = zypp(gpgkey="https://download.example.com/keys/other.asc")
        found = errors_of(tree(**{REPO: text, KEY: None, SPEC: None}))
        self.assertTrue(any("not in the repository" in m for m in found), found)

    def test_key_resolved_through_the_spec_install_path(self) -> None:
        # No sidecar name match: the key file is named differently than gpg-pubkey-*.
        # The spec maps the file:// path to vendor.asc.
        self.assertEqual(errors_of(tree()), [])


class MainAndTracking(unittest.TestCase):
    def test_help_returns_zero(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code = ct.main(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("usage:", buf.getvalue())

    def test_unknown_flag_returns_two(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(ct.main(["--nope"]), 2)

    def test_no_files_returns_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path.cwd()
            try:
                os.chdir(tmp)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    code = ct.main(["README.md"])
            finally:
                os.chdir(cwd)
        self.assertEqual(code, 2)
        self.assertIn("no third-party", buf.getvalue())

    def test_main_on_a_temp_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = tree()
            for rel, text in files.items():
                if text is None:
                    continue
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            cwd = Path.cwd()
            try:
                os.chdir(root)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    code = ct.main(sorted(files))
            finally:
                os.chdir(cwd)
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("0 errors", buf.getvalue())

    def test_main_reports_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = tree(**{YAML: packages_yaml("libfprint-2-tod")})
            for rel, text in files.items():
                if text is None:
                    continue
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            cwd = Path.cwd()
            try:
                os.chdir(root)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    code = ct.main([YAML])
            finally:
                os.chdir(cwd)
        self.assertEqual(code, 1, buf.getvalue())
        self.assertIn("libfprint-2-tod", buf.getvalue())

    def test_tracked_files_on_this_repo(self) -> None:
        found = ct.tracked_files(ROOT)
        self.assertIn("image/packages.yaml", found)
        self.assertIn("obs/packages/Vilna-release/vilna.repo", found)
        self.assertIn("tools/cursor_apps.py", found)
        self.assertIn("thirdparty/cursor/io.github.stdenis1980.Cursor.yml", found)

    def test_main_on_this_repo(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = ct.main([])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("0 errors", buf.getvalue())

    def test_legacy_downgrade(self) -> None:
        problem = ct.Problem(
            "a.yaml", "package libfprint-2-tod is a closed driver", rule="closed-driver"
        )
        saved = ct.LEGACY
        try:
            ct.LEGACY = frozenset({("a.yaml", "closed-driver")})
            down = ct.downgrade(problem)
            self.assertTrue(down.warning)
            stale = ct.stale_legacy([])
            self.assertEqual(len(stale), 1)
            self.assertTrue(stale[0].warning)
        finally:
            ct.LEGACY = saved


class ProblemFormat(unittest.TestCase):
    def test_str_format(self) -> None:
        self.assertEqual(str(ct.Problem("a.yml", "missing sha256")), "a.yml: missing sha256")
        self.assertEqual(
            str(ct.Problem("a.yml", "old", warning=True)),
            "a.yml: warning: old",
        )


if __name__ == "__main__":
    unittest.main()
