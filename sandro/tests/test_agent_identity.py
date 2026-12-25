# SPDX-License-Identifier: GPL-3.0-or-later
"""The session agent's identity (#598, ADR 0038).

sandrod accepts the session agent by control group, command line and, once it
is switched on, SELinux label. These checks keep the parts that live in
different files in step: the label sandrod asks for, the module, the unit and
the package. The module must not move the agent into a domain that cannot run
it (#818); that the agent starts under a real policy is checked on the image
(image/tests/gate-guest.sh).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SANDRO = Path(__file__).resolve().parents[1]
CIL = SANDRO / "selinux" / "sandro.cil"
UNIT = SANDRO / "systemd" / "sandro-agent.service"
SPEC = SANDRO.parent / "obs" / "packages" / "sandro" / "sandro.spec"
SYSTEM_RS = SANDRO / "rs" / "crates" / "sandrod" / "src" / "system.rs"

# What a real policy provides, so the module can be compiled on its own.
BASE = """
(sid kernel)(sidorder (kernel))
(class process (transition sigchld))
(class file (getattr open read execute map entrypoint ioctl))
(class unix_stream_socket (connectto))
(class fd (use))
(classorder (process file unix_stream_socket fd))
(sensitivity s0)(sensitivityorder (s0))
(level l0 (s0))(levelrange lr0 (l0 l0))
(user system_u)(role object_r)(role system_r)(role unconfined_r)
(userrole system_u object_r)(userrole system_u system_r)
(userrole system_u unconfined_r)
(userlevel system_u l0)(userrange system_u lr0)
(type unconfined_t)(type unconfined_service_t)(type init_t)
(typeattribute domain)(typeattribute unconfined_domain_type)
(roletype unconfined_r unconfined_t)(roletype system_r init_t)
(roletype system_r unconfined_service_t)
(type useradd_t)(roletype system_r useradd_t)
(typeattribute file_type)(typeattribute exec_type)
(sidcontext kernel (system_u system_r unconfined_t ((s0) (s0))))
"""


def cil_rules() -> str:
    return "\n".join(line.split(";")[0] for line in CIL.read_text().splitlines())


def test_sandrod_requires_no_type_the_module_lacks():
    rust = SYSTEM_RS.read_text()
    wanted = re.search(r'const AGENT_TYPE: &str = "(\w+)";', rust)
    assert wanted
    if "const REQUIRE_AGENT_LABEL: bool = true;" in rust:
        assert f"(type {wanted.group(1)})" in cil_rules()


def test_the_module_moves_no_program_into_a_new_domain():
    # A new domain holds only what its rules grant, so the agent's python3 was
    # refused (#818). The one transition is the userdel hook into the existing
    # unconfined_service_t; any other comes with its rules and an image check.
    moves = re.findall(r"\(typetransition ([^()]+)\)", cil_rules())
    assert moves == ["useradd_t vilna_userdel_exec_t process unconfined_service_t"]


def test_the_unit_starts_the_agent_file_itself():
    # A label belongs to the file: "python3 -I file" would exec python3.
    starts = re.findall(r"^ExecStart=(.*)$", UNIT.read_text(), re.M)
    assert starts == ["/usr/bin/sandro-agent"]


def test_the_package_starts_the_agent_isolated_and_restores_its_label():
    spec = SPEC.read_text()
    assert "#!%{_bindir}/python3 -I" in spec
    after = spec.split("%posttrans selinux")[1].split("%postun selinux")[0]
    assert "restorecon -F %{_bindir}/sandro-agent" in after
    # restorecon does nothing inside a transactional-update snapshot.
    assert "system_u:object_r:bin_t:s0" in after


@pytest.mark.skipif(shutil.which("secilc") is None, reason="secilc is not installed")
def test_the_module_compiles_and_leaves_the_agent_alone(tmp_path):
    base = tmp_path / "base.cil"
    base.write_text(BASE)
    contexts = tmp_path / "file_contexts"
    run = subprocess.run(
        ["secilc", "-o", str(tmp_path / "policy"), "-f", str(contexts), str(base), str(CIL)],
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    # Not the agent's file (#818), and not the socket directory: systemd creates
    # it (RuntimeDirectory=) and would be refused by a type no rule lets it manage.
    labels = contexts.read_text()
    assert "/usr/bin/sandro-agent" not in labels
    assert "/run/sandro-agents" not in labels
