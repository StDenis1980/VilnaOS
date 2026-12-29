#
# spec file for package vilna-erase
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from erase/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-erase
Version:        0.1.0~dev0
Release:        0
Summary:        Erases everything before the computer is sold or given away
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module wheel}
BuildRequires:  cryptsetup
BuildRequires:  fdupes
# Owns the icon folders; without it the OBS file list check fails.
BuildRequires:  hicolor-icon-theme
BuildRequires:  python-rpm-macros
Requires:       python3 >= 3.11
# The window.
Requires:       python3-gobject
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
# lsblk, cryptsetup erase, pkexec, systemctl poweroff.
Requires:       cryptsetup
Requires:       hicolor-icon-theme
Requires:       polkit
# A package of its own on openSUSE, and not in the image without this (VM test).
Requires:       pkexec
Requires:       systemd
Requires:       util-linux
BuildArch:      noarch

%description
"Erase everything": before the computer is sold or given away. It destroys
every key slot of the LUKS2 system disk, so nothing on it can be decrypted
again, and switches the computer off. Only a person at the screen can start
it, with an administrator's password. Refused when the disk is not encrypted.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -Dm0755 data/erase-computer %{buildroot}%{_libexecdir}/vilna/erase-computer
install -Dm0644 data/org.vilna.erase.policy %{buildroot}%{_datadir}/polkit-1/actions/org.vilna.erase.policy
install -Dm0644 data/io.github.stdenis1980.VilnaErase.desktop %{buildroot}%{_datadir}/applications/io.github.stdenis1980.VilnaErase.desktop
install -Dm0644 data/io.github.stdenis1980.VilnaErase.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaErase.svg

%check
%pytest

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-erase
%{_bindir}/vilna-erase-gui
%dir %{_libexecdir}/vilna
%{_libexecdir}/vilna/erase-computer
%{_datadir}/polkit-1/actions/org.vilna.erase.policy
%{_datadir}/applications/io.github.stdenis1980.VilnaErase.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaErase.svg
%{python_sitelib}/vilna_erase
%{python_sitelib}/vilna_erase-*.dist-info

%changelog
