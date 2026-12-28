#
# spec file for package vilna-shim-check
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# The Microsoft certificates of 2011 that Secure Boot computers trust expired
# in 2026 and are replaced by those of 2023. A shim signed for only one of
# them does not start on part of the computers, so the image build checks
# the shim it ships (obs/images/*/config.sh).

Name:           vilna-shim-check
Version:        0.1
Release:        0
Summary:        Checks that the Secure Boot shim is signed for old and new computers
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        vilna-shim-check
BuildRequires:  python3-base >= 3.11
Requires:       python3-base >= 3.11
BuildArch:      noarch

%description
vilna-shim-check reads the signatures of the Secure Boot shim and fails
unless it is signed both under the Microsoft UEFI CA of 2011 and under the
one of 2023. It changes nothing.

%prep

%build

%install
install -D -m 0755 %{SOURCE0} %{buildroot}%{_bindir}/vilna-shim-check

%check
python3 -I -c 'import runpy; runpy.run_path("%{buildroot}%{_bindir}/vilna-shim-check")'

%files
%{_bindir}/vilna-shim-check

%changelog
