#
# spec file for package vilna-store-content
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

Name:           vilna-store-content
Version:        0.10
Release:        0
Summary:        Sections and banners of the Vilna store
License:        GPL-3.0-or-later AND CC-BY-SA-4.0
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        sections.toml
Source1:        showcase.toml
Source2:        build_store.py
Source3:        hidden.toml
Source4:        texts.toml
Source6:        work-light.svg
Source7:        work-dark.svg
Source8:        ai-light.svg
Source9:        ai-dark.svg
Source10:       development-light.svg
Source11:       development-dark.svg
Source12:       internet-light.svg
Source13:       internet-dark.svg
Source14:       creativity-light.svg
Source15:       creativity-dark.svg
Source16:       music-light.svg
Source17:       music-dark.svg
Source18:       games-light.svg
Source19:       games-dark.svg
Source20:       learning-light.svg
Source21:       learning-dark.svg
Source22:       privacy-light.svg
Source23:       privacy-dark.svg
Source24:       system-light.svg
Source25:       system-dark.svg
Source26:       other-light.svg
Source27:       other-dark.svg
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

It also hides from the store the apps Vilna does not offer (closed
apps in unofficial builds that send data to someone else's cloud), with an
AppStream catalog in /usr/share/swcatalog/xml that any GNOME Software reads.

Covers of the sections (1200x400, light and dark, drawn by Dmytro
Sizmin, CC-BY-SA-4.0) are in /usr/share/vilna-store/covers.

It carries the store's own words about apps (a hook, three reasons to try
and trust marks) for the app page.

Paid promotion is described by the format but switched off.

%prep
cp %{SOURCE0} %{SOURCE1} %{SOURCE2} %{SOURCE3} %{SOURCE4} .

%build
# picks.toml lives in vilna-software-picks; CI checks vilna-pick slots
# against it, the package build checks everything else.
python3 build_store.py --no-picks build out

%install
install -D -m 0644 out/showcase.json %{buildroot}%{_datadir}/vilna-store/showcase.json
install -d %{buildroot}%{_datadir}/vilna-store/covers
install -m 0644 %{_sourcedir}/*-light.svg %{_sourcedir}/*-dark.svg %{buildroot}%{_datadir}/vilna-store/covers/
install -D -m 0644 out/vilna-store-hidden.xml %{buildroot}%{_datadir}/swcatalog/xml/vilna-store-hidden.xml

%check
python3 build_store.py --no-picks check
# A light and a dark cover for every section.
test "$(ls %{buildroot}%{_datadir}/vilna-store/covers/*.svg | wc -l)" -eq "$(( 2 * $(grep -c '^\[\[section\]\]' sections.toml) ))"
python3 -c 'import json, sys; json.load(open(sys.argv[1], encoding="utf-8"))' %{buildroot}%{_datadir}/vilna-store/showcase.json

%files
%dir %{_datadir}/vilna-store
%{_datadir}/vilna-store/showcase.json
%{_datadir}/vilna-store/covers
%dir %{_datadir}/swcatalog
%dir %{_datadir}/swcatalog/xml
%{_datadir}/swcatalog/xml/vilna-store-hidden.xml

%changelog
