#
# spec file for package patterns-vilna
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

Name:           patterns-vilna
Version:        0.39
Release:        0
Summary:        Patterns for Vilna OS
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
ExclusiveArch:  x86_64

%description
The patterns of Vilna OS. vilna_base is the whole Vilna system: the
Aeon Desktop base with Vilna branding and the Vilna components.

%package base
Summary:        Vilna OS base system
Group:          Metapackages
Provides:       pattern() = vilna_base
Provides:       pattern-icon() = pattern-generic
Provides:       pattern-order() = 1000
Provides:       pattern-visible()
# Vilna branding and components (image/docs/composition.md, section 4).
# Vilna-release provides distribution-release, which Aeon's packages need.
Requires:       Vilna-release
# The openSUSE Tumbleweed repositories (oss, non-oss, update) as a zypp
# service; without it the system never updates (VM test of Build7.2).
# Here and not in Vilna-release, which KIWI installs in its bootstrap:
# see the comment there.
Requires:       openSUSE-repos-Tumbleweed
Requires:       distribution-logos-Vilna
Requires:       vilna-presets
Requires:       sandro
Requires:       sandro-agent
# Programs Gloxi may use (Tinta Office); each stays off until turned on.
Requires:       sandro-manifests
Requires:       gloxi
Requires:       gloxi-session
# The model weights, so the installer and the first talk work offline (ADR 0006).
Requires:       vilna-model-default
Requires:       vilna-mcp-files
Requires:       vilna-backup
# Crash reports and feedback, only as the person answered in the installer (ADR 0018).
Requires:       vilna-reportd
Requires:       vilna-feedback
Requires:       vilna-mcp-backup
# Cloud folders kept on the device or on demand (ADR 0036).
Requires:       vilna-cloudfolders
Requires:       vilna-mcp-cloudfolders
Requires:       vilna-mcp-settings
# What the computer is and what is wrong with it, for Gloxi and the Observer agents (ADR 0038).
Requires:       vilna-mcp-hardware
Requires:       vilna-mcp-speedtest
Requires:       vilna-mcp-reminders
Requires:       vilna-mcp-news
Requires:       vilna-mcp-rates
Requires:       vilna-mcp-weather
Requires:       vilna-mcp-websearch
Requires:       vilna-mcp-calendar
# Mail through Gloxi: reading, drafts, sending only after a yes (ADR 0030).
Requires:       vilna-mcp-mail
# The desktop, the portals' app permissions and other apps' windows (ADR 0031).
Requires:       vilna-mcp-desktop
# Programs through Gloxi and Sandro (ADR 0012).
Requires:       vilna-mcp-apps
Requires:       vilna-flatpak-defaults
# A double click on a .deb file installs it in a hidden Debian container
# (distrobox, below; ADR 0034).
Requires:       vilna-deb
# Windows next to Vilna: its internal NTFS partitions read-only through ntfs3,
# so OneDrive and Dropbox folders open, and a note on files only in the cloud
# (ADR 0035).
Requires:       vilna-windisk
# "Erase everything" before the computer is sold or given away (ADR 0044).
Requires:       vilna-erase
# "Make a searchable PDF" from scans and photos, with the OCR data (#1122).
Requires:       vilna-pdf-search
Requires:       gnome-shell-extension-vilna
# The dock (docs/design/desktop/README.md), set up in vilna-branding.
Requires:       gnome-shell-extension-dash-to-dock
# Translations of the GNOME desktop. openSUSE puts them in *-lang
# packages that only supplement the program, and the image installs
# required packages alone (KIWI onlyRequired, zypp solver.onlyRequires):
# in the VM test of Build15.6 GNOME Initial Setup, the search and the
# rest of the Shell stayed in English after the person chose Українська.
# Firefox and the other Flatpak apps get theirs from Flathub
# (vilna-flatpak-defaults sets the main languages of ADR 0009).
Requires:       gnome-shell-lang
Requires:       mutter-lang
Requires:       gnome-initial-setup-lang
Requires:       gnome-control-center-lang
Requires:       gnome-settings-daemon-lang
Requires:       gnome-session-lang
Requires:       gnome-desktop-lang
Requires:       gdm-lang
Requires:       nautilus-lang
Requires:       gnome-software-lang
Requires:       ptyxis-lang
Requires:       gtk4-lang
Requires:       gtk3-lang
Requires:       libadwaita-lang
Requires:       glib2-lang
# The names of the folders in the home («Документи», «Завантаження») and the
# question about renaming them.
Requires:       xdg-user-dirs-lang
Requires:       xdg-user-dirs-gtk-lang
Requires:       vilna-software-picks
# Office documents from Windows keep their page layout (issue #776):
# Caladea and Liberation have the metrics of Cambria, Arial, Times New
# Roman and Courier New; Carlito (Calibri) comes with the Aeon list below.
# Flatpak apps see the system's fonts under /run/host/fonts.
Requires:       google-caladea-fonts
Requires:       liberation-fonts
# Network and USB printers and scanners without their maker's driver
# (issue #776): eSCL and WSD scanning (sane-airscan), IPP over USB
# (ipp-usb) and a program to scan with. Printing itself is CUPS, below.
Requires:       sane-airscan
Requires:       ipp-usb
# A printer found on the network is printed to by its .local name: Avahi
# resolves it for every program through nss-mdns.
Requires:       nss-mdns
# The firewall the preset enables (issue #769); zypp-no-recommends means it
# comes only if named here.
Requires:       firewalld
Requires:       simple-scan
Requires:       simple-scan-lang
# VPN (ADR 0027): Proton VPN, offered first (openSUSE's package), and
# Mullvad (Mullvad's RPM with our scriptlets, obs/packages/mullvad-vpn).
# Their services stay off until the person chooses one.
Requires:       proton-vpn
Requires:       mullvad-vpn
# Tailscale (ADR 0027, a manual option): openSUSE's package. tailscaled
# stays off (openSUSE's default preset) until the person turns it on;
# its window is Trayscale from Flathub.
Requires:       tailscale
# NetBird (ADR 0027, a manual option): a WireGuard mesh from Germany whose
# server can run in the EU; openSUSE's packages, service off until chosen.
Requires:       netbird
Requires:       netbird-ui
# AppImages that people download themselves (Grok Bot, Cursor): their
# FUSE 2 runtime mounts the image with /usr/bin/fusermount, which only
# the fuse package has. Aeon ships libfuse2 and fusermount3 but not
# fusermount, so such an app starts once from an unpacked copy and then
# fails on every link it should open ("Cannot mount AppImage, please
# check your FUSE setup"), for example the sign-in callback.
Requires:       fuse
# Branding (composition.md, section 4.5): Vilna's own packages where
# Aeon or openSUSE set something for the distribution, the neutral
# *-branding-upstream ones elsewhere. The Aeon and openSUSE ones are
# swapped in the list below; these pin the providers the solver would
# otherwise pick from openSUSE.
# Every *-branding-openSUSE package is replaced (openSUSE trademark
# guidelines); obs/tools/check_images.py fails the build if one comes back.
Requires:       gio-branding-Vilna
Requires:       distrobox-branding-Vilna
Requires:       NetworkManager-branding-Vilna
# Boot splash "vilna" (image/plymouth); KIWI makes it the default theme.
Requires:       plymouth-branding-Vilna
Requires:       systemd-default-settings-branding-upstream
# Not yet packaged, added here once they build on OBS:
#   vilna-model-default   default model weights (ADR 0006, 0008)
#
# The requirements of patterns-aeon-base 5.0 (aeon_base, Tumbleweed of
# 2026-11-05), copied because that pattern cannot be installed with
# Vilna branding: it requires Aeon-release and
# distribution-logos-openSUSE-Aeon, which our Vilna-release and
# distribution-logos-Vilna replace, and malcontent-control, which
# Tumbleweed no longer has. Those three are left out, as is
# distribution-release (Vilna-release above), and
# systemd-repart-branding-Aeon: its repart.d is made for Aeon's tik
# installer and, on a ready KIWI disk, makes systemd-repart fail the
# first boot (no free space for the partitions it wants). The Aeon and
# openSUSE branding packages are replaced by Vilna's or upstream ones
# in place in the list below; systemd-icon-branding-openSUSE is dropped.
# Compare with
# `zypper info --requires patterns-aeon-base` when Aeon changes.
Requires:       coreutils
Requires:       aaa_base
Requires:       bash-completion
Requires:       systemd
Requires:       glibc
Requires:       xorg-x11-server
Requires:       xorg-x11-fonts-core
Requires:       ghostscript-fonts-std
Requires:       kernel-default
Requires:       bash
Requires:       util-linux
Requires:       gstreamer-plugins-bad
Requires:       NetworkManager
Requires:       shadow
Requires:       nautilus
Requires:       policycoreutils
Requires:       at-spi2-core
Requires:       udisks2
Requires:       curl
Requires:       yelp
Requires:       snapper
Requires:       gstreamer-plugins-good
Requires:       gnome-system-monitor
Requires:       gnome-bluetooth
Requires:       avahi
Requires:       gnome-online-accounts
Requires:       gnome-disk-utility
Requires:       orca
Requires:       xdg-user-dirs-gtk
Requires:       fprintd
# After a fingerprint login the «Login» keyring opens with a key sealed in
# the TPM, when the person turns it on (Denys, 2026-12-01).
Requires:       vilna-keyring-tpm
# Testers tell us their hardware with it (docs/hardware.md).
Requires:       vilna-hw-report
# One report after a hang or failure; the tester guide asks for it (#503).
Requires:       vilna-doctor
# The cards of the first login (#1008).
Requires:       vilna-welcome
# The image build checks the signatures of the shim with it (config.sh).
Requires:       vilna-shim-check
Requires:       gnome-software
Requires:       wget
Requires:       gnome-initial-setup
Requires:       gnome-color-manager
Requires:       xdg-utils
Requires:       branding-upstream
Requires:       system-config-printer-common
Requires:       sudo
Requires:       libgnomesu
Requires:       samba
Requires:       polkit-gnome
Requires:       ptyxis
Requires:       gnome-remote-desktop
Requires:       nautilus-share
Requires:       rpm
Requires:       xdg-desktop-portal-gnome
Requires:       procps
Requires:       unzip
Requires:       cups-pk-helper
Requires:       gzip
Requires:       iproute2
Requires:       ca-certificates
Requires:       openssh
Requires:       xdg-desktop-portal-gtk
Requires:       ca-certificates-mozilla
Requires:       btrfsprogs
Requires:       timezone
Requires:       tpm2-0-tss
Requires:       zypper
Requires:       desktop-file-utils
Requires:       ghostscript
Requires:       cups
Requires:       podman
Requires:       selinux-policy-targeted
Requires:       pam
# Older ones let any app leave its sandbox (CVE-2026-133845).
Requires:       flatpak >= 1.18.6
Requires:       adwaita-icon-theme
Requires:       upower
Requires:       dosfstools
Requires:       libnss_usrfiles2
Requires:       transactional-update
Requires:       audit
Requires:       filesystem
Requires:       pam-config
Requires:       iputils
Requires:       policycoreutils-python-utils
Requires:       glibc-locale
Requires:       sane-backends
Requires:       dejavu-fonts
Requires:       hostname
Requires:       terminfo-base
Requires:       /usr/bin/gzip
Requires:       google-roboto-fonts
Requires:       kdump
Requires:       less
Requires:       ethtool
Requires:       pipewire-pulseaudio
Requires:       chrony
# Time sources; without it zypper could pick openSUSE's zone.
Requires:       chrony-pool-Vilna
Requires:       gjs
Requires:       glibc-locale-base
Requires:       selinux-tools
Requires:       tpm2.0-tools
Requires:       busybox
Requires:       health-checker
Requires:       hwinfo
Requires:       ntfs-3g
Requires:       power-profiles-daemon
Requires:       cifs-utils
Requires:       cups-filters
Requires:       microos-tools
Requires:       ntfsprogs
Requires:       polkit-default-privs
Requires:       user(nobody)
Requires:       container-selinux
Requires:       distrobox
Requires:       gnome-keyring-pam
Requires:       systemd-boot
Requires:       glycin-loaders
Requires:       group(nobody)
Requires:       gvfs-backends
Requires:       noto-sans-fonts
Requires:       bolt
Requires:       coreutils-systemd
Requires:       efibootmgr
Requires:       google-droid-fonts
Requires:       irqbalance
Requires:       openSUSE-build-key
Requires:       /usr/bin/hostname
Requires:       adobe-sourcecodepro-fonts
Requires:       btrfsmaintenance
Requires:       exfatprogs
Requires:       gsettings-backend-dconf
Requires:       libmbim
Requires:       wtmpdb
Requires:       fcoe-utils
Requires:       google-opensans-fonts
Requires:       gpgme
Requires:       shim
Requires:       switcheroo-control
Requires:       xf86-input-libinput
Requires:       OpenPrintingPPDs
Requires:       adobe-sourcesanspro-fonts
Requires:       branding
Requires:       build-key
Requires:       fprintd-pam
# The fingerprint's messages («Place your finger…») in the person's
# language: openSUSE keeps them in fprintd-lang, which the image does not
# install by itself (KLX, 2026-12-02: sudo asked in English).
Requires:       fprintd-lang
Requires:       gcr-ssh-agent
Requires:       gstreamer-plugin-pipewire
Requires:       hicolor-icon-theme-branding-Vilna
Requires:       iio-sensor-proxy
Requires:       lastlog2
Requires:       noto-coloremoji-fonts
Requires:       pipewire-alsa
Requires:       python3-nautilus
Requires:       qemu-guest-agent
Requires:       system-config-printer-dbus-service
Requires:       vim-small
Requires:       zypper-needs-restarting
Requires:       NetworkManager-bluetooth
Requires:       adobe-sourceserifpro-fonts
Requires:       adwaita-fonts
Requires:       bluez-firmware
Requires:       canberra-gtk-play
Requires:       gcr-ssh-askpass
Requires:       gnome-user-docs
Requires:       google-carlito-fonts
Requires:       kernel-firmware-all
Requires:       systemd-coredump
Requires:       transactional-update-zypp-config
Requires:       udev-configure-printer
Requires:       yast2-logs
Requires:       NetworkManager-openconnect-gnome
Requires:       NetworkManager-openvpn-gnome
Requires:       NetworkManager-wifi
Requires:       alsa-ucm-conf
Requires:       combustion
Requires:       gcr3-ssh-askpass
Requires:       gnome-backgrounds
Requires:       health-checker-plugins-MicroOS
Requires:       hplip-hpijs
Requires:       libvulkan_intel
Requires:       libvulkan_radeon
Requires:       libvulkan_nouveau
Requires:       nautilus-extension-seahorse
Requires:       sdbootutil-snapper
# The first boot seals the disk key in the TPM (sdbootutil-enroll.service),
# as the Vilna installer leaves it: the live system cannot predict the
# new system's measurements (installer/src/vilna_installer/encryption.py).
Requires:       sdbootutil-enroll
Requires:       spice-vdagent
Requires:       system-group-wheel
Requires:       systemd-zram-service
Requires:       transactional-update-notifier
Requires:       uefi_mbr
Requires:       bluez-auto-enable-devices
Requires:       bluez-cups
Requires:       dracut-pcr-signature
Requires:       epson-inkjet-printer-escpr
Requires:       ghostscript-fonts-other
Requires:       gnome-control-center-color
Requires:       gnome-control-center-goa
Requires:       gnome-control-center-user-faces
Requires:       gnome-session-wayland
Requires:       gtk2-branding-upstream
Requires:       gtk3-branding-upstream
Requires:       gvfs-fuse
Requires:       libinput-udev
Requires:       openssh-askpass-gnome
Requires:       pinentry-gnome3
Requires:       seahorse-daemon
Requires:       sof-firmware
Requires:       systemd-experimental
Requires:       ucode-amd
Requires:       ucode-intel
Requires:       zypp-no-recommends
Requires:       bluez-obexd
Requires:       brltty-driver-speech-dispatcher
Requires:       gdm-branding-upstream
Requires:       gnome-branding-Vilna
Requires:       gnome-control-center-users
Requires:       gnome-menus-branding-upstream
Requires:       gnome-session-default-session
Requires:       gnome-shell-calendar
Requires:       gsf-office-thumbnailer
Requires:       gtk4-branding-upstream
Requires:       gvfs-backend-afc
Requires:       gvfs-backend-goa
Requires:       noto-emoji-fonts
Requires:       printer-driver-brlaser
Requires:       rsvg-thumbnailer
Requires:       speech-dispatcher-module-espeak
Requires:       systemd-presets-branding-Vilna
Requires:       zypp-excludedocs
Requires:       zypp-no-multiversion
Requires:       aeon-check
Requires:       chrome-gnome-shell
Requires:       gnome-shell-search-provider-nautilus
Requires:       gvfs-backend-samba
Requires:       ignition-dracut
Requires:       jxl-thumbnailer
Requires:       sdbootutil-rpm-scriptlets
Requires:       x86_64_v3-branding-Vilna

%package games
Summary:        Vilna OS games set
Group:          Metapackages
Provides:       pattern() = vilna_games
Provides:       pattern-icon() = pattern-generic
Provides:       pattern-order() = 1100
Provides:       pattern-visible()
# The controller rules of Steam. Not in vilna_base: their udev rules change who
# may use /dev/uinput, which the image keeps for root (ADR 0029). Whoever
# chooses games, and installs this set, gets the controllers working.
Requires:       steam-devices

%description games
The Vilna OS games set: the udev rules for Steam controllers and other game
controllers. Install it with transactional-update pkg install patterns-vilna-games
if you play with a controller. See docs/games.md.

%description base
The Vilna OS base system: Aeon Desktop (GNOME, transactional-update,
snapper, SELinux, Flatpak) with Vilna branding, the Gloxi assistant,
the Sandro permission gate, the Vilna MCP tools and the default
Flatpak apps.

%prep

%build

%install
mkdir -p %{buildroot}%{_docdir}/patterns-vilna
echo 'This file marks the pattern vilna_base to be installed.' \
    > %{buildroot}%{_docdir}/patterns-vilna/vilna_base.txt

echo 'This file marks the pattern vilna_games to be installed.' \
    > %{buildroot}%{_docdir}/patterns-vilna/vilna_games.txt

%files base
%dir %{_docdir}/patterns-vilna
%{_docdir}/patterns-vilna/vilna_base.txt

%files games
%dir %{_docdir}/patterns-vilna
%{_docdir}/patterns-vilna/vilna_games.txt

%changelog
