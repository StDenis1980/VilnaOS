#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline unit and hostile-input tests for ``tools/unit_hardening.py``."""

from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import unit_hardening as uh  # noqa: E402

FULLY_HARDENED_UNIT = """\
# SPDX-License-Identifier: GPL-3.0-or-later
[Unit]
Description=Example fully hardened synthetic service

[Service]
Type=simple
User=vilna-demo
UMask=0077
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
PrivateNetwork=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectKernelLogs=yes
ProtectClock=yes
ProtectHostname=yes
RestrictNamespaces=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
RestrictAddressFamilies=AF_UNIX
LockPersonality=yes
MemoryDenyWriteExecute=yes
CapabilityBoundingSet=
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallFilter=~@privileged @resources
ExecStart=/usr/bin/true

[Install]
WantedBy=multi-user.target
"""

UNHARDENED_UNIT = """\
[Unit]
Description=Example unhardened synthetic service

[Service]
ExecStart=/usr/bin/true
"""


def test_no_forbidden_imports() -> None:
    """unit_hardening.py must be strictly offline and stdlib-only (no subprocess/network)."""
    source = (ROOT / "tools" / "unit_hardening.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden = {
        "subprocess",
        "socket",
        "urllib",
        "http",
        "requests",
        "httpx",
        "aiohttp",
        "ssl",
    }
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"forbidden imports found: {imported & forbidden}"


def test_weights_sum_to_100_and_unique_ids() -> None:
    assert uh.TOTAL_WEIGHT == 100
    assert len(uh.CHECK_IDS) == len(uh.CHECKS) == 23


def test_flag_disabled_by_default(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    unit = tmp_path / "demo.service"
    unit.write_text(FULLY_HARDENED_UNIT, encoding="utf-8")

    rc = uh.main(["--root", str(tmp_path)], env={})
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out == ""
    assert "disabled by default" in captured.err

    rc_zero = uh.main(["--root", str(tmp_path)], env={uh.ENV_FLAG: "0"})
    assert rc_zero == 0
    assert capsys.readouterr().out == ""


def test_flag_enabled_via_env_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    unit = tmp_path / "demo.service"
    unit.write_text(FULLY_HARDENED_UNIT, encoding="utf-8")

    rc_env = uh.main(["--root", str(tmp_path)], env={uh.ENV_FLAG: "1"})
    out_env = capsys.readouterr().out
    assert rc_env == 0
    assert "Systemd Service Unit Hardening Report" in out_env

    rc_cli = uh.main(["--enable", "--root", str(tmp_path)], env={})
    out_cli = capsys.readouterr().out
    assert rc_cli == 0
    assert "demo.service" in out_cli


def test_fully_hardened_unit_scores_100() -> None:
    parsed = uh.parse_unit_text("demo/hardened.service", FULLY_HARDENED_UNIT)
    report = uh.evaluate_unit(parsed)
    assert report.raw_score == 100
    assert report.effective_score == 100
    assert report.grade == "A"
    assert report.effective_grade == "A"
    assert report.passed == 23
    assert report.partial == 0
    assert report.failed == 0
    assert report.waived == 0
    assert report.scope == "system"


def test_unhardened_unit_scores_0() -> None:
    parsed = uh.parse_unit_text("demo/bare.service", UNHARDENED_UNIT)
    report = uh.evaluate_unit(parsed)
    assert report.raw_score == 0
    assert report.effective_score == 0
    assert report.grade == "F"
    assert report.passed == 0
    assert report.failed == 23


def test_mixed_partial_directives() -> None:
    text = """\
[Service]
DynamicUser=yes
UMask=0022
CapabilityBoundingSet=CAP_NET_ADMIN
ProtectSystem=full
ProtectHome=read-only
RestrictNamespaces=~user
SystemCallFilter=~@mount
SystemCallArchitectures=x86-64
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
IPAddressDeny=10.0.0.0/8
"""
    report = uh.evaluate_unit(uh.parse_unit_text("demo/mixed.service", text))
    by_id = {c.check_id: c for c in report.checks}
    assert by_id["NonRootUser"].status == "pass"
    assert by_id["NonRootUser"].earned == 6
    assert by_id["UMask"].status == "partial"
    assert by_id["UMask"].earned == 1
    assert by_id["CapabilityBoundingSet"].status == "partial"
    assert by_id["CapabilityBoundingSet"].earned == 2
    assert by_id["ProtectSystem"].status == "partial"
    assert by_id["ProtectSystem"].earned == 5
    assert by_id["ProtectHome"].status == "partial"
    assert by_id["ProtectHome"].earned == 4
    assert by_id["RestrictNamespaces"].status == "partial"
    assert by_id["RestrictNamespaces"].earned == 2
    assert by_id["SystemCallFilter"].status == "partial"
    assert by_id["SystemCallFilter"].earned == 2
    assert by_id["SystemCallArchitectures"].status == "partial"
    assert by_id["SystemCallArchitectures"].earned == 1
    assert by_id["RestrictAddressFamilies"].status == "partial"
    assert by_id["RestrictAddressFamilies"].earned == 5
    assert by_id["NetworkIsolation"].status == "partial"
    assert by_id["NetworkIsolation"].earned == 3
    assert report.raw_score == 31
    assert report.grade == "F"


@pytest.mark.parametrize(
    ("directive", "expected_status", "expected_earned"),
    [
        ("ProtectSystem=yes", "partial", 3),
        ("ProtectSystem=no", "fail", 0),
        ("ProtectHome=tmpfs", "pass", 6),
        ("ProtectHome=no", "fail", 0),
        ("User=root", "fail", 0),
        ("User=0", "fail", 0),
        ("UMask=0027", "pass", 2),
        ("UMask=0000", "fail", 0),
        ("UMask=notoctal", "fail", 0),
        ("RestrictNamespaces=no", "fail", 0),
        ("RestrictAddressFamilies=none", "pass", 8),
        ("RestrictAddressFamilies=~AF_PACKET", "partial", 4),
        ("IPAddressDeny=any", "pass", 6),
    ],
)
def test_individual_directive_variants(
    directive: str, expected_status: str, expected_earned: int
) -> None:
    text = f"[Service]\n{directive}\n"
    report = uh.evaluate_unit(uh.parse_unit_text("demo/v.service", text))
    key = directive.split("=")[0]
    cid_map = {
        "User": "NonRootUser",
        "IPAddressDeny": "NetworkIsolation",
    }
    cid = cid_map.get(key, key)
    check = next(c for c in report.checks if c.check_id == cid)
    assert check.status == expected_status
    assert check.earned == expected_earned


def test_duplicate_keys_and_empty_resets() -> None:
    text = """\
[Service]
ProtectSystem=strict
ProtectSystem=no
NoNewPrivileges=yes
NoNewPrivileges=
CapabilityBoundingSet=CAP_NET_ADMIN
CapabilityBoundingSet=
SystemCallFilter=@system-service
SystemCallFilter=
"""
    report = uh.evaluate_unit(uh.parse_unit_text("demo/reset.service", text))
    by_id = {c.check_id: c for c in report.checks}
    assert by_id["ProtectSystem"].status == "fail"
    assert by_id["NoNewPrivileges"].status == "fail"
    assert by_id["CapabilityBoundingSet"].status == "pass"
    assert by_id["CapabilityBoundingSet"].observed == "(empty)"
    assert by_id["SystemCallFilter"].status == "fail"


def test_line_continuations_bom_and_comments() -> None:
    text = (
        "\ufeff; semicolon comment\n"
        "[Service]\n"
        "RestrictAddressFamilies=AF_UNIX \\\n"
        "# comment inside continuation is ignored by systemd\n"
        "  AF_NETLINK\n"
        "SystemCallFilter=@system-service \\\n"
        "  ~@privileged\n"
        "[Service]\n"
        "NoNewPrivileges=yes\n"
    )
    parsed = uh.parse_unit_text("demo/cont.service", text)
    report = uh.evaluate_unit(parsed)
    by_id = {c.check_id: c for c in report.checks}
    assert by_id["RestrictAddressFamilies"].status == "pass"
    assert by_id["SystemCallFilter"].status == "pass"
    assert by_id["NoNewPrivileges"].status == "pass"


def test_dropin_overrides_lexicographical(tmp_path: Path) -> None:
    unit = tmp_path / "svc.service"
    unit.write_text("[Service]\nNoNewPrivileges=no\nProtectSystem=full\n", encoding="utf-8")
    dropin_dir = tmp_path / "svc.service.d"
    dropin_dir.mkdir()
    (dropin_dir / "10-first.conf").write_text(
        "[Service]\nNoNewPrivileges=yes\nProtectSystem=strict\n", encoding="utf-8"
    )
    (dropin_dir / "20-second.conf").write_text(
        "[Service]\nPrivateTmp=yes\nProtectSystem=full\n", encoding="utf-8"
    )

    parsed = uh.load_service_unit(unit, root=tmp_path)
    assert parsed.dropins == ["10-first.conf", "20-second.conf"]
    report = uh.evaluate_unit(parsed)
    by_id = {c.check_id: c for c in report.checks}
    assert by_id["NoNewPrivileges"].status == "pass"
    assert by_id["PrivateTmp"].status == "pass"
    assert by_id["ProtectSystem"].status == "partial"


def test_exceptions_waive_gaps_and_preserve_raw_score(tmp_path: Path) -> None:
    unit = tmp_path / "sub" / "gpu.service"
    unit.parent.mkdir()
    unit.write_text(
        FULLY_HARDENED_UNIT.replace("PrivateDevices=yes\n", "").replace(
            "MemoryDenyWriteExecute=yes\n", ""
        ),
        encoding="utf-8",
    )
    exc_file = tmp_path / "exceptions.toml"
    exc_file.write_text(
        """\
[exceptions."gpu.service"]
PrivateDevices = "Basename fallback reason."
MemoryDenyWriteExecute = "Basename fallback JIT reason."

[exceptions."sub/gpu.service"]
PrivateDevices = "Needs /dev/dri/renderD* for Vulkan GPU."
""",
        encoding="utf-8",
    )

    exceptions = uh.load_exceptions(exc_file)
    report = uh.evaluate_unit(uh.load_service_unit(unit, root=tmp_path), exceptions)
    assert report.raw_score == 92
    assert report.effective_score == 100
    assert report.waived == 2
    assert report.failed == 0
    by_id = {c.check_id: c for c in report.checks}
    assert by_id["PrivateDevices"].status == "waived"
    assert by_id["PrivateDevices"].justification == "Needs /dev/dri/renderD* for Vulkan GPU."
    assert by_id["MemoryDenyWriteExecute"].status == "waived"


@pytest.mark.parametrize(
    "bad_toml",
    [
        "not = [valid toml",
        'exceptions = "not-a-table"',
        '[exceptions."a.service"]\nUnknownDirective = "reason"\n',
        '[exceptions."a.service"]\nPrivateTmp = "   "\n',
        '[exceptions."a.service"]\nPrivateTmp = 123\n',
    ],
)
def test_invalid_exceptions_rejected(tmp_path: Path, bad_toml: str) -> None:
    exc = tmp_path / "bad.toml"
    exc.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(uh.UnitHardeningError):
        uh.load_exceptions(exc)


def test_cli_exit_codes_and_policy_thresholds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unit = tmp_path / "bare.service"
    unit.write_text(UNHARDENED_UNIT, encoding="utf-8")

    # --min-score out of range -> exit 2
    assert uh.main(["--enable", "--min-score", "101", str(unit)], env={}) == 2
    assert uh.main(["--enable", "--min-score", "-1", str(unit)], env={}) == 2
    capsys.readouterr()

    # --min-score 50 fails on 0-score unit -> exit 1
    assert uh.main(["--enable", "--min-score", "50", str(unit)], env={}) == 1
    capsys.readouterr()

    # --fail-on-unjustified fails on bare unit -> exit 1
    assert uh.main(["--enable", "--fail-on-unjustified", str(unit)], env={}) == 1
    capsys.readouterr()

    # Fully hardened unit passes both -> exit 0
    hard = tmp_path / "hard.service"
    hard.write_text(FULLY_HARDENED_UNIT, encoding="utf-8")
    rc = uh.main(["--enable", "--min-score", "95", "--fail-on-unjustified", str(hard)], env={})
    assert rc == 0


def test_json_and_markdown_output_and_output_file(tmp_path: Path) -> None:
    unit = tmp_path / "hard.service"
    unit.write_text(FULLY_HARDENED_UNIT, encoding="utf-8")
    out_json = tmp_path / "report.json"
    out_md = tmp_path / "report.md"

    rc_json = uh.main(
        ["--enable", "--format", "json", "--output", str(out_json), str(unit)], env={}
    )
    assert rc_json == 0
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assert data["max_score"] == 100
    assert data["summary"]["units"] == 1
    assert data["units"][0]["raw_score"] == 100

    rc_md = uh.main(
        ["--enable", "--format", "markdown", "--output", str(out_md), str(unit)], env={}
    )
    assert rc_md == 0
    md_text = out_md.read_text(encoding="utf-8")
    assert "# Systemd Service Unit Hardening Report" in md_text
    assert "| Unit | Scope | Raw | Effective | Grade |" in md_text


def test_hostile_symlink_inputs_and_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    real = tmp_path / "real.service"
    real.write_text(FULLY_HARDENED_UNIT, encoding="utf-8")
    link = tmp_path / "link.service"
    link.symlink_to(real)

    # Explicit symlink unit refused with exit 2
    rc = uh.main(["--enable", str(link)], env={})
    assert rc == 2
    assert "symlink" in capsys.readouterr().err

    # Discovery skips symlinks safely and only finds regular real.service
    found = uh.discover_service_units(tmp_path)
    assert found == [real]

    # Output through symlink refused with exit 2
    out_target = tmp_path / "target.md"
    out_target.write_text("keep", encoding="utf-8")
    out_link = tmp_path / "out.md"
    out_link.symlink_to(out_target)
    rc_out = uh.main(["--enable", "--output", str(out_link), str(real)], env={})
    assert rc_out == 2
    assert out_target.read_text(encoding="utf-8") == "keep"


def test_hostile_oversized_nul_invalid_utf8_and_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Oversized file
    big = tmp_path / "big.service"
    big.write_bytes(b"a" * 2048)
    with pytest.raises(uh.UnitHardeningError, match="size limit"):
        uh.read_regular_utf8(big, max_bytes=1024)

    # NUL byte
    nul = tmp_path / "nul.service"
    nul.write_bytes(b"[Service]\nNoNewPrivileges=yes\x00\n")
    with pytest.raises(uh.UnitHardeningError, match="NUL"):
        uh.read_regular_utf8(nul, max_bytes=1024)

    # Invalid UTF-8
    bad_utf8 = tmp_path / "bad.service"
    bad_utf8.write_bytes(b"[Service]\n\xff\xfe\n")
    with pytest.raises(uh.UnitHardeningError, match="UTF-8"):
        uh.read_regular_utf8(bad_utf8, max_bytes=1024)

    # Directory passed as unit
    with pytest.raises(uh.UnitHardeningError, match="regular file"):
        uh.read_regular_utf8(tmp_path, max_bytes=1024)

    # Too many lines
    monkeypatch.setattr(uh, "MAX_LINES", 5)
    with pytest.raises(uh.UnitHardeningError, match="line limit"):
        uh.parse_unit_text("many.service", "\n" * 10)

    # Too many files during discovery
    for i in range(3):
        (tmp_path / f"u{i}.service").write_text(UNHARDENED_UNIT, encoding="utf-8")
    with pytest.raises(uh.UnitHardeningError, match="exceeds limit"):
        uh.discover_service_units(tmp_path, max_files=2)


def test_bidi_and_markdown_sanitization() -> None:
    hostile_unit = (
        "[Service]\n"
        "ProtectSystem=evil\u202e|injected`[link](https://example.invalid)\n"
        "ReadWritePaths=/tmp/\u2066bad|\n"
    )
    report = uh.evaluate_unit(uh.parse_unit_text("bad\u202e|name.service", hostile_unit))
    md = uh.render_markdown([report])
    assert "\u202e" not in md
    assert "\u2066" not in md
    assert r"\|" in md
    assert r"\`" in md


def test_user_session_scope_detection() -> None:
    user_unit = """\
[Unit]
PartOf=graphical-session.target

[Service]
NoNewPrivileges=yes
"""
    rep = uh.evaluate_unit(uh.parse_unit_text("demo/user.service", user_unit))
    assert rep.scope == "user-session"


def test_no_service_files_returns_2(tmp_path: Path) -> None:
    assert uh.main(["--enable", "--root", str(tmp_path)], env={}) == 2


def test_real_repo_units() -> None:
    units = uh.discover_service_units(ROOT)
    assert len(units) >= 50
    reports = [uh.evaluate_unit(uh.load_service_unit(u, root=ROOT)) for u in units]
    by_path = {r.path: r for r in reports}
    assert "sandro/systemd/sandrod.service" in by_path
    assert by_path["sandro/systemd/sandrod.service"].raw_score >= 95
    assert "reports/client/data/vilna-reportd.service" in by_path
    assert by_path["reports/client/data/vilna-reportd.service"].raw_score >= 95

    md = uh.render_markdown(reports)
    assert "# Systemd Service Unit Hardening Report" in md
    parsed_json = json.loads(uh.render_json(reports))
    assert parsed_json["summary"]["units"] == len(units)


def test_env_flag_not_leaking_os_environ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(uh.ENV_FLAG, "1")
    assert uh.is_flag_enabled(env={}) is False
    assert uh.is_flag_enabled(env={uh.ENV_FLAG: "true"}) is True
    assert uh.is_flag_enabled() is True
    assert os.environ.get(uh.ENV_FLAG) == "1"
