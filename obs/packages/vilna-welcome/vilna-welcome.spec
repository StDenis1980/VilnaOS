#
# spec file for package vilna-welcome
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from welcome/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-welcome
Version:        0.1.0~dev0
Release:        0
Summary:        Cards for newcomers after the first login
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
# Owns the icon folders; without it the OBS file list check fails.
BuildRequires:  hicolor-icon-theme
BuildRequires:  python-rpm-macros
Requires:       python3 >= 3.11
Requires:       hicolor-icon-theme
Requires:       python3-gobject
# The settings the "Big and simple" switch changes.
Requires:       gsettings-desktop-schemas
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
BuildArch:      noarch

%description
Four short cards after the first login: where the programs and files are, how
the system can be taken back, and where to ask for help. "Skip" is on every
card; once closed they do not open by themselves again. "Big and simple" is one
switch for bigger text and pointer and a calmer mouse and keyboard; turning it
off puts the person's earlier settings back.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -Dm0644 data/io.github.stdenis1980.VilnaWelcome.desktop %{buildroot}%{_datadir}/applications/io.github.stdenis1980.VilnaWelcome.desktop
install -Dm0644 data/io.github.stdenis1980.VilnaWelcome.autostart.desktop %{buildroot}%{_sysconfdir}/xdg/autostart/io.github.stdenis1980.VilnaWelcome.desktop
# New accounts copy it: the cards open by themselves for them alone.
install -Dm0644 data/vilna-welcome-new %{buildroot}%{_sysconfdir}/skel/.config/vilna-welcome-new
install -Dm0644 data/io.github.stdenis1980.VilnaWelcome.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaWelcome.svg
install -Dm0644 data/io.github.stdenis1980.VilnaComfort.desktop %{buildroot}%{_datadir}/applications/io.github.stdenis1980.VilnaComfort.desktop
install -Dm0644 data/io.github.stdenis1980.VilnaComfort.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaComfort.svg

%check
%pytest

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-welcome
%{_bindir}/vilna-comfort
%dir %{_sysconfdir}/skel/.config
%dir %{_sysconfdir}/xdg/autostart
%config %{_sysconfdir}/skel/.config/vilna-welcome-new
%config %{_sysconfdir}/xdg/autostart/io.github.stdenis1980.VilnaWelcome.desktop
%{_datadir}/applications/io.github.stdenis1980.VilnaWelcome.desktop
%{_datadir}/applications/io.github.stdenis1980.VilnaComfort.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaComfort.svg
%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaWelcome.svg
%{python_sitelib}/vilna_welcome
%{python_sitelib}/vilna_welcome-*.dist-info

%changelog
