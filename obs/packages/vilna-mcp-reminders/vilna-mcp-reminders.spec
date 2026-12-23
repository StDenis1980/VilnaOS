#
# spec file for package vilna-mcp-reminders
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/reminders/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-reminders
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool for the reminders of Vilna OS
License:        Apache-2.0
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
# the tests use zoneinfo (Europe/Madrid); the OBS build root has no tz data
BuildRequires:  timezone
Requires:       python3 >= 3.11
Requires:       glib2-tools
BuildArch:      noarch

%description
The MCP server "reminders" of Vilna OS keeps the reminders Gloxi sets for the
person in a small file in its own state folder, with no network. The notifier
(vilna-reminders-notify, the user service vilna-reminders.service) shows each
one once, in the person's own session. Only Sandro starts the server
(vilna-mcp-reminders@.service in the sandro package), as the person.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -Dm0644 data/vilna-reminders.tmpfiles %{buildroot}%{_tmpfilesdir}/vilna-mcp-reminders.conf
# The notifier runs in the person's session (ADR for reminders: mcp/reminders/README.md).
install -Dm0644 data/vilna-reminders.service %{buildroot}%{_userunitdir}/vilna-reminders.service
install -d %{buildroot}%{_userunitdir}/graphical-session.target.wants
ln -s ../vilna-reminders.service %{buildroot}%{_userunitdir}/graphical-session.target.wants/vilna-reminders.service

%post
%tmpfiles_create %{_tmpfilesdir}/vilna-mcp-reminders.conf

%check
%pytest

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-mcp-reminders
%{_bindir}/vilna-reminders-notify
%{_userunitdir}/vilna-reminders.service
%{_tmpfilesdir}/vilna-mcp-reminders.conf
%dir %{_userunitdir}/graphical-session.target.wants
%{_userunitdir}/graphical-session.target.wants/vilna-reminders.service
%{python_sitelib}/vilna_mcp_reminders
%{python_sitelib}/vilna_mcp_reminders-*.dist-info

%changelog
