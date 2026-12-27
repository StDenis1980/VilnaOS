#
# spec file for package vilna-mcp-reference
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/reference/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-reference
Version:        0.1.0~dev0
Release:        0
Summary:        Offline Wikipedia and Wiktionary for Sandro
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
# kiwix-serve, a separate GPL program spoken to over HTTP.
Requires:       kiwix-tools
BuildArch:      noarch

%description
The MCP server "reference" of Vilna OS looks things up in the Wikipedia and
Wiktionary files a person downloaded (Kiwix ZIM), without the internet. The
command vilna-reference downloads them after the person says yes. Only Sandro
starts the server (vilna-mcp-reference@.service in the sandro package).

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
%{_bindir}/vilna-mcp-reference
%{_bindir}/vilna-reference
%{python_sitelib}/vilna_mcp_reference
%{python_sitelib}/vilna_mcp_reference-*.dist-info

%changelog
