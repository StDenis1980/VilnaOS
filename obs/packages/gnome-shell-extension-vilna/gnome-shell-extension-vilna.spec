#
# spec file for package gnome-shell-extension-vilna
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

%global uuid vilna@stdenis1980.github.io
# Version comes from shell-extension/<uuid>/metadata.json ("version-name");
# obs/tools/obs_sync.py fills it in.
Name:           gnome-shell-extension-vilna
Version:        0.1
Release:        0
Summary:        Vilna integration for GNOME Shell
# The owl pictures of the Gloxi panel (owl/) are Dmytro Sizmin's, CC-BY-SA-4.0.
License:        GPL-3.0-or-later AND CC-BY-SA-4.0
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  glib2-tools
BuildRequires:  python3-base
Requires:       gnome-shell >= 46
# The «Fingerprint» page of the settings runs its helper through pkexec (#955).
Requires:       pkexec
# «Use my location» in the weather settings asks GeoClue (prefs.js);
# without the typelib the import fails and the place is never found.
Requires:       geoclue2
Requires:       typelib(Geoclue) = 2.0
# The live wallpapers are drawn by a small program (livewallpaper/).
Requires:       gjs
Requires:       typelib(Gtk) = 4.0
Requires:       typelib(WebKit) = 6.0
BuildArch:      noarch

%description
The GNOME Shell extension of Vilna OS. In password fields (login and lock
screens, Wi-Fi, encrypted disks, administrator prompts and GTK password
entries) it switches to a Latin keyboard layout, shows which layout is on
and switches back afterwards. It keeps the Gloxi assistant above other
windows, and the Sandro confirmation dialog always. It can show Gloxi as a
side panel at the right edge of the screen, in a strip kept free of other
windows (experimental, off by default). It draws
the dock (Dash to Dock) in the Vilna colours, light or dark with the style,
and moves windows (open, close, minimise, drag) with the Vilna motion.
Desktop widgets show the clock with the next alarm and other time
zones from GNOME Clocks, Gloxi, today's events, the weather and
the state of backups.

%prep
%autosetup -p1

%build
python3 livewallpaper/build.py livewallpaper/index.html

%install
dest=%{buildroot}%{_datadir}/gnome-shell/extensions/%{uuid}
install -d "$dest/lib" "$dest/owl" "$dest/icons"
install -m 0644 %{uuid}/metadata.json %{uuid}/stylesheet.css %{uuid}/*.js "$dest/"
install -m 0644 %{uuid}/lib/*.js "$dest/lib/"
install -m 0644 %{uuid}/owl/*.svg %{uuid}/owl/README.md "$dest/owl/"
install -m 0644 %{uuid}/icons/*.svg %{uuid}/icons/README.md "$dest/icons/"
# System-wide schema: compiled by the glib2 file trigger, found by
# Extension.getSettings() when the extension has no schemas/ folder.
install -D -m 0644 %{uuid}/schemas/org.gnome.shell.extensions.vilna.gschema.xml \
    %{buildroot}%{_datadir}/glib-2.0/schemas/org.gnome.shell.extensions.vilna.gschema.xml

install -D -m 0755 livewallpaper/vilna-live-wallpaper %{buildroot}%{_bindir}/vilna-live-wallpaper
install -D -m 0644 livewallpaper/index.html %{buildroot}%{_datadir}/vilna-live-wallpaper/index.html

%check
glib-compile-schemas --strict --dry-run %{uuid}/schemas

%files
%license LICENSE LICENSE.CC-BY-SA-4.0
%doc README.md
# OBS fails a package whose directories no package owns; gnome-shell
# owns them only at runtime, so own them here as other extensions do.
%dir %{_datadir}/gnome-shell
%dir %{_datadir}/gnome-shell/extensions
%{_datadir}/gnome-shell/extensions/%{uuid}/
%{_datadir}/glib-2.0/schemas/org.gnome.shell.extensions.vilna.gschema.xml
%{_bindir}/vilna-live-wallpaper
%{_datadir}/vilna-live-wallpaper/

%changelog
