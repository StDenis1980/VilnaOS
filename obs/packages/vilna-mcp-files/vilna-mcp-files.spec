#
# spec file for package vilna-mcp-files
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from mcp/files/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-mcp-files
Version:        0.1.0~dev0
Release:        0
Summary:        Sandro's tool for files in the folders the person allowed
License:        Apache-2.0
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module Pillow}
BuildRequires:  %{python_module numpy}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
# word_index.py and its tests need it; python313-base does not have it.
BuildRequires:  %{python_module sqlite3}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
BuildRequires:  python-rpm-macros
Requires:       python3 >= 3.11
# files.read on a PDF, a photo or a scan: poppler gives the text of a PDF,
# Tesseract recognises pictures, both on this computer. The language data is
# for Gloxi's 15 languages; script-latin covers every Latin alphabet.
# A photo of a receipt is straightened before it is recognised.
Requires:       python3-Pillow
Requires:       python3-numpy
Requires:       poppler-tools
Requires:       tesseract-ocr
Requires:       tesseract-ocr-traineddata-osd
Requires:       tesseract-ocr-traineddata-eng
Requires:       tesseract-ocr-traineddata-ukr
Requires:       tesseract-ocr-traineddata-script-latin
BuildArch:      noarch

%description
The MCP server "files" of Vilna OS lists, searches, reads, creates, changes
and deletes text files in the folders the person allowed. It also reads the
text of PDF, DOCX and ODT documents and of photos and scans, on this computer.
Before every change it keeps a backup, so the change can be undone; backups are kept 30 days.
Only Sandro starts it (vilna-mcp-files@.service in the sandro package), as
the person, and the server checks every path itself again.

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
%{_bindir}/vilna-mcp-files
%{python_sitelib}/vilna_mcp_files
%{python_sitelib}/vilna_mcp_files-*.dist-info

%changelog
