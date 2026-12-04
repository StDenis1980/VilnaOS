#
# spec file for package vilna-mcp-cloudfolders
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/cloudfolders/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-cloudfolders
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool for the person's cloud folders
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
Requires:       python3 >= 3.11
Recommends:     vilna-cloudfolders
BuildArch:      noarch

%description
The MCP server "cloud folders" of Vilna OS lets Gloxi, through Sandro, see
the cloud folders and their state, keep a folder on the device, show one on
demand, change the cache limit and pause syncing; removing the copy on the
device or stopping a folder from syncing only after the person said yes.
It never sees the sign-in tokens. Only Sandro starts it
(vilna-mcp-cloudfolders@.service in the herkos package), as the person.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}

%check
%pytest

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-mcp-cloudfolders
%{python_sitelib}/vilna_mcp_cloudfolders
%{python_sitelib}/vilna_mcp_cloudfolders-*.dist-info

%changelog
