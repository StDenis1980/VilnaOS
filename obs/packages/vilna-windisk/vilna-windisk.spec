#
# spec file for package vilna-windisk
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# A tool program, not a library: built for the primary Python only.
%define pythons python3
# Version comes from windisk/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-windisk
Version:        0.1.0~dev0
Release:        0
Summary:        Opens cloud folders of a Windows disk read-only and explains cloud-only files
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
BuildRequires:  python-rpm-macros
BuildRequires:  systemd-rpm-macros
Requires:       python3 >= 3.11
# udisks reads mount options from udev properties since 2.10.
Requires:       udisks2 >= 2.10
# The fallback driver when ntfs3 is missing.
Requires:       ntfs-3g
# The user service: mounts and notifications through Gio.
Requires:       python3-gobject
Requires:       typelib(Gio) = 2.0
# gio set: the emblem on a folder with files only in the cloud.
Requires:       glib2-tools
# The state emblems in Files and on the notification (symbolic/emblems).
Requires:       vilna-icon-theme >= 0.4
BuildArch:      noarch
%{?systemd_requires}

%description
Windows next to Vilna: NTFS partitions on internal disks are opened with the
ntfs3 kernel driver and read-only (openSUSE blacklists ntfs3; this package
allows it). ntfs3 shows OneDrive and Dropbox folders with "Files On-Demand"
as folders, where ntfs-3g shows broken links. A user service tells the person
when such a folder has files that are only in the cloud, and what to do in
Windows. Nothing is written to the Windows disk.

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -Dm0644 data/60-blacklist_fs-ntfs3.conf %{buildroot}%{_sysconfdir}/modprobe.d/60-blacklist_fs-ntfs3.conf
install -Dm0644 data/61-vilna-windows-ntfs.rules %{buildroot}%{_udevrulesdir}/61-vilna-windows-ntfs.rules
install -Dm0644 data/vilna-windisk.service %{buildroot}%{_userunitdir}/vilna-windisk.service

%check
%pytest

%post
%udev_rules_update
%systemd_user_post vilna-windisk.service

%preun
%systemd_user_preun vilna-windisk.service

%postun
%udev_rules_update

%files
%license LICENSE
%doc README.md
%config(noreplace) %{_sysconfdir}/modprobe.d/60-blacklist_fs-ntfs3.conf
%{_udevrulesdir}/61-vilna-windows-ntfs.rules
%{_userunitdir}/vilna-windisk.service
%{_bindir}/vilna-windisk
%{python_sitelib}/vilna_windisk
%{python_sitelib}/vilna_windisk-*.dist-info

%changelog
