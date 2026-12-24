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
# The list of city names (data/city_names.txt.gz) is GeoNames data.
License:        Apache-2.0 AND CC-BY-4.0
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
The MCP server "weather" of Vilna OS gives the forecast and the weather now from
Open-Meteo for a place the person names. It is the one tool that goes out on the
network with a place (no name, no account); Sandro asks before the first use.
Only Sandro starts it (vilna-mcp-weather@.service in the sandro package), as the
person. A town written in a grammatical case is read with a list of city names
from GeoNames (https://www.geonames.org/, CC BY 4.0).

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
