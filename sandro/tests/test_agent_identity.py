# SPDX-License-Identifier: GPL-3.0-or-later
"""The session agent's identity (#598, ADR 0038).

sandrod accepts the session agent by control group, command line and, where
the policy knows it, SELinux label. These checks keep the three parts that
live in different files in step: the type sandrod asks for, the module that
defines it, the unit and the package that start the file the module labels.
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
(class process (transition))
(class file (getattr open read execute map entrypoint))
(class unix_stream_socket (connectto))
(classorder (process file unix_stream_socket))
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
(sidcontext kernel (system_u system_r unconfined_t ((s0) (s0))))
"""


def test_the_module_defines_the_type_sandrod_asks_for():
    wanted = re.search(r'const AGENT_TYPE: &str = "(\w+)";', SYSTEM_RS.read_text())
    assert wanted
    assert f"(type {wanted.group(1)})" in CIL.read_text()


def test_the_unit_starts_the_labelled_file_itself():
    # The label belongs to the file: "python3 -I file" would exec python3.
    starts = re.findall(r"^ExecStart=(.*)$", UNIT.read_text(), re.M)
    assert starts == ["/usr/bin/sandro-agent"]
    assert '(filecon "/usr/bin/sandro-agent" file' in CIL.read_text()


def test_the_package_makes_the_agent_isolated():
    spec = SPEC.read_text()
    assert "#!%{_bindir}/python3 -I" in spec
    assert "%posttrans selinux" in spec
    assert "restorecon %{_bindir}/sandro-agent" in spec
    # restorecon does nothing inside a transactional-update snapshot.
    assert "sandro_agent_exec_t" in spec.split("%posttrans selinux")[1]


@pytest.mark.skipif(shutil.which("secilc") is None, reason="secilc is not installed")
def test_the_module_compiles_and_labels_the_agent_only(tmp_path):
    base = tmp_path / "base.cil"
    base.write_text(BASE)
    contexts = tmp_path / "file_contexts"
    run = subprocess.run(
        ["secilc", "-o", str(tmp_path / "policy"), "-f", str(contexts), str(base), str(CIL)],
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    labels = contexts.read_text()
    assert "/usr/bin/sandro-agent\t--\tsystem_u:object_r:sandro_agent_exec_t" in labels
    # Not the socket directory: systemd creates it (RuntimeDirectory=) and would
    # be refused by a type no rule lets it manage.
    assert "/run/sandro-agents" not in labels
