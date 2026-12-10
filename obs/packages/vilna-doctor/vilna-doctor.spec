#
# spec file for package vilna-doctor
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# One report for the alpha testers: what is wrong with this computer.
# vilna-doctor reads systemctl, journalctl and /proc and prints failed
# services, error counts per service (never journal messages), free space,
# memory and the hardware report. It sends nothing and writes nothing: the
# person reads the text and pastes it into the form only if they want to.

Name:           vilna-doctor
Version:        0.1
Release:        0
Summary:        One report of what is wrong with this computer, for testers
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        vilna-doctor
BuildRequires:  python3-base >= 3.11
Requires:       python3-base >= 3.11
Recommends:     vilna-hw-report
BuildArch:      noarch

%description
vilna-doctor prints the system and kernel version, the services that failed,
how many errors each service wrote to the journal since the start (names and
counts, never the messages), free space, memory and swap, uptime and the
hardware report. The computer name and the user name are replaced by an
ellipsis, and nothing is sent.

%prep

%build

%install
install -D -m 0755 %{SOURCE0} %{buildroot}%{_bindir}/vilna-doctor

%check
python3 -I %{buildroot}%{_bindir}/vilna-doctor > /dev/null

%files
%{_bindir}/vilna-doctor

%changelog
