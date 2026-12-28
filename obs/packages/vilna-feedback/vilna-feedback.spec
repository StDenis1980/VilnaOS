#
# spec file for package vilna-feedback
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# A program, not a library: built for the primary Python only.
%define pythons python3
%global appid io.github.stdenis1980.VilnaFeedback
# Version comes from reports/feedback/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-feedback
Version:        0.1.0~dev0
Release:        0
Summary:        Feedback and crash reports window of Vilna
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module wheel}
BuildRequires:  desktop-file-utils
BuildRequires:  fdupes
BuildRequires:  python-rpm-macros
Requires:       python3 >= 3.11
# The service it talks to over /run/vilna-reportd/control.
Requires:       vilna-reportd
# pkexec changes the answer about crash reports; polkit asks an administrator.
# On openSUSE pkexec is a package of its own (#955).
Requires:       pkexec
Requires:       polkit
Requires:       python3-gobject
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
BuildArch:      noarch

%description
The "Feedback about Vilna" window: send feedback to the Vilna team and read,
send or keep the crash reports vilna-reportd made on this computer. Nothing
is sent unless the person presses a button, and "What will be sent" shows
exactly the request first. It has no network access of its own.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -D -m 0644 data/%{appid}.desktop %{buildroot}%{_datadir}/applications/%{appid}.desktop
install -D -m 0644 data/vilna-feedback-watch.desktop %{buildroot}%{_sysconfdir}/xdg/autostart/vilna-feedback-watch.desktop
install -D -m 0644 data/io.github.stdenis1980.vilna-reportd.policy %{buildroot}%{_datadir}/polkit-1/actions/io.github.stdenis1980.vilna-reportd.policy

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/%{appid}.desktop
desktop-file-validate %{buildroot}%{_sysconfdir}/xdg/autostart/vilna-feedback-watch.desktop
%pytest

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-feedback
%{python_sitelib}/vilna_feedback
%{python_sitelib}/vilna_feedback-*.dist-info
%{_datadir}/applications/%{appid}.desktop
%{_sysconfdir}/xdg/autostart/vilna-feedback-watch.desktop
%{_datadir}/polkit-1/actions/io.github.stdenis1980.vilna-reportd.policy

%changelog
