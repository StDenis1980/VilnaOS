#
# spec file for package vilna-store-content
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

Name:           vilna-store-content
Version:        0.1
Release:        0
Summary:        Sections and banners of the Vilna store
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        sections.toml
Source1:        showcase.toml
Source2:        build_store.py
BuildRequires:  python3 >= 3.11
BuildArch:      noarch
# Only GNOME Software with the Vilna patches reads this file.
Enhances:       gnome-software

%description
The showcase of the Vilna store: its sections by theme, in the main
languages of Vilna, and what the banner of the home page and of each
section shows, in what order and on which days (ADR 0037 in the Vilna
repository). GNOME Software with the Vilna patches reads
/usr/share/vilna-store/showcase.json; without them the file does nothing.

Paid promotion is described by the format but switched off.

%prep
cp %{SOURCE0} %{SOURCE1} %{SOURCE2} .

%build
# picks.toml lives in vilna-software-picks; CI checks vilna-pick slots
# against it, the package build checks everything else.
python3 build_store.py --no-picks build out

%install
install -D -m 0644 out/showcase.json %{buildroot}%{_datadir}/vilna-store/showcase.json

%check
python3 build_store.py --no-picks check
python3 -c 'import json, sys; json.load(open(sys.argv[1], encoding="utf-8"))' %{buildroot}%{_datadir}/vilna-store/showcase.json

%files
%dir %{_datadir}/vilna-store
%{_datadir}/vilna-store/showcase.json

%changelog
