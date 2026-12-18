#
# spec file for package vilna-mcp-speedtest
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/speedtest/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-speedtest
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool that measures the speed of the internet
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
BuildArch:      noarch

%description
The MCP server "speedtest" of Vilna OS measures the speed of the internet with
the LibreSpeed protocol (up to about 50 MB of traffic, no personal data). Every
run asks the person first. Only Sandro starts it (vilna-mcp-speedtest@.service
in the sandro package), as the person.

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
%{_bindir}/vilna-mcp-speedtest
%{python_sitelib}/vilna_mcp_speedtest
%{python_sitelib}/vilna_mcp_speedtest-*.dist-info

%changelog
