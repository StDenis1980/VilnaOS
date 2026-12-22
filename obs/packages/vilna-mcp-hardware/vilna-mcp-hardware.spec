#
# spec file for package vilna-mcp-hardware
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/hardware/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-hardware
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool for the hardware and failed services of this computer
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
# vilna-doctor gives hardware_doctor its report; without it the tool says so.
Recommends:     vilna-doctor
BuildArch:      noarch

%description
The MCP server "hardware" of Vilna OS reads /sys and /proc and says what
hardware this computer has, how its network adapters and disks are doing,
what loads it right now, which services failed and, through vilna-doctor,
one report of what is wrong. It reads only: no serial numbers, no addresses,
no journal messages, no network. Only Sandro starts it
(vilna-mcp-hardware@.service in the sandro package), as the person.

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
%{_bindir}/vilna-mcp-hardware
%{python_sitelib}/vilna_mcp_hardware
%{python_sitelib}/vilna_mcp_hardware-*.dist-info

%changelog
