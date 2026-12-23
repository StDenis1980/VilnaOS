#
# spec file for package vilna-presets
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

Name:           vilna-presets
Version:        0.12
Release:        0
Summary:        Vilna defaults for which systemd services are enabled
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        50-vilna.preset
Source1:        50-vilna-user.preset
Source2:        99-vilna-default.preset
Source3:        99-vilna-default-user.preset
BuildRequires:  systemd-rpm-macros
BuildArch:      noarch
# Adds Vilna's changes on top of the Aeon presets. Becomes
# systemd-presets-branding-Vilna (replacing systemd-presets-branding-Aeon)
# once the Aeon preset file is copied here, see obs/README.md.

%description
Service presets for Vilna: samba and openssh stay installed but are
not enabled by default; Avahi is on, so that printers and scanners on the
network are found; the security layer's socket and its
confirmation agent, Gloxi for every person, the shared local model and the first-boot install of default Flatpak apps and the finishing of
new homes (vilna-home-setup) are enabled, and so is
NetworkManager. For each person, the weekly update of programs from .deb
files is enabled, and so are the unlock of the «Login» keyring with the
key in the TPM (vilna-keyring-tpm) and the note about files only in the
cloud on a Windows disk (vilna-windisk). Every unit that no preset names
stays off.

%prep

%build

%install
install -D -m 0644 %{SOURCE0} %{buildroot}%{_presetdir}/50-vilna.preset
install -D -m 0644 %{SOURCE1} %{buildroot}%{_userpresetdir}/50-vilna.preset
install -D -m 0644 %{SOURCE2} %{buildroot}%{_presetdir}/99-vilna-default.preset
install -D -m 0644 %{SOURCE3} %{buildroot}%{_userpresetdir}/99-vilna-default.preset

%files
%{_presetdir}/50-vilna.preset
%{_userpresetdir}/50-vilna.preset
%{_presetdir}/99-vilna-default.preset
%{_userpresetdir}/99-vilna-default.preset

%changelog
