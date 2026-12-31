# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the recognition with no way to the person's other files or to the network.

A PDF or a photo from a stranger is parsed by C code (Ghostscript, Tesseract,
Pillow). ``python -m vilna_pdf_search.confine TMPDIR PROGRAM ARGS...`` lets the
program read the system and write only TMPDIR and /dev/shm (Landlock), and on
x86_64 create no sockets (seccomp). The documents are copied into TMPDIR first.
A kernel without Landlock runs the program without the limit on files.
Adapted from mcp/files/confine.py.
"""

from __future__ import annotations

import ctypes
import os
import resource
import sys

# Landlock system calls: the same numbers on every architecture.
_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446
_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_SECCOMP, _SECCOMP_MODE_FILTER = 22, 2
_AUDIT_ARCH_X86_64 = 0xC000003E
_SYS_SOCKET, _SYS_IO_URING_SETUP = 41, 425
_X32_BIT = 0x40000000
_ALLOW, _EPERM = 0x7FFF0000, 0x00050000 | 1
_LOAD, _JUMP_EQ, _JUMP_GE, _RETURN = 0x20, 0x15, 0x35, 0x06  # classic BPF
_RULE_PATH_BENEATH = 1
_EXECUTE, _WRITE_FILE, _READ_FILE, _READ_DIR = 1, 2, 4, 8
_ABI1 = (1 << 13) - 1
_REFER = 1 << 13  # ABI 2
_TRUNCATE = 1 << 14  # ABI 3

_READ = _EXECUTE | _READ_FILE | _READ_DIR
_SYSTEM = ("/usr", "/etc", "/lib", "/lib64", "/var/cache/fontconfig", "/proc", "/sys/devices")

MAX_OUTPUT_FILE = 1024 * 1024 * 1024


class _Ruleset(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


class _Instruction(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_uint16),
        ("jt", ctypes.c_uint8),
        ("jf", ctypes.c_uint8),
        ("k", ctypes.c_uint32),
    ]


class _Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint16), ("filter", ctypes.POINTER(_Instruction))]


def no_sockets() -> bool:
    """No new sockets of any family for this process and its children."""
    if os.uname().machine != "x86_64":
        return False
    filters = (_Instruction * 9)(
        (_LOAD, 0, 0, 4),  # the architecture of the call
        (_JUMP_EQ, 1, 0, _AUDIT_ARCH_X86_64),
        (_RETURN, 0, 0, _EPERM),
        (_LOAD, 0, 0, 0),  # the number of the call
        (_JUMP_GE, 3, 0, _X32_BIT),
        (_JUMP_EQ, 2, 0, _SYS_SOCKET),
        (_JUMP_EQ, 1, 0, _SYS_IO_URING_SETUP),  # it can make sockets too
        (_RETURN, 0, 0, _ALLOW),
        (_RETURN, 0, 0, _EPERM),
    )
    program = _Program(len(filters), filters)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        return False
    return libc.prctl(_PR_SET_SECCOMP, _SECCOMP_MODE_FILTER, ctypes.byref(program), 0, 0) == 0


def restrict(tmp: str) -> bool:
    """Confine this process to reading the system and writing ``tmp``."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    abi = libc.syscall(_CREATE_RULESET, None, 0, 1)
    if abi < 1:
        return False
    handled = _ABI1 | (_REFER if abi >= 2 else 0) | (_TRUNCATE if abi >= 3 else 0)
    attr = _Ruleset(handled)
    ruleset = libc.syscall(_CREATE_RULESET, ctypes.byref(attr), ctypes.sizeof(attr), 0)
    if ruleset < 0:
        return False
    # The Python that runs the program may live outside /usr (a virtual environment).
    own = (sys.prefix, sys.base_prefix, os.path.dirname(os.path.dirname(__file__)))
    rules = [(p, _READ) for p in (*_SYSTEM, *own)]
    # /dev/shm: the semaphores of the worker processes of OCRmyPDF.
    rules += [(tmp, handled), ("/dev/shm", handled), ("/dev/null", _READ_FILE | _WRITE_FILE)]
    rules += [("/dev/urandom", _READ_FILE)]
    for path, access in rules:
        try:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            continue
        if not os.path.isdir(path):
            access &= _EXECUTE | _WRITE_FILE | _READ_FILE | _TRUNCATE
        rule = _PathBeneath(access, fd)
        libc.syscall(_ADD_RULE, ruleset, _RULE_PATH_BENEATH, ctypes.byref(rule), 0)
        os.close(fd)
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        return False
    done = libc.syscall(_RESTRICT_SELF, ruleset, 0) == 0
    os.close(ruleset)
    return done


def main(argv: list[str]) -> None:
    tmp, program = argv[0], argv[1:]
    for what, limit in ((resource.RLIMIT_FSIZE, MAX_OUTPUT_FILE), (resource.RLIMIT_CORE, 0)):
        hard = resource.getrlimit(what)[1]
        resource.setrlimit(what, (limit if hard < 0 else min(limit, hard), hard))
    restrict(tmp)
    no_sockets()
    os.execv(program[0], program)


if __name__ == "__main__":
    main(sys.argv[1:])
