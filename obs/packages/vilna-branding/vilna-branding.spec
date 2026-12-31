#
# spec file for package vilna-branding
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

Name:           vilna-branding
Version:        0.50
Release:        0
Summary:        Vilna branding packages
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        30_Vilna.gschema.override
Source1:        50-vilna.sudoers
Source2:        49-vilna.rules
Source3:        50-vilna-desktop.conf
Source4:        zzz-vilna.conf
Source5:        vendor.conf
Source6:        distrobox-upgrade-all.service
Source7:        distrobox-upgrade-all.timer
Source8:        87-default-Vilna.preset
Source9:        90-default-Vilna.preset
Source10:       87-default-Vilna-user.preset
Source11:       x86_64_v3-transactional-update.service
Source12:       conncheck-vilna.conf
Source13:       50-vilna-initial-setup-stop.conf
Source14:       50-vilna-dns.conf
Source15:       dns-vilna.conf
Source16:       vilna-dns.tmpfiles
Source17:       20-vilna-loader-preferred.snapper
Source18:       vilna-health-last-working
Source19:       50-vilna-last-working.conf
Source20:       50-vilna-after-bless-boot.conf
Source21:       vilna.palette
Source22:       vilna-ptyxis.user-tmpfiles
Source23:       50-vilna-coredump.conf
Source24:       vilna-gdm-fingerprint-overlay
Source25:       50-vilna-fingerprint.conf
Source26:       vilna-link-dns-fallback
Source27:       50-vilna-stop-timeout.conf
Source28:       firewalld-public.xml
Source29:       vilna-update-notice
Source30:       50-vilna-update-notice.conf
Source31:       vilna-not-metered
Source32:       50-vilna-metered.conf
Source33:       vilna-update-now.service
Source34:       vilna-health-login-screen.sh
Source35:       50-vilna-health-after-login.conf
Source36:       vilna-boot-retry
Source37:       50-vilna-boot-retry.conf
Source40:       vilna-settings-words
Source41:       vilna-settings-words.toml
Source42:       vilna-gnome-defaults.conf
Source43:       vilna-distrobox.conf
Source44:       vilna-chrony-pool.conf
Source45:       vilna-clock-rescue
Source46:       vilna-clock-rescue.service
Source47:       vilna-clock-rescue.timer
Source48:       vilna-update-size
Source49:       vilna-update-size.service
Source50:       vilna-mglru.tmpfiles
Source51:       50-vilna-shell-user-service.conf
Source52:       50-vilna-shell-user.slice.conf
Source53:       50-vilna-shell-user-uid.slice.conf
Source54:       50-vilna-shell-session.slice.conf
Source55:       50-vilna-shell.conf
Source56:       50-vilna-app-oom.conf
BuildRequires:  systemd-rpm-macros
# gio-branding-Vilna: libgio requires "gio-branding = its own version", so
# OBS rebuilds this package when GLib changes (as for openSUSE's branding).
BuildRequires:  glib2-devel
%define gio_version %(rpm -q --qf '%%{version}' --whatprovides gio 2>/dev/null | grep '^[0-9]' || echo 0)
# They own /usr/etc/sudoers.d (0750) and /usr/share/polkit-1/rules.d (0555).
# The files below go there, but the directories stay theirs: a %%dir of our
# own with another mode makes rpm refuse the update (file conflict).
BuildRequires:  polkit
BuildRequires:  sudo
BuildArch:      noarch

%description
The Vilna replacements for the *-branding-Aeon and *-branding-openSUSE
packages of Aeon Desktop (image/docs/composition.md, section 4.5).
Each subpackage provides the same capability as the package it replaces.

%package -n gnome-branding-Vilna
Summary:        GNOME defaults for Vilna
Provides:       gnome-branding
Conflicts:      gnome-branding-Aeon
Conflicts:      gnome-branding-MicroOS
Requires:       gnome-backgrounds
Requires:       vilna-backgrounds >= 0.4
Requires:       vilna-icon-theme
Requires:       distribution-logos-Vilna >= 0.4
Requires:       gnome-shell-extension-vilna
Requires:       gnome-initial-setup
Requires:       polkit
Requires:       sound-theme-freedesktop
# The terminal whose profile and palette the override sets.
Requires:       ptyxis
Requires:       vilna-sound-themes
Requires:       sudo
Requires:       system-group-wheel
Requires:       transactional-update
# chattr, for the snapper plugin that fixes rollbacks on systemd-boot
Requires:       /usr/bin/chattr
Requires:       jq
# Runs the plugin that checks the login screen after an update.
Requires:       health-checker
# The login-screen fingerprint overlay (vilna-gdm-fingerprint-overlay).
Requires:       glib2-tools
Requires:       /usr/bin/python3
# The update notice (vilna-update-notice).
Requires:       python3-gobject
# tomllib, for vilna-settings-words.
Requires:       python3-base >= 3.11
# nm-online, for the check before automatic updates (vilna-not-metered).
Requires:       NetworkManager

%description -n gnome-branding-Vilna
GNOME defaults for Vilna: light style, the Сонце wallpaper, the Vilna
GNOME Shell extension (also on the login screen), the Vilna logo on the
login screen, Gloxi in the dash, administrator rights for wheel (sudo and
polkit), Alt+Shift for the keyboard layout, a short wait for programs
at shutdown, a plain-language notice when an update is ready, logind
settings, GNOME Initial Setup pages (and a quick stop of its session
on poweroff) and a daily distrobox upgrade. Automatic updates of the
system and of distroboxes wait while the connection is metered; after
two weeks of waiting the person is told, can see how much there is to
download and can update at once.
The search of GNOME Settings also knows everyday words ("вайфай").
The first-boot Flatpak install is vilna-flatpak-defaults.

%package -n systemd-presets-branding-Vilna
Summary:        Vilna systemd presets
Provides:       systemd-presets-branding
Conflicts:      otherproviders(systemd-presets-branding)
Requires:       systemd-presets-common-SUSE

%description -n systemd-presets-branding-Vilna
The services enabled by default on Vilna, after Aeon Desktop's
presets. vilna-presets adds Vilna's own choices on top.

%package -n x86_64_v3-branding-Vilna
Summary:        Install x86_64_v3 libraries after updates
Requires:       transactional-update
Conflicts:      x86_64_v3-branding-Aeon

%description -n x86_64_v3-branding-Vilna
After each transactional-update, installs the libraries built for
x86_64_v3 on processors that support it, as Aeon Desktop does.

%package -n NetworkManager-branding-Vilna
Summary:        NetworkManager defaults for Vilna
Provides:       NetworkManager-branding
Conflicts:      otherproviders(NetworkManager-branding)
Requires:       NetworkManager
# DNS-over-TLS to Quad9 (ADR 0027). On Tumbleweed systemd-resolved is its
# own package; check this name in the OBS build of the image.
Requires:       systemd-resolved

%description -n NetworkManager-branding-Vilna
NetworkManager defaults for Vilna: a connectivity check, so that GNOME
notices captive portals and opens their login page, and DNS through
systemd-resolved, encrypted (DNS-over-TLS) to Quad9. A dispatcher script puts
those resolvers on Wi-Fi and cable links too, so that a router with dead DNS
does not leave a question mark on the network icon. The firewall's default
zone lets mDNS in, for printers and scanners found by Avahi.

%package -n chrony-pool-Vilna
Summary:        Time servers of Vilna for chrony
Provides:       chrony-pool
Provides:       chrony-pool-nonempty
Conflicts:      otherproviders(chrony-pool)
# Without it "zypper dup" of an installed system cannot swap the two and
# stops the whole update.
Obsoletes:      chrony-pool-openSUSE
Requires:       chrony
# vilna-clock-rescue
Requires:       /usr/bin/python3
Requires:       NetworkManager

%description -n chrony-pool-Vilna
The time sources of chrony on Vilna: authenticated time (NTS) from Netnod,
PTB and TimeNL, and plain NTP from PTB for networks that block NTS. A timer sets a clock
that is too far off for the encrypted DNS to work.

%package -n gio-branding-Vilna
Summary:        Default applications for Vilna
Requires:       gio = %{gio_version}
Provides:       gio-branding = %{gio_version}
Conflicts:      gio-branding
# Without this an installed system cannot take the new pattern on update.
Obsoletes:      gio-branding-openSUSE

%description -n gio-branding-Vilna
The list of preferred applications (/etc/gnome_defaults.conf), in place of
openSUSE's gio-branding package. The GNOME settings of Vilna are in
gnome-branding-Vilna.

%package -n distrobox-branding-Vilna
Summary:        Distrobox defaults for Vilna
Requires:       distrobox
Provides:       distrobox-branding
Conflicts:      otherproviders(distrobox-branding)
# Without this an installed system cannot take the new pattern on update.
Obsoletes:      distrobox-branding-openSUSE

%description -n distrobox-branding-Vilna
The default container image and name of Distrobox, in place of openSUSE's
branding package.

%prep

%build

%install
install -D -m 0644 %{SOURCE0} %{buildroot}%{_datadir}/glib-2.0/schemas/30_Vilna.gschema.override
install -D -m 0440 %{SOURCE1} %{buildroot}%{_prefix}/etc/sudoers.d/50-vilna
install -D -m 0644 %{SOURCE2} %{buildroot}%{_datadir}/polkit-1/rules.d/49-vilna.rules
install -D -m 0644 %{SOURCE3} %{buildroot}%{_prefix}/etc/transactional-update.conf.d/50-vilna-desktop.conf
install -D -m 0644 %{SOURCE4} %{buildroot}%{_prefix}/lib/systemd/logind.conf.d/zzz-vilna.conf
install -D -m 0644 %{SOURCE5} %{buildroot}%{_datadir}/gnome-initial-setup/vendor.conf
install -D -m 0644 %{SOURCE6} %{buildroot}%{_userunitdir}/distrobox-upgrade-all.service
install -D -m 0644 %{SOURCE7} %{buildroot}%{_userunitdir}/distrobox-upgrade-all.timer
install -D -m 0644 %{SOURCE8} %{buildroot}%{_presetdir}/87-default-Vilna.preset
install -D -m 0644 %{SOURCE9} %{buildroot}%{_presetdir}/90-default-Vilna.preset
install -D -m 0644 %{SOURCE10} %{buildroot}%{_userpresetdir}/87-default-Vilna-user.preset
install -D -m 0644 %{SOURCE11} %{buildroot}%{_unitdir}/x86_64_v3-transactional-update.service
install -D -m 0644 %{SOURCE13} %{buildroot}%{_userunitdir}/gnome-session-manager@gnome-initial-setup.service.d/50-vilna-stop.conf
install -D -m 0644 %{SOURCE12} %{buildroot}%{_prefix}/lib/NetworkManager/conf.d/conncheck-vilna.conf
install -D -m 0644 %{SOURCE14} %{buildroot}%{_prefix}/lib/systemd/resolved.conf.d/50-vilna-dns.conf
install -D -m 0644 %{SOURCE15} %{buildroot}%{_prefix}/lib/NetworkManager/conf.d/dns-vilna.conf
install -D -m 0755 %{SOURCE26} %{buildroot}%{_prefix}/lib/NetworkManager/dispatcher.d/50-vilna-link-dns-fallback
install -D -m 0644 %{SOURCE16} %{buildroot}%{_tmpfilesdir}/vilna-dns.conf
# An admin zone replaces the zone of the same name in /usr/lib/firewalld.
install -D -m 0644 %{SOURCE28} %{buildroot}%{_sysconfdir}/firewalld/zones/public.xml
install -D -m 0755 %{SOURCE17} %{buildroot}%{_prefix}/lib/snapper/plugins/20-vilna-loader-preferred.snapper
install -D -m 0755 %{SOURCE18} %{buildroot}%{_libexecdir}/vilna/health-last-working
install -D -m 0644 %{SOURCE19} %{buildroot}%{_unitdir}/health-checker.service.d/50-vilna-last-working.conf
install -D -m 0755 %{SOURCE34} %{buildroot}%{_libexecdir}/health-checker/vilna-login-screen.sh
install -D -m 0644 %{SOURCE35} %{buildroot}%{_unitdir}/health-checker.service.d/50-vilna-after-login.conf
install -D -m 0755 %{SOURCE36} %{buildroot}%{_libexecdir}/vilna/boot-retry
install -D -m 0644 %{SOURCE37} %{buildroot}%{_unitdir}/health-checker.service.d/50-vilna-boot-retry.conf
install -D -m 0644 %{SOURCE20} %{buildroot}%{_unitdir}/sdbootutil-update-predictions.service.d/50-vilna-after-bless-boot.conf
install -D -m 0644 %{SOURCE21} %{buildroot}%{_datadir}/vilna/ptyxis/vilna.palette
install -D -m 0644 %{SOURCE22} %{buildroot}%{_datadir}/user-tmpfiles.d/vilna-ptyxis.conf
install -D -m 0644 %{SOURCE23} %{buildroot}%{_prefix}/lib/systemd/coredump.conf.d/50-vilna.conf
install -D -m 0755 %{SOURCE24} %{buildroot}%{_libexecdir}/vilna/gdm-fingerprint-overlay
install -D -m 0644 %{SOURCE25} %{buildroot}%{_userunitdir}/org.gnome.Shell@gdm.service.d/50-vilna-fingerprint.conf

install -D -m 0644 %{SOURCE27} %{buildroot}%{_prefix}/lib/systemd/system.conf.d/50-vilna-stop-timeout.conf
install -D -m 0644 %{SOURCE27} %{buildroot}%{_prefix}/lib/systemd/user.conf.d/50-vilna-stop-timeout.conf

install -D -m 0755 %{SOURCE29} %{buildroot}%{_libexecdir}/vilna/update-notice
install -D -m 0644 %{SOURCE30} %{buildroot}%{_userunitdir}/transactional-update-notifier.service.d/50-vilna.conf
install -D -m 0755 %{SOURCE31} %{buildroot}%{_libexecdir}/vilna/not-metered
# x86_64_v3-transactional-update starts even when the update is skipped, and
# downloads packages of its own.
for unit in transactional-update x86_64_v3-transactional-update; do
  install -D -m 0644 %{SOURCE32} %{buildroot}%{_unitdir}/$unit.service.d/50-vilna-metered.conf
done
install -D -m 0644 %{SOURCE33} %{buildroot}%{_unitdir}/vilna-update-now.service
install -D -m 0755 %{SOURCE48} %{buildroot}%{_libexecdir}/vilna/update-size
install -D -m 0644 %{SOURCE49} %{buildroot}%{_unitdir}/vilna-update-size.service

install -D -m 0644 %{SOURCE44} %{buildroot}%{_prefix}/etc/chrony.d/pool.conf
install -D -m 0755 %{SOURCE45} %{buildroot}%{_libexecdir}/vilna/clock-rescue
install -D -m 0644 %{SOURCE46} %{buildroot}%{_unitdir}/vilna-clock-rescue.service
install -D -m 0644 %{SOURCE47} %{buildroot}%{_unitdir}/vilna-clock-rescue.timer
# Enabled for installed systems too, where no preset runs again.
install -d %{buildroot}%{_unitdir}/timers.target.wants
ln -s ../vilna-clock-rescue.timer %{buildroot}%{_unitdir}/timers.target.wants/

install -D -m 0755 %{SOURCE40} %{buildroot}%{_libexecdir}/vilna/settings-words
install -D -m 0644 %{SOURCE41} %{buildroot}%{_datadir}/vilna/settings-words.toml
install -D -m 0644 %{SOURCE42} %{buildroot}%{_sysconfdir}/gnome_defaults.conf
install -D -m 0644 %{SOURCE43} %{buildroot}%{_prefix}/etc/distrobox/distrobox.conf

# Memory running short (VilnaOS #1094): the multi-gen LRU and GNOME Shell.
install -D -m 0644 %{SOURCE50} %{buildroot}%{_tmpfilesdir}/vilna-mglru.conf
install -D -m 0644 %{SOURCE51} %{buildroot}%{_unitdir}/user@.service.d/50-vilna-shell.conf
install -D -m 0644 %{SOURCE52} %{buildroot}%{_unitdir}/user.slice.d/50-vilna-shell.conf
install -D -m 0644 %{SOURCE53} %{buildroot}%{_unitdir}/user-.slice.d/50-vilna-shell.conf
install -D -m 0644 %{SOURCE54} %{buildroot}%{_userunitdir}/session.slice.d/50-vilna-shell.conf
install -D -m 0644 %{SOURCE55} %{buildroot}%{_userunitdir}/org.gnome.Shell@.service.d/50-vilna-shell.conf
install -D -m 0644 %{SOURCE56} %{buildroot}%{_userunitdir}/app-.scope.d/50-vilna-app-oom.conf

# Everyday words for the search of GNOME Settings, put back after an update
# of a panel. It also runs when this package is installed after the panels.
%transfiletriggerin -n gnome-branding-Vilna -- %{_datadir}/applications
%{_libexecdir}/vilna/settings-words || :

%files -n gio-branding-Vilna
%config(noreplace) %{_sysconfdir}/gnome_defaults.conf

%files -n distrobox-branding-Vilna
%dir %{_prefix}/etc/distrobox
%{_prefix}/etc/distrobox/distrobox.conf

%files -n gnome-branding-Vilna
%{_libexecdir}/vilna/settings-words
%{_datadir}/vilna/settings-words.toml
%dir %{_prefix}/lib/systemd/system.conf.d
%{_prefix}/lib/systemd/system.conf.d/50-vilna-stop-timeout.conf
%dir %{_prefix}/lib/systemd/user.conf.d
%{_prefix}/lib/systemd/user.conf.d/50-vilna-stop-timeout.conf
%dir %{_datadir}/glib-2.0
%dir %{_datadir}/glib-2.0/schemas
%{_datadir}/glib-2.0/schemas/30_Vilna.gschema.override
%{_prefix}/etc/sudoers.d/50-vilna
%{_datadir}/polkit-1/rules.d/49-vilna.rules
%dir %{_prefix}/etc/transactional-update.conf.d
%{_prefix}/etc/transactional-update.conf.d/50-vilna-desktop.conf
%dir %{_prefix}/lib/snapper
%dir %{_prefix}/lib/snapper/plugins
%{_prefix}/lib/snapper/plugins/20-vilna-loader-preferred.snapper
%dir %{_libexecdir}/vilna
%{_libexecdir}/vilna/health-last-working
%{_libexecdir}/vilna/boot-retry
%{_libexecdir}/vilna/gdm-fingerprint-overlay
%{_libexecdir}/vilna/update-notice
%{_libexecdir}/vilna/not-metered
%{_unitdir}/vilna-update-now.service
%{_libexecdir}/vilna/update-size
%{_unitdir}/vilna-update-size.service
%dir %{_unitdir}/transactional-update.service.d
%{_unitdir}/transactional-update.service.d/50-vilna-metered.conf
%dir %{_unitdir}/x86_64_v3-transactional-update.service.d
%{_unitdir}/x86_64_v3-transactional-update.service.d/50-vilna-metered.conf
%dir %{_userunitdir}/transactional-update-notifier.service.d
%{_userunitdir}/transactional-update-notifier.service.d/50-vilna.conf
%dir %{_userunitdir}/org.gnome.Shell@gdm.service.d
%{_userunitdir}/org.gnome.Shell@gdm.service.d/50-vilna-fingerprint.conf
%dir %{_unitdir}/health-checker.service.d
%{_unitdir}/health-checker.service.d/50-vilna-last-working.conf
%{_unitdir}/health-checker.service.d/50-vilna-after-login.conf
%{_unitdir}/health-checker.service.d/50-vilna-boot-retry.conf
%dir %{_libexecdir}/health-checker
%{_libexecdir}/health-checker/vilna-login-screen.sh
%dir %{_unitdir}/sdbootutil-update-predictions.service.d
%{_unitdir}/sdbootutil-update-predictions.service.d/50-vilna-after-bless-boot.conf
%dir %{_prefix}/lib/systemd/logind.conf.d
%{_prefix}/lib/systemd/logind.conf.d/zzz-vilna.conf
%dir %{_prefix}/lib/systemd/coredump.conf.d
%{_prefix}/lib/systemd/coredump.conf.d/50-vilna.conf
%dir %{_datadir}/gnome-initial-setup
%{_datadir}/gnome-initial-setup/vendor.conf
%{_userunitdir}/distrobox-upgrade-all.service
%{_userunitdir}/distrobox-upgrade-all.timer
%dir %{_userunitdir}/gnome-session-manager@gnome-initial-setup.service.d
%{_userunitdir}/gnome-session-manager@gnome-initial-setup.service.d/50-vilna-stop.conf
%dir %{_datadir}/vilna
%dir %{_datadir}/vilna/ptyxis
%{_datadir}/vilna/ptyxis/vilna.palette
%{_datadir}/user-tmpfiles.d/vilna-ptyxis.conf
%{_tmpfilesdir}/vilna-mglru.conf
%dir %{_unitdir}/user@.service.d
%{_unitdir}/user@.service.d/50-vilna-shell.conf
%dir %{_unitdir}/user.slice.d
%{_unitdir}/user.slice.d/50-vilna-shell.conf
%dir %{_unitdir}/user-.slice.d
%{_unitdir}/user-.slice.d/50-vilna-shell.conf
%dir %{_userunitdir}/session.slice.d
%{_userunitdir}/session.slice.d/50-vilna-shell.conf
%dir %{_userunitdir}/org.gnome.Shell@.service.d
%{_userunitdir}/org.gnome.Shell@.service.d/50-vilna-shell.conf
%dir %{_userunitdir}/app-.scope.d
%{_userunitdir}/app-.scope.d/50-vilna-app-oom.conf

%files -n systemd-presets-branding-Vilna
%{_presetdir}/87-default-Vilna.preset
%{_presetdir}/90-default-Vilna.preset
%{_userpresetdir}/87-default-Vilna-user.preset

%files -n x86_64_v3-branding-Vilna
%{_unitdir}/x86_64_v3-transactional-update.service

%files -n chrony-pool-Vilna
%dir %{_prefix}/etc/chrony.d
%{_prefix}/etc/chrony.d/pool.conf
%dir %{_libexecdir}/vilna
%{_libexecdir}/vilna/clock-rescue
%{_unitdir}/vilna-clock-rescue.service
%{_unitdir}/vilna-clock-rescue.timer
%dir %{_unitdir}/timers.target.wants
%{_unitdir}/timers.target.wants/vilna-clock-rescue.timer

%files -n NetworkManager-branding-Vilna
%dir %{_prefix}/lib/NetworkManager
%dir %{_prefix}/lib/NetworkManager/conf.d
%{_prefix}/lib/NetworkManager/conf.d/conncheck-vilna.conf
%{_prefix}/lib/NetworkManager/conf.d/dns-vilna.conf
%dir %{_prefix}/lib/NetworkManager/dispatcher.d
%{_prefix}/lib/NetworkManager/dispatcher.d/50-vilna-link-dns-fallback
%dir %{_prefix}/lib/systemd/resolved.conf.d
%{_prefix}/lib/systemd/resolved.conf.d/50-vilna-dns.conf
%{_tmpfilesdir}/vilna-dns.conf
%attr(0750,root,root) %dir %{_sysconfdir}/firewalld
%attr(0750,root,root) %dir %{_sysconfdir}/firewalld/zones
%config(noreplace) %{_sysconfdir}/firewalld/zones/public.xml

%post -n gnome-branding-Vilna
%tmpfiles_create %{_tmpfilesdir}/vilna-mglru.conf

%post -n NetworkManager-branding-Vilna
%tmpfiles_create %{_tmpfilesdir}/vilna-dns.conf

%changelog
