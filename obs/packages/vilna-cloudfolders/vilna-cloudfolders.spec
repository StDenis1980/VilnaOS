#
# spec file for package vilna-cloudfolders
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# A program, not a library: built for the primary Python only.
%define pythons python3
%global appid io.github.stdenis1980.VilnaCloudFolders
# Version comes from cloudfolders/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-cloudfolders
Version:        0.1.0~dev0
Release:        0
Summary:        Cloud folders kept on the device or opened on demand
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module wheel}
BuildRequires:  desktop-file-utils
BuildRequires:  fdupes
BuildRequires:  hicolor-icon-theme
BuildRequires:  python-rpm-macros
BuildRequires:  systemd-rpm-macros
Requires:       python3 >= 3.11
# Folders kept on the device (sync_list) and folders on demand (rclone mount
# with a VFS cache), ADR 0036.
Requires:       onedrive >= 2.5
Requires:       rclone
Requires:       fuse3
# gio trash: the copy on the device goes to the Trash, never deleted outright.
Requires:       glib2-tools
# The window.
Requires:       python3-gobject
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
# The state emblems in Files and on the notification (symbolic/emblems).
Requires:       vilna-icon-theme >= 0.4
BuildArch:      noarch

%description
«Хмарні теки» (Cloud Folders) of Vilna OS: one window where each folder of a
cloud account is kept on this device (the onedrive client, a full copy that
works offline), opened on demand (rclone mount with a size-limited cache) or
not synced. Each folder lives in exactly one place, build folders such as
node_modules are skipped, and the copy on the device goes to the Trash only
after its changes were sent to the cloud.

The window is vilna-cloud-folders-gui; the command line vilna-cloud-folders
does the same, and Gloxi reaches it only through Herkos
(vilna-mcp-cloudfolders).

%prep
%autosetup -p1

%build
%pyproject_wheel

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -D -m 0644 data/%{appid}.desktop %{buildroot}%{_datadir}/applications/%{appid}.desktop
install -D -m 0644 data/vilna-cloud-folders.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/vilna-cloud-folders.svg
install -D -m 0644 data/vilna-cloud-folders-symbolic.svg %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps/vilna-cloud-folders-symbolic.svg
install -D -m 0644 data/systemd/vilna-cloud-sync@.service %{buildroot}%{_userunitdir}/vilna-cloud-sync@.service
install -D -m 0644 data/systemd/vilna-cloud-mount@.service %{buildroot}%{_userunitdir}/vilna-cloud-mount@.service

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/%{appid}.desktop
%pytest

%files
%license LICENSE
%doc README.md
%{_bindir}/vilna-cloud-folders
%{_bindir}/vilna-cloud-folders-gui
%{python_sitelib}/vilna_cloudfolders
%{python_sitelib}/vilna_cloudfolders-*.dist-info
%{_datadir}/applications/%{appid}.desktop
%{_datadir}/icons/hicolor/scalable/apps/vilna-cloud-folders.svg
%{_datadir}/icons/hicolor/symbolic/apps/vilna-cloud-folders-symbolic.svg
%{_userunitdir}/vilna-cloud-sync@.service
%{_userunitdir}/vilna-cloud-mount@.service

%changelog
