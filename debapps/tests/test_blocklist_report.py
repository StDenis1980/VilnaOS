# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/blocklist_report.py: a local Packages file, no network."""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
SRC = ROOT / "src"
for _p in (str(SRC), str(TOOLS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import blocklist_report as report  # noqa: E402

from vilna_deb import alternatives, checks  # noqa: E402


def stanza(
    name: str = "hello",
    version: str = "1.0",
    arch: str = "amd64",
    *,
    essential: str | None = None,
    priority: str | None = None,
    section: str = "utils",
    depends: str = "",
    description: str = "A sample program\n Extended description.",
    extra: str = "",
) -> str:
    lines = [
        f"Package: {name}",
        f"Version: {version}",
        f"Architecture: {arch}",
        f"Section: {section}",
        "Maintainer: Example <ex@example.org>",
    ]
    if essential is not None:
        lines.append(f"Essential: {essential}")
    if priority is not None:
        lines.append(f"Priority: {priority}")
    if depends:
        lines.append(f"Depends: {depends}")
    lines.append(f"Description: {description}")
    if extra:
        lines.append(extra.rstrip("\n"))
    return "\n".join(lines) + "\n"


def packages(*blocks: str) -> str:
    return "\n".join(blocks) + "\n"


def write_packages(path: Path, text: str, *, gz: bool = False) -> Path:
    data = text.encode("utf-8")
    if gz:
        path.write_bytes(gzip.compress(data))
    else:
        path.write_bytes(data)
    return path


def built(text: str, machine: str = "x86_64") -> report.Report:
    return report.build_report(text, "Packages", machine)


def names(rep: report.Report) -> list[str]:
    return [row.name for row in rep.blocked]


def reasons(rep: report.Report, name: str) -> tuple[str, ...]:
    for row in rep.blocked:
        if row.name == name:
            return row.reasons
    raise AssertionError(f"{name} was not blocked")


FIXTURE = packages(
    stanza("hello", description="A greeting"),
    stanza("libc6", essential="yes", priority="required", section="libs"),
    stanza("apt", priority="required"),
    stanza("libgcc-s1", priority="required", section="libs"),
    stanza("firefox", arch="amd64"),
    stanza("vlc", arch="arm64"),
    stanza("coreutils", essential="Yes", priority="required"),
    stanza("unusual", arch="all"),
)


# --- blocks that vilna-deb already applies ---------------------------------


def test_essential_yes_is_blocked():
    rep = built(packages(stanza("bash", essential="yes", priority="required")))
    assert names(rep) == ["bash"]
    assert "essential" in reasons(rep, "bash")
    assert "system" in reasons(rep, "bash")


def test_essential_is_case_insensitive_like_vilna_deb():
    rep = built(packages(stanza("dash", essential="YES")))
    assert names(rep) == ["dash"]
    assert reasons(rep, "dash") == ("essential",)


def test_essential_no_is_not_blocked():
    rep = built(packages(stanza("hello", essential="no")))
    assert names(rep) == []


def test_system_list_name_is_blocked_without_essential():
    rep = built(packages(stanza("apt")))
    assert names(rep) == ["apt"]
    assert reasons(rep, "apt") == ("system",)


def test_every_system_package_name_is_blocked():
    text = packages(*(stanza(name) for name in sorted(checks.SYSTEM_PACKAGES)))
    rep = built(text)
    assert set(names(rep)) == set(checks.SYSTEM_PACKAGES)
    assert all("system" in row.reasons for row in rep.blocked)


def test_foreign_architecture_is_blocked():
    rep = built(packages(stanza("hello", arch="arm64")), machine="x86_64")
    assert names(rep) == ["hello"]
    assert reasons(rep, "hello") == ("architecture",)


def test_architecture_all_fits_any_machine():
    rep = built(packages(stanza("hello", arch="all")), machine="x86_64")
    assert names(rep) == []
    rep = built(packages(stanza("hello", arch="all")), machine="aarch64")
    assert names(rep) == []


def test_matching_architecture_is_not_blocked():
    rep = built(packages(stanza("hello", arch="amd64")), machine="x86_64")
    assert names(rep) == []
    rep = built(packages(stanza("hello", arch="arm64")), machine="aarch64")
    assert names(rep) == []


def test_aarch64_host_blocks_amd64_package():
    rep = built(packages(stanza("hello", arch="amd64")), machine="aarch64")
    assert reasons(rep, "hello") == ("architecture",)


def test_several_reasons_on_one_package():
    rep = built(
        packages(stanza("libc6", arch="arm64", essential="yes")),
        machine="x86_64",
    )
    assert reasons(rep, "libc6") == ("architecture", "essential", "system")


def test_ordinary_program_is_not_blocked():
    rep = built(packages(stanza("ripgrep", section="utils")))
    assert rep.read == 1
    assert names(rep) == []


def test_driver_warning_is_not_a_block():
    rep = built(packages(stanza("wire-mod", depends="dkms (>= 2)", section="kernel")))
    assert names(rep) == []


def test_kernel_section_is_not_a_block():
    rep = built(packages(stanza("some-module", section="contrib/kernel")))
    assert names(rep) == []


# --- Priority: required is recorded, not invented as a rule ----------------


def test_priority_required_alone_is_a_block():
    """vilna-deb refuses Priority: required: a base-system library (Denys, 30.11.2026)."""
    rep = built(packages(stanza("libgcc-s1", priority="required")))
    assert names(rep) == ["libgcc-s1"]
    assert reasons(rep, "libgcc-s1") == ("required",)
    assert rep.priority_required == 1
    assert rep.priority_required_not_blocked == 0


def test_priority_required_essential_is_blocked_for_essential():
    rep = built(packages(stanza("base-files", essential="yes", priority="required")))
    assert "essential" in reasons(rep, "base-files")
    assert "required" in reasons(rep, "base-files")
    assert rep.priority_required == 1
    assert rep.priority_required_not_blocked == 0


def test_priority_important_is_ignored():
    rep = built(packages(stanza("hello", priority="important")))
    assert names(rep) == []
    assert rep.priority_required == 0


# --- popular programs ------------------------------------------------------


def test_popular_program_on_this_arch_is_not_blocked():
    assert "firefox" in alternatives.STORE
    rep = built(packages(stanza("firefox", arch="amd64")), machine="x86_64")
    assert rep.popular_in_file == ("firefox",)
    assert rep.popular_blocked == ()
    assert names(rep) == []


def test_popular_program_for_another_arch_is_blocked():
    rep = built(packages(stanza("vlc", arch="arm64")), machine="x86_64")
    assert rep.popular_in_file == ("vlc",)
    assert rep.popular_blocked == ("vlc",)
    assert reasons(rep, "vlc") == ("architecture",)


def test_popular_names_come_from_alternatives_not_a_copy(monkeypatch):
    monkeypatch.setattr(alternatives, "STORE", {"made-up-app": ("x.y", "flathub")})
    monkeypatch.setattr(alternatives, "IN_VILNA", {"already-here": "Already"})
    assert report.popular_names() == frozenset({"made-up-app", "already-here"})
    rep = built(
        packages(stanza("made-up-app", arch="arm64"), stanza("other")),
        machine="x86_64",
    )
    assert rep.popular_known == 2
    assert rep.popular_in_file == ("made-up-app",)
    assert rep.popular_blocked == ("made-up-app",)


def test_in_vilna_names_count_as_popular():
    assert "keepassxc" in alternatives.IN_VILNA
    rep = built(packages(stanza("keepassxc")))
    assert "keepassxc" in rep.popular_in_file
    assert rep.popular_blocked == ()


def test_popular_known_matches_imported_tables():
    expected = len(set(alternatives.STORE) | set(alternatives.IN_VILNA))
    assert report.popular_names() == frozenset(alternatives.STORE) | frozenset(
        alternatives.IN_VILNA
    )
    rep = built(packages(stanza("hello")))
    assert rep.popular_known == expected
    assert expected > 0


def test_fixture_counts_popular_and_blocks():
    rep = built(FIXTURE, machine="x86_64")
    assert "firefox" in rep.popular_in_file
    assert "vlc" in rep.popular_in_file
    assert rep.popular_blocked == ("vlc",)
    assert "libc6" in names(rep)
    assert "apt" in names(rep)
    assert "coreutils" in names(rep)
    assert "hello" not in names(rep)
    assert "libgcc-s1" in names(rep)
    assert "unusual" not in names(rep)
    assert "firefox" not in names(rep)


# --- rules are imported from checks ---------------------------------------


def test_system_list_is_the_live_checks_set(monkeypatch):
    monkeypatch.setattr(checks, "SYSTEM_PACKAGES", frozenset({"only-here"}))
    rep = built(packages(stanza("only-here"), stanza("apt")))
    assert names(rep) == ["only-here"]
    assert reasons(rep, "only-here") == ("system",)


def test_block_decision_uses_review(monkeypatch):
    def fake_review(pkg, machine=None):
        if pkg.name == "custom-block":
            return [checks.Finding("block", "blocked for a test")]
        return []

    monkeypatch.setattr(checks, "review", fake_review)
    rep = built(packages(stanza("custom-block"), stanza("apt")))
    assert names(rep) == ["custom-block"]
    assert reasons(rep, "custom-block") == ("other",)


# --- parsing a Packages file ----------------------------------------------


def test_several_stanzas_are_all_read():
    text = packages(stanza("a"), stanza("b"), stanza("c"))
    rep = built(text)
    assert rep.read == 3


def test_continuation_lines_in_description_are_not_new_stanzas():
    text = stanza(
        "hello",
        description="A program\n that continues\n .\n and has a second paragraph.",
    )
    rep = built(packages(text))
    assert rep.read == 1
    assert names(rep) == []
    assert rep.parse_errors == []


def test_crlf_and_blank_lines_between_stanzas():
    text = stanza("libc6", essential="yes") + "\r\n" + stanza("hello")
    rep = built(text.replace("\n", "\r\n"))
    assert rep.read == 2
    assert names(rep) == ["libc6"]


def test_damaged_stanza_is_listed_and_others_are_kept():
    text = packages(stanza("hello"), "This is not a field\n", stanza("apt"))
    rep = built(text)
    assert "apt" in names(rep)
    assert rep.read == 2
    assert len(rep.parse_errors) == 1
    assert "Packages:" in rep.parse_errors[0]
    assert "damaged" in rep.parse_errors[0]


def test_missing_architecture_is_not_reviewed():
    text = "Package: hello\nVersion: 1.0\nDescription: x\n\n" + stanza("apt")
    rep = built(text)
    assert rep.read == 1
    assert names(rep) == ["apt"]
    assert any("missing Package, Version or Architecture" in e for e in rep.parse_errors)


def test_filename_and_checksum_fields_are_ignored():
    extra = "Filename: pool/main/h/hello_1.0_amd64.deb\nSHA256: abc\nMD5sum: def"
    text = packages(stanza("hello", extra=extra))
    rep = built(text)
    assert rep.read == 1
    assert names(rep) == []


def test_duplicate_package_versions_are_both_reported():
    text = packages(
        stanza("hello", version="1", arch="arm64"),
        stanza("hello", version="2", arch="arm64"),
    )
    rep = built(text, machine="x86_64")
    assert [(r.name, r.version) for r in rep.blocked] == [("hello", "1"), ("hello", "2")]


def test_blocked_rows_are_sorted_by_name():
    text = packages(
        stanza("zsh", arch="arm64"),
        stanza("apt"),
        stanza("libc6", essential="yes"),
    )
    rep = built(text, machine="x86_64")
    assert names(rep) == ["apt", "libc6", "zsh"]


# --- files, gzip, CLI ------------------------------------------------------


def test_plain_file_roundtrip(tmp_path: Path):
    path = write_packages(tmp_path / "Packages", FIXTURE)
    rep = report.build_from_path(str(path), "x86_64")
    assert rep.read == 8
    assert "vlc" in rep.popular_blocked
    assert "libc6" in names(rep)


def test_gzip_packages_are_read(tmp_path: Path):
    path = write_packages(tmp_path / "Packages.gz", FIXTURE, gz=True)
    rep = report.build_from_path(str(path), "x86_64")
    assert rep.read == 8
    assert "apt" in names(rep)


def test_gzip_magic_is_enough_without_gz_suffix(tmp_path: Path):
    path = write_packages(tmp_path / "Packages", FIXTURE, gz=True)
    rep = report.build_from_path(str(path), "x86_64")
    assert rep.read == 8


def test_damaged_gzip_is_an_error(tmp_path: Path):
    path = tmp_path / "Packages.gz"
    path.write_bytes(b"\x1f\x8b" + b"not-gzip")
    with pytest.raises(report.ReportError, match="gzip file is damaged"):
        report.build_from_path(str(path), "x86_64")


def test_missing_file_is_an_error(tmp_path: Path):
    missing = tmp_path / "no-such-Packages"
    with pytest.raises(report.ReportError, match="cannot be read"):
        report.build_from_path(str(missing), "x86_64")
    assert report.main([str(missing)]) == 1


def test_directory_is_an_error(tmp_path: Path):
    d = tmp_path / "Packages"
    d.mkdir()
    with pytest.raises(report.ReportError, match="directory"):
        report.build_from_path(str(d), "x86_64")
    assert report.main([str(d)]) == 1


def test_empty_file_is_an_error(tmp_path: Path):
    path = write_packages(tmp_path / "Packages", "")
    with pytest.raises(report.ReportError, match="no package stanzas"):
        report.build_from_path(str(path), "x86_64")


def test_only_damaged_stanzas_are_an_error(tmp_path: Path):
    path = write_packages(tmp_path / "Packages", "Not a field at all\n\nAlso bad\n")
    with pytest.raises(report.ReportError, match="no usable package"):
        report.build_from_path(str(path), "x86_64")


def test_not_utf8_is_an_error(tmp_path: Path):
    path = tmp_path / "Packages"
    path.write_bytes(b"Package: caf\xe9\nVersion: 1\nArchitecture: all\n")
    with pytest.raises(report.ReportError, match="not UTF-8"):
        report.build_from_path(str(path), "x86_64")


def test_utf8_bom_is_accepted(tmp_path: Path):
    path = tmp_path / "Packages"
    path.write_bytes(b"\xef\xbb\xbf" + stanza("hello").encode())
    rep = report.build_from_path(str(path), "x86_64")
    assert rep.read == 1


def test_too_big_file_is_an_error(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(report, "MAX_PACKAGES_BYTES", 32)
    path = write_packages(tmp_path / "Packages", stanza("hello") + stanza("apt"))
    with pytest.raises(report.ReportError, match="too big"):
        report.build_from_path(str(path), "x86_64")


def test_main_writes_markdown_to_stdout(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    path = write_packages(tmp_path / "Packages", FIXTURE)
    assert report.main([str(path), "--machine", "x86_64"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# Blocked packages")
    assert "`libc6`" in out
    assert "`apt`" in out
    assert "`vlc`" in out
    assert "Popular programs" in out
    assert "Priority: required is a block reason" in out
    assert "`libgcc-s1`" in out


def test_main_json_and_output_file(tmp_path: Path):
    path = write_packages(tmp_path / "Packages", FIXTURE)
    out = tmp_path / "report.json"
    assert report.main([str(path), "--machine", "x86_64", "--json", "-o", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["architecture"] == "amd64"
    assert data["machine"] == "x86_64"
    assert data["packages_read"] == 8
    blocked = {p["name"]: p for p in data["blocked_packages"]}
    assert blocked["libc6"]["reasons"][:2] == ["essential", "system"]
    assert blocked["vlc"]["reasons"] == ["architecture"]
    assert "hello" not in blocked
    assert blocked["libgcc-s1"]["reasons"] == ["required"]
    assert data["popular"]["blocked"] == ["vlc"]
    assert "firefox" in data["popular"]["in_file"]
    assert data["priority_required"]["not_blocked"] == 0
    assert "is a block reason" in data["priority_required"]["note"]


def test_main_output_markdown_file(tmp_path: Path):
    path = write_packages(tmp_path / "Packages", packages(stanza("apt")))
    out = tmp_path / "report.md"
    assert report.main([str(path), "--machine", "x86_64", "-o", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "# Blocked packages" in text
    assert "`apt`" in text


def test_main_unwritable_output(tmp_path: Path):
    path = write_packages(tmp_path / "Packages", stanza("hello"))
    out = tmp_path / "missing" / "report.md"
    assert report.main([str(path), "--machine", "x86_64", "-o", str(out)]) == 1


def test_usage_without_file_exits_2():
    with pytest.raises(SystemExit) as exc:
        report.main([])
    assert exc.value.code == 2


def test_render_json_is_stable():
    rep = built(packages(stanza("zsh", arch="arm64"), stanza("apt")), machine="x86_64")
    first = report.render(rep, True)
    second = report.render(rep, True)
    assert first == second
    data = json.loads(first)
    assert [p["name"] for p in data["blocked_packages"]] == ["apt", "zsh"]


def test_markdown_groups_by_reason():
    rep = built(
        packages(
            stanza("libc6", essential="yes"),
            stanza("hello", arch="arm64"),
        ),
        machine="x86_64",
    )
    md = report.report_to_markdown(rep)
    assert "## Essential (Essential: yes)" in md
    assert "## Foreign architecture" in md
    assert "`libc6`" in md
    assert "`hello`" in md


def test_markdown_when_nothing_is_blocked():
    rep = built(packages(stanza("hello")))
    md = report.report_to_markdown(rep)
    assert "would not refuse any package" in md


def test_error_messages_start_with_the_path(tmp_path: Path):
    missing = tmp_path / "gone"
    err = cap_error = None
    try:
        report.build_from_path(str(missing), "x86_64")
    except report.ReportError as e:
        cap_error = str(e)
        err = e
    assert err is not None
    assert cap_error.startswith(f"{missing}:")


def test_tool_does_not_import_network_modules():
    forbidden = {"urllib", "urllib.request", "requests", "http.client", "socket"}
    imported = set(sys.modules) & forbidden
    # socket may already be in sys.modules from pytest; the tool itself must not import it.
    source = Path(report.__file__).read_text(encoding="utf-8")
    for name in ("urllib", "requests", "http.client", "import socket"):
        assert name not in source
    assert "import urllib" not in source
    del imported  # presence in the process is not a failure


def test_cli_script_runs_as_a_file(tmp_path: Path):
    import subprocess

    path = write_packages(tmp_path / "Packages", packages(stanza("apt")))
    proc = subprocess.run(
        [sys.executable, str(TOOLS / "blocklist_report.py"), str(path), "--machine", "x86_64"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "`apt`" in proc.stdout
