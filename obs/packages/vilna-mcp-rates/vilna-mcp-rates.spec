#
# spec file for package vilna-mcp-rates
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/rates/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-rates
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool for official exchange rates in Vilna OS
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
# The tests and the program use zoneinfo; the build root has no time zone database.
BuildRequires:  timezone
Requires:       python3 >= 3.11
Requires:       timezone
BuildArch:      noarch

%description
The MCP server "rates" of Vilna OS converts a sum at the official reference
rates of the European Central Bank and of the National Bank of Ukraine. Only
Sandro starts it (vilna-mcp-rates@.service in the sandro package), as the
person.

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
%{_bindir}/vilna-mcp-rates
%{python_sitelib}/vilna_mcp_rates
%{python_sitelib}/vilna_mcp_rates-*.dist-info

%changelog
