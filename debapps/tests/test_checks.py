# SPDX-License-Identifier: GPL-3.0-or-later
from vilna_deb import checks
from vilna_deb.debfile import Package


def pkg(**kw):
    base = dict(
        name="app",
        version="1",
        architecture="amd64",
        summary="",
        description="",
        maintainer="",
        homepage="",
        section="utils",
        installed_size_kib=None,
        depends="",
        pre_depends="",
        essential=False,
        scripts=(),
    )
    base.update(kw)
    return Package(**base)


def kinds(p, machine="x86_64"):
    return [f.kind for f in checks.review(p, machine)]


def test_a_package_for_another_machine_is_blocked():
    assert checks.blocked(checks.review(pkg(architecture="arm64"), "x86_64"))
    assert not checks.blocked(checks.review(pkg(), "x86_64"))


def test_parts_of_debian_itself_are_blocked():
    assert checks.blocked(checks.review(pkg(name="libc6"), "x86_64"))
    assert checks.blocked(checks.review(pkg(essential=True), "x86_64"))


def test_drivers_are_a_warning_not_a_block():
    for p in (
        pkg(depends="dkms (>= 2.1), libc6"),
        pkg(depends="libc6 | linux-headers-amd64"),
        pkg(section="contrib/kernel"),
    ):
        assert kinds(p) == ["warn"]
    assert kinds(pkg(depends="libdkms-free-thing")) == []


def test_setup_scripts_are_mentioned():
    assert kinds(pkg(scripts=("postinst",))) == ["note"]
