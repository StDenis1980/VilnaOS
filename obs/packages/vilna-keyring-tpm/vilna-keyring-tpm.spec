#
# spec file for package vilna-keyring-tpm
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# After a fingerprint login no password is typed, so pam_gnome_keyring
# cannot unlock the «Login» keyring and the first program that wants a
# secret asks for the password. Decision of Denys, 2026-12-01 (option A):
# the person may turn on, on the «Fingerprint» page, a random key sealed
# by systemd-creds for their user (TPM and host key) that the keyring is
# re-encrypted with; the user unit vilna-keyring-tpm.service unlocks the
# keyring with it after every login, before the autostarted programs.
# The password is stored nowhere. Nothing changes in PAM. Off until the
# person turns it on; vilna-presets enables the user unit, which does
# nothing without the key file.

Name:           vilna-keyring-tpm
Version:        0.1
Release:        0
Summary:        Unlocks the GNOME Login keyring with a key sealed in the TPM
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        vilna-keyring-tpm
Source1:        vilna-keyring-tpm.service
BuildRequires:  python3-base >= 3.11
BuildRequires:  systemd-rpm-macros
Requires:       gnome-keyring
Requires:       python3-base >= 3.11
Requires:       python3-gobject
# systemd-creds --user (user-scoped credentials) came with systemd 256.
Requires:       systemd >= 256
BuildArch:      noarch
%{?systemd_requires}

%description
vilna-keyring-tpm re-encrypts the «Login» keyring with a random key that
systemd-creds seals for this person with the TPM and the host key, and
unlocks the keyring with it after each login, by fingerprint or by
password. The password is not stored; a recovery copy of the key is
encrypted with the login password of the moment it was turned on. It is
off until the person turns it on on the «Fingerprint» page of the Vilna
settings (or runs "vilna-keyring-tpm on").

%prep

%build

%install
install -D -m 0755 %{SOURCE0} %{buildroot}%{_bindir}/vilna-keyring-tpm
install -D -m 0644 %{SOURCE1} %{buildroot}%{_userunitdir}/vilna-keyring-tpm.service

%check
python3 -I %{buildroot}%{_bindir}/vilna-keyring-tpm status

%post
%systemd_user_post vilna-keyring-tpm.service

%preun
%systemd_user_preun vilna-keyring-tpm.service

%files
%{_bindir}/vilna-keyring-tpm
%{_userunitdir}/vilna-keyring-tpm.service

%changelog
