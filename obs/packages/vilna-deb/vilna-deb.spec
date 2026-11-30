#
# spec file for package vilna-deb
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from debapps/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-deb
Version:        0.1.0~dev0
Release:        0
Summary:        Installs programs from .deb files in a hidden Debian container
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
BuildRequires:  python-rpm-macros
BuildRequires:  systemd-rpm-macros
Requires:       python3 >= 3.11
# The container: distrobox with rootless podman.
Requires:       distrobox
Requires:       podman
# Ubuntu packs .deb files with zstd (Python before 3.14 cannot read it).
Requires:       zstd
# The window.
Requires:       python3-gobject
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
# The menu sees new launchers and their file types.
Requires:       desktop-file-utils
# Vilna's colours in the window, shared with the security layer's windows.
Recommends:     herkos
BuildArch:      noarch
%{?systemd_requires}

%description
A double click on a .deb file opens a window that says what the package is,
where it comes from and what installing it means, and suggests the store when
the program is there as a Flatpak. After a real press of "Install", the
package goes into a hidden Debian container made by distrobox (one per
person, the first time about 300 MB), and its launchers, icons and commands
appear in Vilna's menu. A weekly user timer updates them with apt; right
click "Uninstall" removes them. The read-only system of Vilna is not changed.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -Dm0644 data/io.github.stdenis1980.DebApps.desktop \
  %{buildroot}%{_datadir}/applications/io.github.stdenis1980.DebApps.desktop
install -Dm0644 data/vilna-deb-update.service %{buildroot}%{_userunitdir}/vilna-deb-update.service
install -Dm0644 data/vilna-deb-update.timer %{buildroot}%{_userunitdir}/vilna-deb-update.timer

%check
%pytest

%post
%systemd_user_post vilna-deb-update.timer

%preun
%systemd_user_preun vilna-deb-update.timer

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-deb
%{python_sitelib}/vilna_deb
%{python_sitelib}/vilna_deb-*.dist-info
%{_datadir}/applications/io.github.stdenis1980.DebApps.desktop
%{_userunitdir}/vilna-deb-update.service
%{_userunitdir}/vilna-deb-update.timer

%changelog
