#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The update gate: install, ``dup``, roll back, in a QEMU VM, with a verdict.

Why: on 11.12.2026 a broken ``%pre`` in ``vilna-reportd`` stopped updates on a
laptop for three days. A package like that must fail here, in a VM at night,
and never reach people. See ``image/docs/update-gate.md``.

What it does, with only the Python standard library and QEMU:

1. copies the OEM disk image of Vilna (``--image``, a qcow2 from OBS) into a
   throw-away overlay, so the image is never changed;
2. builds a small disk with the guest script (``image/tests/gate-guest.sh``)
   and starts QEMU with UEFI, a systemd unit in SMBIOS credentials that runs
   the script, optionally a software TPM (``swtpm``) and KVM when it is there;
3. reads the lines ``VILNA-GATE <stage> PASS|FAIL|INFO ...`` that the guest
   writes to the serial port while it goes through: first boot, ``dup``,
   boot into the new snapshot, rollback, boot into the old one and, with
   ``--auto-rollback``, a snapshot that fails its health check;
4. decides PASS or FAIL and writes ``gate-result.json`` (what was tested, the
   verdict, the stages) that ``promote_channel.py`` needs before it moves
   packages from the test channel to the stable one.

    update_gate.py --image Vilna.x86_64-1.2.3.qcow2 --out gate-out
    update_gate.py --image ... --repo https://download.../vilna:/test/openSUSE_Tumbleweed/
    update_gate.py --check < serial.log        # only the verdict of a log

Nothing is sent anywhere; the guest talks to the host only through the serial
port, and the only network the VM has is NAT to the repositories.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUEST_SCRIPT = HERE.parent / "tests" / "gate-guest.sh"
ROLLBACK_SCRIPT = HERE.parent / "tests" / "update-rollback.sh"

OVMF_CODE = (
    "/usr/share/qemu/ovmf-x86_64-code.bin",
    "/usr/share/qemu/ovmf-x86_64-ms-code.bin",
    "/usr/share/OVMF/OVMF_CODE.fd",
    "/usr/share/OVMF/OVMF_CODE_4M.fd",
    "/usr/share/edk2/ovmf/OVMF_CODE.fd",
    "/usr/share/edk2/x64/OVMF_CODE.4m.fd",
)
OVMF_VARS = (
    "/usr/share/qemu/ovmf-x86_64-vars.bin",
    "/usr/share/qemu/ovmf-x86_64-ms-vars.bin",
    "/usr/share/OVMF/OVMF_VARS.fd",
    "/usr/share/OVMF/OVMF_VARS_4M.fd",
    "/usr/share/edk2/ovmf/OVMF_VARS.fd",
    "/usr/share/edk2/x64/OVMF_VARS.4m.fd",
)

# The stages the guest must PASS, in this order. The last one is only there
# with --auto-rollback.
STAGES = ("initial", "update", "updated", "rolledback")
STAGES_AUTO = STAGES + ("autorollback",)

LINE = re.compile(r"[ \t]*VILNA-GATE(?P<end>-END)?\s+(?:(?P<stage>[a-z]+)\s+)?(?P<kind>PASS|FAIL|INFO)\s*(?P<text>.*)")


@dataclass
class Event:
    stage: str  # "" for the final line
    kind: str  # PASS, FAIL or INFO
    text: str
    end: bool = False


@dataclass
class Verdict:
    ok: bool
    reason: str
    passed: list[str] = field(default_factory=list)


def parse_events(log: str) -> list[Event]:
    """The gate's lines in a serial log (a console adds ``\\r`` and noise)."""
    events: list[Event] = []
    for raw in log.replace("\r", "\n").splitlines():
        m = LINE.match(raw)  # only at the start of a line: text a package prints in the middle of one is not the gate
        if not m:
            continue
        end = bool(m.group("end"))
        if end:
            events.append(Event("", m.group("kind"), m.group("text").strip(), True))
        elif m.group("stage"):
            events.append(Event(m.group("stage"), m.group("kind"), m.group("text").strip()))
    return events


def judge(events: list[Event], auto_rollback: bool) -> Verdict:
    """PASS only when every expected stage passed, in order, and the guest said END PASS.

    A FAIL anywhere, a missing stage, a stage out of order or no END line is a
    failure: a silent guest (it hung, QEMU died, the timeout hit) must never
    count as a pass.
    """
    expected = STAGES_AUTO if auto_rollback else STAGES
    passed: list[str] = []
    for e in events:
        if e.kind == "FAIL":
            where = e.stage or "end"
            return Verdict(False, f"{where}: {e.text}", passed)
        if e.kind == "PASS" and not e.end:
            if e.stage in passed:
                continue  # a stage reported twice (a repeated boot)
            if len(passed) >= len(expected) or e.stage != expected[len(passed)]:
                return Verdict(False, f"stage {e.stage} came out of order (expected {expected[len(passed)] if len(passed) < len(expected) else 'nothing more'})", passed)
            passed.append(e.stage)
    ends = [e for e in events if e.end]
    if not ends:
        missing = expected[len(passed)] if len(passed) < len(expected) else "end"
        return Verdict(False, f"no result from the guest after stage {passed[-1] if passed else 'start'}: waiting for {missing}", passed)
    if ends[-1].kind != "PASS":
        return Verdict(False, f"the guest ended with {ends[-1].kind}: {ends[-1].text}", passed)
    if tuple(passed) != expected:
        return Verdict(False, f"the guest said END PASS, but only {', '.join(passed) or 'no stage'} passed", passed)
    return Verdict(True, "all stages passed", passed)


def first(paths: tuple[str, ...]) -> str | None:
    return next((p for p in paths if Path(p).is_file()), None)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


# The guest's unit. It reaches the guest as a systemd credential in SMBIOS
# (systemd.system-credentials(7)), read on every boot of this VM: the image is
# not touched. Not combustion: it runs only with "combustion.firstboot" on the
# kernel command line or without /etc/machine-id, and a Vilna image under
# systemd-boot has neither, so the first CI run heard nothing (24.12.2026).
GATE_UNIT = """[Unit]
Description=Vilna update gate (test only)
After=multi-user.target health-checker.service
Wants=health-checker.service

[Service]
Type=oneshot
ExecStartPre=/bin/sh -c 'echo "VILNA-GATE boot INFO unit started" >/dev/ttyS0'
ExecStartPre=/bin/sh -c 'mkdir -p /var/lib/vilna-gate /run/vilna-gate-seed && mount -o ro /dev/disk/by-label/VILNAGATE /run/vilna-gate-seed && cp /run/vilna-gate-seed/gate.sh /run/vilna-gate-seed/update-rollback.sh /run/vilna-gate-seed/gate.conf /var/lib/vilna-gate/ && chmod 0755 /var/lib/vilna-gate/*.sh; umount /run/vilna-gate-seed'
ExecStart=/bin/bash /var/lib/vilna-gate/gate.sh
TimeoutStartSec=0
StandardOutput=journal+console
"""

# Pulls the unit in without a symlink in /etc (which every new snapshot copies).
GATE_WANTS = """[Unit]
Wants=vilna-gate.service
"""


def credentials() -> list[str]:
    """QEMU arguments that hand the guest its unit."""
    args: list[str] = []
    for name, text in (("systemd.extra-unit.vilna-gate.service", GATE_UNIT), ("systemd.unit-dropin.multi-user.target", GATE_WANTS)):
        value = base64.b64encode(text.encode()).decode()
        args += ["-smbios", f"type=11,value=io.systemd.credential.binary:{name}={value}"]
    return args


def make_seed(path: Path, conf: dict[str, str]) -> None:
    """A FAT disk labelled ``VILNAGATE`` with the guest scripts and settings."""
    work = Path(tempfile.mkdtemp(prefix="gate-seed-"))
    try:
        shutil.copy(GUEST_SCRIPT, work / "gate.sh")
        shutil.copy(ROLLBACK_SCRIPT, work / "update-rollback.sh")
        (work / "gate.conf").write_text("".join(f'{k}="{v}"\n' for k, v in conf.items()))
        with path.open("wb") as f:
            f.truncate(16 * 1024 * 1024)
        run(["mkfs.vfat", "-n", "VILNAGATE", str(path)])
        for name in ("gate.sh", "update-rollback.sh", "gate.conf"):
            run(["mcopy", "-i", str(path), str(work / name), "::"])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def start_swtpm(out: Path) -> tuple[subprocess.Popen, list[str]] | None:
    if not shutil.which("swtpm"):
        return None
    state = out / "tpm"
    state.mkdir()
    sock = state / "swtpm.sock"
    proc = subprocess.Popen(
        ["swtpm", "socket", "--tpm2", "--tpmstate", f"dir={state}", "--ctrl", f"type=unixio,path={sock}", "--log", "level=1"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        if sock.exists():
            break
        time.sleep(0.1)
    return proc, ["-chardev", f"socket,id=chrtpm,path={sock}", "-tpmdev", "emulator,id=tpm0,chardev=chrtpm", "-device", "tpm-crb,tpmdev=tpm0"]


def run_vm(args: argparse.Namespace, out: Path) -> tuple[str, str]:
    """Start QEMU and wait for the verdict. Returns (serial log, how it ended)."""
    code = args.ovmf_code or first(OVMF_CODE)
    vars_src = args.ovmf_vars or first(OVMF_VARS)
    if not code or not vars_src:
        raise SystemExit("update_gate: no UEFI firmware found (OVMF); give --ovmf-code and --ovmf-vars")
    for tool in ("qemu-system-x86_64", "qemu-img", "mkfs.vfat", "mcopy"):
        if not shutil.which(tool):
            raise SystemExit(f"update_gate: {tool} is not installed")
    disk = out / "disk.qcow2"
    run(["qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", str(Path(args.image).resolve()), str(disk)])
    vars_copy = out / "OVMF_VARS.fd"
    shutil.copy(vars_src, vars_copy)
    conf = {"GATE_AUTO": "1" if args.auto_rollback else "0", "GATE_ALLOW_EMPTY": "1" if args.allow_empty else "0"}
    if args.repo:
        conf["GATE_REPO"] = args.repo
    seed = out / "seed.img"
    make_seed(seed, conf)
    serial = out / "serial.log"
    kvm = os.access("/dev/kvm", os.W_OK)
    cmd = [
        "qemu-system-x86_64", "-machine", "q35" + (",accel=kvm" if kvm else ""),
        "-cpu", "host" if kvm else "max", "-m", str(args.memory), "-smp", "4",
        "-drive", f"if=pflash,format=raw,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,file={vars_copy}",
        "-drive", f"file={disk},if=virtio,format=qcow2",
        "-drive", f"file={seed},if=virtio,format=raw",
        "-nic", "user,model=virtio-net-pci", "-display", "none",
        "-serial", f"file:{serial}", "-monitor", "none",
        "-device", "virtio-rng-pci",
    ] + credentials()
    tpm = None if args.no_tpm else start_swtpm(out)
    if tpm:
        cmd += tpm[1]
    (out / "qemu-command.txt").write_text(" ".join(cmd) + "\n")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=(out / "qemu.err").open("w"))
    ended = "timeout"
    started = time.monotonic()
    deadline = started + args.timeout
    try:
        while time.monotonic() < deadline:
            time.sleep(5)
            text = serial.read_text(errors="replace") if serial.exists() else ""
            events = parse_events(text)
            if any(e.end for e in events) or any(e.kind == "FAIL" for e in events):
                ended = "result"
                time.sleep(10)  # let the guest finish its power-off
                break
            if not events and time.monotonic() - started > args.first_line_timeout:
                ended = "the guest never wrote a gate line"
                break
            if proc.poll() is not None:
                ended = f"qemu exited with {proc.returncode}"
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                proc.kill()
        if tpm:
            tpm[0].terminate()
    return (serial.read_text(errors="replace") if serial.exists() else ""), ended


def write_result(out: Path, verdict: Verdict, args: argparse.Namespace, ended: str) -> Path:
    sources = None
    if args.sources:
        sources = json.loads(Path(args.sources).read_text())
    result = {
        "verdict": "PASS" if verdict.ok else "FAIL",
        "reason": verdict.reason,
        "stages_passed": verdict.passed,
        "ended": ended,
        "auto_rollback_tested": args.auto_rollback,
        "image": Path(args.image).name if args.image else None,
        "repo": args.repo,
        "sources": sources,  # {package: srcmd5} of the test project, see promote_channel.py
        "finished": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path = out / "gate-result.json"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--image", help="the Vilna OEM disk image (qcow2); it is never changed")
    p.add_argument("--out", type=Path, default=Path("gate-out"), help="folder for serial.log and gate-result.json (must be empty or new)")
    p.add_argument("--repo", help="URL of the test channel repository added before dup")
    p.add_argument("--sources", help="sources.json of promote_channel.py sources; goes into gate-result.json")
    p.add_argument("--auto-rollback", action="store_true", help="also test scenario S6: a failing health check must roll back by itself")
    p.add_argument("--allow-empty", action="store_true", help="do not fail when dup changes no package")
    p.add_argument("--no-tpm", action="store_true", help="no software TPM")
    p.add_argument("--memory", type=int, default=6144, help="VM memory, MB (default 6144)")
    p.add_argument("--timeout", type=int, default=3600, help="seconds for the whole run (default 3600)")
    p.add_argument("--first-line-timeout", type=int, default=1200, help="seconds to wait for the guest's first line (default 1200)")
    p.add_argument("--ovmf-code")
    p.add_argument("--ovmf-vars")
    p.add_argument("--check", action="store_true", help="read a serial log from stdin and print the verdict; no VM")
    args = p.parse_args(argv)

    if args.check:
        verdict = judge(parse_events(sys.stdin.read()), args.auto_rollback)
        print(("PASS: " if verdict.ok else "FAIL: ") + verdict.reason)
        return 0 if verdict.ok else 1
    if not args.image or not Path(args.image).is_file():
        p.error("--image: the disk image is required")
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        p.error(f"--out {args.out} is not empty")
    log, ended = run_vm(args, args.out)
    verdict = judge(parse_events(log), args.auto_rollback)
    path = write_result(args.out, verdict, args, ended)
    print(("PASS: " if verdict.ok else "FAIL: ") + verdict.reason + f" ({path})")
    return 0 if verdict.ok else 1


if __name__ == "__main__":
    sys.exit(main())
