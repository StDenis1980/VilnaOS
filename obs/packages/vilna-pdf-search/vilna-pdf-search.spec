#
# spec file for package vilna-pdf-search
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from pdfsearch/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-pdf-search
Version:        0.1.0~dev0
Release:        0
Summary:        Makes a searchable PDF from scans and photos
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module img2pdf >= 0.5}
BuildRequires:  %{python_module ocrmypdf >= 16}
BuildRequires:  %{python_module pdfminer.six}
BuildRequires:  %{python_module pikepdf >= 10}
BuildRequires:  %{python_module Pillow}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
# Owns the icon folders; without it the OBS file list check fails.
BuildRequires:  hicolor-icon-theme
BuildRequires:  python-rpm-macros
# The test that reads real pages (tests/test_pdf_search.py).
BuildRequires:  ghostscript
BuildRequires:  tesseract-ocr
BuildRequires:  tesseract-ocr-traineddata-eng
BuildRequires:  tesseract-ocr-traineddata-osd
Requires:       python3 >= 3.11
Requires:       python3-img2pdf >= 0.5
Requires:       python3-ocrmypdf >= 16
Requires:       python3-pdfminer.six
Requires:       python3-pikepdf >= 10
Requires:       python3-Pillow
# The window and the item in the menu of Files.
Requires:       python3-gobject
Requires:       python3-nautilus
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
Requires:       ghostscript
Requires:       hicolor-icon-theme
Requires:       tesseract-ocr
Requires:       tesseract-ocr-traineddata-osd
# The languages of Vilna (ADR 0009), fast models: about 20 MB together.
Requires:       tesseract-ocr-traineddata-cat
Requires:       tesseract-ocr-traineddata-ces
Requires:       tesseract-ocr-traineddata-deu
Requires:       tesseract-ocr-traineddata-eng
Requires:       tesseract-ocr-traineddata-eus
Requires:       tesseract-ocr-traineddata-fra
Requires:       tesseract-ocr-traineddata-glg
Requires:       tesseract-ocr-traineddata-ita
Requires:       tesseract-ocr-traineddata-lit
Requires:       tesseract-ocr-traineddata-pol
Requires:       tesseract-ocr-traineddata-por
Requires:       tesseract-ocr-traineddata-ron
Requires:       tesseract-ocr-traineddata-spa
Requires:       tesseract-ocr-traineddata-ukr
BuildArch:      noarch

%description
"Make a searchable PDF" in Files: from a scanned PDF or photos, a new PDF
in which text can be found and copied (OCRmyPDF and Tesseract). Everything
happens on this computer and the originals are not changed.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -Dm0644 data/vilna_pdf_search_nautilus.py %{buildroot}%{_datadir}/nautilus-python/extensions/vilna_pdf_search_nautilus.py
install -Dm0644 data/io.github.stdenis1980.VilnaPdfSearch.desktop %{buildroot}%{_datadir}/applications/io.github.stdenis1980.VilnaPdfSearch.desktop
install -Dm0644 data/io.github.stdenis1980.VilnaPdfSearch.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaPdfSearch.svg

%check
export VILNA_OCR_REQUIRED=1
%pytest

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-pdf-search
%{_bindir}/vilna-pdf-search-gui
%dir %{_datadir}/nautilus-python
%dir %{_datadir}/nautilus-python/extensions
%{_datadir}/nautilus-python/extensions/vilna_pdf_search_nautilus.py
%{_datadir}/applications/io.github.stdenis1980.VilnaPdfSearch.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.VilnaPdfSearch.svg
%{python_sitelib}/vilna_pdf_search
%{python_sitelib}/vilna_pdf_search-*.dist-info

%changelog
