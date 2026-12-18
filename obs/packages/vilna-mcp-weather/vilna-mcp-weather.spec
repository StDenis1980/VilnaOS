#
# spec file for package vilna-mcp-weather
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/weather/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-weather
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool for the weather forecast of Vilna OS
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
# The tests read Europe/Madrid from the system time zone database (python zoneinfo);
# the OBS build root has no tzdata, the GitHub CI container has.
BuildRequires:  timezone
Requires:       python3 >= 3.11
BuildArch:      noarch

%description
The MCP server "weather" of Vilna OS gives the forecast and the weather now from
Open-Meteo for a place the person names. It is the one tool that goes out on the
network with a place (no name, no account); Sandro asks before the first use.
Only Sandro starts it (vilna-mcp-weather@.service in the sandro package), as the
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
%{_bindir}/vilna-mcp-weather
%{python_sitelib}/vilna_mcp_weather
%{python_sitelib}/vilna_mcp_weather-*.dist-info

%changelog
