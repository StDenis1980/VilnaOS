#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The install check: install from Vilna-Live and boot the result, Secure Boot on.

Why: on 30.12.2026 Vilna-Live Build17.26 installed, but the installed system
did not start with Secure Boot ("Access Denied"). Neither the ISO smoke test
(it stops at the installer) nor the update gate (a ready disk image, no Secure
Boot) could see that (#1204). See ``image/docs/install-gate.md``.

What it does, with only the Python standard library, QEMU and swtpm:

1. makes an empty disk, a copy of the firmware's variables with the Microsoft
   keys enrolled, and a small disk with the guest scripts;
2. boots the Live ISO with Secure Boot on; the guest builds the plan and runs
   the installed install engine onto the empty disk, then powers off;
3. starts the VM again **without the ISO**, with the same disk, firmware
   variables and software TPM; the guest says it came up with Secure Boot on,
   reboots and says so once more;
4. decides PASS or FAIL and writes ``install-result.json``.

    install_gate.py --iso Vilna-Live.x86_64.iso --out install-out
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from update_gate import Event, Verdict, first, parse_events, run

HERE = Path(__file__).resolve().parent
GUEST_FILES = (
    HERE.parent / "tests" / "install-guest.sh",
    HERE.parent / "tests" / "install_plan.py",
)

# Firmware that enforces Secure Boot, with the Microsoft keys in its variables.
# The two come as a pair: code and variables of one build.
FIRMWARE = (
    ("/usr/share/OVMF/OVMF_CODE_4M.ms.fd", "/usr/share/OVMF/OVMF_VARS_4M.ms.fd"),
    (
        "/usr/share/qemu/ovmf-x86_64-ms-4m-code.bin",
        "/usr/share/qemu/ovmf-x86_64-ms-4m-vars.bin",
    ),
    (
        "/usr/share/qemu/ovmf-x86_64-ms-code.bin",
        "/usr/share/qemu/ovmf-x86_64-ms-vars.bin",
    ),
    (
        "/usr/share/edk2/ovmf/OVMF_CODE.secboot.fd",
        "/usr/share/edk2/ovmf/OVMF_VARS.secboot.fd",
    ),
)

STAGES = ("installed", "firstboot", "rebooted")
# The boots of the VM: the stage after which each is expected to end.
INSTALL, BOOT = "install", "boot"

GATE_UNIT = """[Unit]
Description=Vilna install check (test only)
After=multi-user.target

[Service]
Type=oneshot
ExecStartPre=/bin/sh -c 'echo "VILNA-GATE boot INFO unit started" >/dev/ttyS0'
ExecStartPre=/bin/sh -c 'mkdir -p /var/lib/vilna-gate /run/vilna-gate-seed && mount -o ro /dev/disk/by-label/VILNAGATE /run/vilna-gate-seed && cp /run/vilna-gate-seed/* /var/lib/vilna-gate/; umount /run/vilna-gate-seed'
ExecStart=/bin/bash /var/lib/vilna-gate/install-guest.sh
TimeoutStartSec=0
StandardOutput=journal+console
"""

GATE_WANTS = """[Unit]
Wants=vilna-install-gate.service
"""


def credentials() -> list[str]:
    """QEMU arguments that hand the guest its unit; neither image is changed."""
    args: list[str] = []
    for name, text in (
        ("systemd.extra-unit.vilna-install-gate.service", GATE_UNIT),
        ("systemd.unit-dropin.multi-user.target", GATE_WANTS),
    ):
        value = base64.b64encode(text.encode()).decode()
        args += [
            "-smbios",
            f"type=11,value=io.systemd.credential.binary:{name}={value}",
        ]
    return args


# What the firmware (OVMF) prints when it gives up, and when Secure Boot is why.
NOTHING_BOOTS = "No bootable option or device was found"
REFUSED = "rejected probably by Secure Boot"


def judge(events: list[Event], serial: str = "") -> Verdict:
    """PASS only when every stage passed, in order, and the guest said END PASS."""
    passed: list[str] = []
    for e in events:
        if e.kind == "FAIL":
            return Verdict(False, f"{e.stage or 'end'}: {e.text}", passed)
        if e.kind == "PASS" and not e.end and e.stage not in passed:
            if len(passed) >= len(STAGES) or e.stage != STAGES[len(passed)]:
                return Verdict(False, f"stage {e.stage} came out of order", passed)
            passed.append(e.stage)
    if tuple(passed) != STAGES:
        missing = STAGES[len(passed)]
        why = (
            "the installed system never started"
            if missing == "firstboot"
            else f"no result for stage {missing}"
        )
        if REFUSED in serial:
            why += ": Secure Boot refused the boot loader (Access Denied)"
        return Verdict(False, why, passed)
    ends = [e for e in events if e.end]
    if not ends or ends[-1].kind != "PASS":
        return Verdict(False, "the guest did not end with PASS", passed)
    return Verdict(True, "installed and started twice with Secure Boot on", passed)


def command(
    phase: str, *, iso: str, disk: Path, seed: Path, code: str, variables: Path,
    tpm_socket: Path, serial: Path, memory: int, kvm: bool,
) -> list[str]:  # fmt: skip
    """The QEMU command of one boot. The ISO is there only while installing."""
    cmd = [
        "qemu-system-x86_64",
        "-machine", "q35,smm=on" + (",accel=kvm" if kvm else ""),
        # Only the firmware itself may write its variables, as on a real computer.
        "-global", "driver=cfi.pflash01,property=secure,value=on",
        "-cpu", "host" if kvm else "max", "-m", str(memory), "-smp", "4",
        "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,unit=1,file={variables}",
        "-drive", f"file={disk},if=none,id=target,format=qcow2",
        "-device", "virtio-blk-pci,drive=target,serial=VILNATARGET",
        "-drive", f"file={seed},if=virtio,format=raw",
        "-chardev", f"socket,id=chrtpm,path={tpm_socket}",
        "-tpmdev", "emulator,id=tpm0,chardev=chrtpm",
        "-device", "tpm-crb,tpmdev=tpm0",
        "-nic", "user,model=virtio-net-pci", "-vga", "virtio", "-display", "none",
        "-serial", f"file:{serial}", "-monitor", "none",
        "-device", "virtio-rng-pci",
    ]  # fmt: skip
    if phase == INSTALL:
        cmd += [
            "-drive", f"file={iso},if=none,id=live,media=cdrom,readonly=on",
            "-device", "ide-cd,drive=live,bootindex=0",
        ]  # fmt: skip
    return cmd + credentials()


def make_seed(path: Path) -> None:
    with path.open("wb") as f:
        f.truncate(16 * 1024 * 1024)
    run(["mkfs.vfat", "-n", "VILNAGATE", str(path)])
    for source in GUEST_FILES:
        run(["mcopy", "-i", str(path), str(source), "::"])


def start_swtpm(state: Path, sock: Path) -> subprocess.Popen:
    """The TPM of the VM; its state outlives each boot, as a real chip does."""
    state.mkdir(exist_ok=True)
    proc = subprocess.Popen(
        ["swtpm", "socket", "--tpm2", "--tpmstate", f"dir={state}", "--ctrl", f"type=unixio,path={sock}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    for _ in range(100):
        if sock.exists():
            break
        time.sleep(0.1)
    return proc


def boot(
    cmd: list[str],
    state: Path,
    sock: Path,
    serial: Path,
    out: Path,
    timeout: float,
    first_line: float,
) -> str:
    """Run one VM until the guest powers off or says it failed. Returns how it ended."""
    sock.unlink(missing_ok=True)
    tpm = start_swtpm(state, sock)
    with (out / f"{serial.stem}.qemu.err").open("w") as errors:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=errors)
        ended = "timeout"
        started = time.monotonic()
        try:
            while time.monotonic() - started < timeout:
                time.sleep(5)
                seen = serial.read_text(errors="replace") if serial.exists() else ""
                events = parse_events(seen)
                if proc.poll() is not None:
                    ended = (
                        "power off"
                        if proc.returncode == 0
                        else f"qemu exited with {proc.returncode}"
                    )
                    break
                if any(e.kind == "FAIL" for e in events):
                    time.sleep(10)
                    ended = "the guest failed"
                    break
                if not events and NOTHING_BOOTS in seen:
                    ended = "the firmware found nothing it may start"
                    break
                if not events and time.monotonic() - started > first_line:
                    ended = "the guest never wrote a gate line"
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(20)
                except subprocess.TimeoutExpired:
                    proc.kill()
            tpm.terminate()
            tpm.wait(20)
    return ended


def run_check(args: argparse.Namespace, out: Path) -> tuple[Verdict, str]:
    pair = (args.ovmf_code, args.ovmf_vars) if args.ovmf_code else None
    if pair is None:
        pair = next(((c, v) for c, v in FIRMWARE if first((c,)) and first((v,))), None)
    if pair is None or not pair[1]:
        raise SystemExit(
            "install_gate: no Secure Boot firmware (OVMF with Microsoft keys); give --ovmf-code and --ovmf-vars"
        )
    for tool in ("qemu-system-x86_64", "qemu-img", "swtpm", "mkfs.vfat", "mcopy"):
        if not shutil.which(tool):
            raise SystemExit(f"install_gate: {tool} is not installed")
    if not Path(args.iso).is_file():
        raise SystemExit(f"install_gate: no such file: {args.iso}")
    disk = out / "disk.qcow2"
    run(["qemu-img", "create", "-f", "qcow2", str(disk), args.disk_size])
    variables = out / "OVMF_VARS.fd"
    shutil.copy(pair[1], variables)
    seed = out / "seed.img"
    make_seed(seed)
    kvm = os.access("/dev/kvm", os.W_OK)
    log, ended = "", ""
    # A unix socket path is short: a folder of its own under /tmp.
    with tempfile.TemporaryDirectory(prefix="vilna-tpm-") as tmp:
        sock = Path(tmp) / "swtpm.sock"
        for phase, timeout in (
            (INSTALL, args.install_timeout),
            (BOOT, args.boot_timeout),
        ):
            serial = out / f"serial-{phase}.log"
            cmd = command(
                phase, iso=str(Path(args.iso).resolve()), disk=disk, seed=seed, code=pair[0],
                variables=variables, tpm_socket=sock, serial=serial, memory=args.memory, kvm=kvm,
            )  # fmt: skip
            (out / f"qemu-{phase}.txt").write_text(" ".join(cmd) + "\n")
            ended = boot(
                cmd, out / "tpm", sock, serial, out, timeout, args.first_line_timeout
            )
            log += (
                serial.read_text(errors="replace") if serial.exists() else ""
            ) + "\n"
            done = [e.stage for e in parse_events(log) if e.kind == "PASS"]
            if phase == INSTALL and "installed" not in done:
                break
    return judge(parse_events(log), log), ended


def write_result(
    out: Path, verdict: Verdict, iso: str, ended: str, sources: dict | None = None
) -> Path:
    path = out / "install-result.json"
    result = {
        "verdict": "PASS" if verdict.ok else "FAIL",
        "reason": verdict.reason,
        "stages_passed": verdict.passed,
        "ended": ended,
        "iso": Path(iso).name,
        "sources": sources,  # {package: srcmd5} of the test project, see promote_channel.py
        "finished": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path.write_text(json.dumps(result, indent=2) + "\n")
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument(
        "--iso", required=True, help="the Vilna-Live ISO; it is never changed"
    )
    p.add_argument(
        "--out",
        type=Path,
        default=Path("install-out"),
        help="folder for the logs and install-result.json (new or empty)",
    )
    p.add_argument(
        "--disk-size",
        default="64G",
        help="size of the empty disk (sparse; default 64G)",
    )
    p.add_argument(
        "--memory", type=int, default=8192, help="VM memory, MB (default 8192)"
    )
    p.add_argument(
        "--install-timeout",
        type=int,
        default=3600,
        help="seconds for the live system and the installation",
    )
    p.add_argument(
        "--boot-timeout",
        type=int,
        default=1200,
        help="seconds for both boots of the installed system",
    )
    p.add_argument(
        "--first-line-timeout",
        type=int,
        default=900,
        help="seconds to wait for the guest's first line of a boot",
    )
    p.add_argument(
        "--sources",
        help="sources.json of promote_channel.py sources; goes into install-result.json",
    )
    p.add_argument("--ovmf-code")
    p.add_argument("--ovmf-vars")
    args = p.parse_args(argv)
    out = args.out
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"install_gate: {out} is not empty")
    out.mkdir(parents=True, exist_ok=True)
    sources = json.loads(Path(args.sources).read_text()) if args.sources else None
    verdict, ended = run_check(args, out.resolve())
    write_result(out, verdict, args.iso, ended, sources)
    print(("PASS: " if verdict.ok else "FAIL: ") + verdict.reason)
    return 0 if verdict.ok else 1


if __name__ == "__main__":
    sys.exit(main())
