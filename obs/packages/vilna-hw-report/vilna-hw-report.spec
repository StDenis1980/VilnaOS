#
# spec file for package vilna-hw-report
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# The alpha testers tell us what hardware they have (docs/hardware.md,
# section 5). vilna-hw-report reads /sys, /proc and the libfprint hardware
# database and prints the models and drivers, never serial numbers, MAC
# addresses, the computer or user name. It sends nothing: the person reads
# the text and pastes it into the form only if they want to.

Name:           vilna-hw-report
Version:        0.1
Release:        0
Summary:        Shows the hardware of this computer and its drivers, for testers
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        vilna-hw-report
BuildRequires:  python3-base >= 3.11
Requires:       python3-base >= 3.11
# Device names; without them the report shows only the ids.
Recommends:     hwdata
BuildArch:      noarch

%description
vilna-hw-report prints the computer model, processor, memory, graphics,
NPU, Wi-Fi, Bluetooth, sound, camera, fingerprint sensor, TPM and
firmware of this computer, with the kernel driver of each, and every
device that has no driver. Serial numbers, MAC addresses, the computer
name and the user name are never read or shown, and nothing is sent.

%prep

%build

%install
install -D -m 0755 %{SOURCE0} %{buildroot}%{_bindir}/vilna-hw-report

%check
python3 -I %{buildroot}%{_bindir}/vilna-hw-report > /dev/null

%files
%{_bindir}/vilna-hw-report

%changelog
