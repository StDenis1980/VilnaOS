#
# spec file for package vilna-mcp-websearch
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/websearch/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-websearch
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool for web search of Vilna OS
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
# Every query is checked for personal data; the tests run the real check.
BuildRequires:  %{python_module vilna-privacy-gateway}
Requires:       python3 >= 3.11
Requires:       python3-vilna-privacy-gateway
# The person's own search key or password, from GNOME Keyring.
Requires:       secret-tool
BuildArch:      noarch

%description
The MCP server "websearch" of Vilna OS searches the web through a SearXNG
instance or Brave Search, with the person's own password or key. Personal
data is masked before a query leaves the computer. Without an address or a
key it says that search is not configured.
Only Sandro starts it (vilna-mcp-websearch@.service in the sandro package),
as the person.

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
%{_bindir}/vilna-mcp-websearch
%{python_sitelib}/vilna_mcp_websearch
%{python_sitelib}/vilna_mcp_websearch-*.dist-info

%changelog
