#
# spec file for package fprintd
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# fprintd (GPL-2.0-or-later), the fingerprint service and its PAM module,
# from the upstream release tarball with one Vilna patch: pam_fprintd
# takes how many tries it gives before the password from
# /etc/vilna/fingerprint.conf, 5 when the file is missing (upstream: 3,
# set only on the PAM line), and on the login and lock screens
# (gdm-fingerprint) waits for a finger without a time limit; sudo, polkit
# and the rest keep 30 seconds (upstream: 30 everywhere). The small sensors of many laptops match the
# right finger about 7 times in 10, so 3 tries often ended at the password
# (Denys, 2026-11-30). After a timeout pam_fprintd returned
# PAM_AUTHINFO_UNAVAIL and GNOME's login screen took the fingerprint for
# unavailable until the screen was shown again (Denys, 2026-12-02).
# The Vilna files (the config reader built into pam_fprintd, the helper and
# the polkit action) are GPL-3.0-or-later like the rest of the repository,
# so the package is GPL-2.0-or-later AND GPL-3.0-or-later and ships both texts.
# vilna-fingerprint-settings shows and writes the file; the «Fingerprint»
# page of the Vilna settings and Gloxi's settings tool run it through
# pkexec (org.vilna.fingerprint.settings).
#
# The patch is ours to keep: follow Tumbleweed's version (_service) and
# check that it still applies. "+vilnaN" keeps this build above
# Tumbleweed's of the same version, so the image takes it. Unlike
# Factory's spec, the hardware Supplements and baselibs (32-bit PAM) are
# left out: patterns-vilna requires fprintd and fprintd-pam on every
# computer, and Vilna has no 32-bit programs that log in.

%global upstream_version 1.94.5

Name:           fprintd
Version:        %{upstream_version}+vilna2
Release:        0
Summary:        D-Bus service for Fingerprint reader access
License:        GPL-2.0-or-later AND GPL-3.0-or-later
Group:          Productivity/Security
URL:            https://fprint.freedesktop.org/
# Fetched by OBS from gitlab.freedesktop.org and checked against its SHA-256 (_service).
Source0:        fprintd-v%{upstream_version}.tar.bz2
Source1:        vilna-fingerprint-conf.c
Source2:        vilna-fingerprint-conf.h
Source3:        vilna-fingerprint-conf-test.c
Source4:        vilna-fingerprint-settings
Source5:        org.vilna.fingerprint.settings.policy
Source6:        LICENSE.GPL-3.0
Patch0:         vilna-fingerprint-conf.patch
BuildRequires:  c_compiler
BuildRequires:  meson >= 0.46.1
BuildRequires:  pam-devel
BuildRequires:  perl
BuildRequires:  pkgconfig
BuildRequires:  python3-base
BuildRequires:  pkgconfig(dbus-glib-1)
BuildRequires:  pkgconfig(glib-2.0)
BuildRequires:  pkgconfig(libfprint-2) >= 1.94.9
BuildRequires:  pkgconfig(libsystemd)
BuildRequires:  pkgconfig(polkit-gobject-1)
BuildRequires:  pkgconfig(systemd)
ExcludeArch:    s390 s390x
%{?systemd_requires}

%description
D-Bus service to access fingerprint readers. This build carries the Vilna
patch that reads the PAM module's tries and timeout from
/etc/vilna/fingerprint.conf.

%package pam
Summary:        PAM module for fingerprint authentication
License:        GPL-2.0-or-later AND GPL-3.0-or-later
Group:          System/Libraries
Requires:       %{name} = %{version}
Requires:       python3-base
Requires(postun): coreutils
Requires(postun): pam
Requires(postun): pam-config
Obsoletes:      pam_fprint < 0.2-7
Provides:       pam_fprint = %{version}-%{release}

%description pam
PAM module that uses the fprintd D-Bus service for fingerprint
authentication, with Vilna's settings for tries and timeout
(vilna-fingerprint-settings).

%lang_package

%prep
%autosetup -p1 -n fprintd-v%{upstream_version}
cp %{SOURCE1} %{SOURCE2} pam/
cp %{SOURCE6} .

%build
%meson -Dgtk_doc=false -Dpam=true -Dpam_modules_dir=%{_pam_moduledir}
%meson_build

%install
%meson_install
install -d %{buildroot}%{_sbindir}
ln -s %{_sbindir}/service %{buildroot}%{_sbindir}/rc%{name}
find %{buildroot} -type f -name "*.la" -delete
mkdir -p %{buildroot}%{_localstatedir}/lib/fprint
install -Dm 0755 %{SOURCE4} %{buildroot}%{_libexecdir}/vilna/fingerprint-settings
install -Dm 0644 %{SOURCE5} %{buildroot}%{_datadir}/polkit-1/actions/org.vilna.fingerprint.settings.policy
%find_lang %{name} %{?no_lang_C}

%check
gcc %{optflags} -Ipam -o vilna-fingerprint-conf-test %{SOURCE3} pam/vilna-fingerprint-conf.c
./vilna-fingerprint-conf-test
grep -q 'vilna_fingerprint_conf_read (VILNA_FINGERPRINT_CONF' pam/pam_fprintd.c
python3 -I %{buildroot}%{_libexecdir}/vilna/fingerprint-settings set 0 30 && exit 1 || test $? -eq 2

%pre
%service_add_pre fprintd.service

%post
%service_add_post fprintd.service

%preun
%service_del_preun fprintd.service

%postun
%service_del_postun fprintd.service

%postun pam
if [ "$1" = "0" ]; then
	%{_sbindir}/pam-config -d --fprintd ||:
fi

%files
%license COPYING LICENSE.GPL-3.0
%doc README AUTHORS TODO
%{_sbindir}/rc%{name}
%{_bindir}/fprintd-*
%{_libexecdir}/fprintd
%config %{_sysconfdir}/fprintd.conf
%{_datadir}/dbus-1/system.d/net.reactivated.Fprint.conf
%{_datadir}/dbus-1/system-services/net.reactivated.Fprint.service
%{_datadir}/polkit-1/actions/net.reactivated.fprint.device.policy
%{_localstatedir}/lib/fprint
%{_unitdir}/fprintd.service
%{_mandir}/man1/fprintd.1%{?ext_man}
%exclude %{_datadir}/dbus-1/interfaces/net.reactivated.Fprint.*.xml

%files lang -f %{name}.lang

%files pam
%license COPYING LICENSE.GPL-3.0
%doc pam/README
%{_pam_moduledir}/pam_fprintd.so
%{_mandir}/man8/pam_fprintd.8%{?ext_man}
%dir %{_libexecdir}/vilna
%{_libexecdir}/vilna/fingerprint-settings
%{_datadir}/polkit-1/actions/org.vilna.fingerprint.settings.policy

%changelog
