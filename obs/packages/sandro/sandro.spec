#
# spec file for package herkos
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# The Python part (herkos-agent) is an application: primary Python only.
%define pythons python3
# Version comes from herkos/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           herkos
Version:        0.1.0~dev0
Release:        0
Summary:        Permission gate of Vilna OS
# herkosd links crates under MIT, Apache-2.0, Unicode-3.0, Unlicense, Zlib (vendor.tar.xz).
License:        GPL-3.0-or-later AND (Apache-2.0 OR MIT) AND Unicode-3.0
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
# The Rust crates of herkos/rs/Cargo.lock: OBS builds without network.
Source1:        vendor.tar.xz
BuildRequires:  cargo >= 1.85
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
# Owns the icon directories of herkos-agent (OBS filelist check).
BuildRequires:  hicolor-icon-theme
BuildRequires:  python-rpm-macros
BuildRequires:  sysuser-tools
BuildRequires:  systemd-rpm-macros
%sysusers_requires
# 50-herkos.rules: herkosd may start only its tool units. herkosd asks
# polkit (pkcheck) about Sandro's own actions, org.vilna.herkos.policy.
Requires:       polkit
# vilna-home-setup: restorecon, pgrep.
Requires:       policycoreutils
Requires:       procps
# With SELinux, systemd may connect a tool unit to herkosd only with this module.
Requires:       (herkos-selinux if selinux-policy-targeted)
# The tools run as the person (vilna-mcp-*@.service); packaged separately.
Recommends:     vilna-mcp-files
Recommends:     vilna-mcp-backup
Recommends:     vilna-mcp-cloudfolders
Recommends:     vilna-mcp-settings
Recommends:     vilna-mcp-calendar
Recommends:     vilna-mcp-mail
# Desktop, app permissions of the portals and other apps' windows (ADR 0031).
Recommends:     vilna-mcp-desktop
Recommends:     vilna-mcp-apps
# Mitos snapshots of people's homes and the system's saved states (ADR 0026).
Recommends:     snapper
Recommends:     transactional-update
# vilna-netguard: the VPN kill switch (nft) and the servers of WireGuard tunnels (wg), ADR 0027.
Requires:       nftables
Requires:       wireguard-tools
# During a captive-portal window it opens the DNS of the network links (ip,
# resolvectl) and asks NetworkManager to check again (nmcli).
Requires:       iproute2
Requires:       systemd-resolved
Requires:       NetworkManager
%{?systemd_ordering}

%description
Sandro is the permission gate of Vilna OS: every action of the Gloxi
assistant goes through it. It decides by risk level, asks the person when
needed, keeps a tamper-evident journal (Mitos) and checks what Gloxi reads
for prompt injection (Keros).

This package is the system service herkosd: one for the whole computer,
as the system user herkos, with separate permissions and journals for
each person.

%package agent
Summary:        Confirmation windows of the Sandro permission gate
License:        GPL-3.0-or-later
Requires:       python3-gobject
# gdbus: the agent asks GNOME whether the screen is locked while a question
# waits (herkos.agent.away).
Requires:       glib2-tools
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
# /usr/share/icons/hicolor/{scalable,symbolic}/apps for the Permissions icons.
Requires:       hicolor-icon-theme
BuildArch:      noarch

%description agent
The session agent of Sandro: shows the questions of the system herkosd on
the person's screen (herkos-agent, a user service) in Sandro's own
window. The "Permissions" window (herkos-permissions) shows what Gloxi
did, undoes a change, and takes back a permission. It also contains Sandro-lite, the preview gate that runs in the
person's session.

%package selinux
Summary:        SELinux module for the Sandro permission gate
License:        GPL-3.0-or-later
Requires:       %{name} = %{version}-%{release}
Requires:       selinux-policy-targeted
Requires(post): policycoreutils
Requires(postun): policycoreutils
BuildArch:      noarch

%description selinux
Lets systemd connect the tools herkosd starts for a person
(vilna-mcp-*@<uid>.service) to herkosd's own socket. Without it SELinux
refuses that connection and Gloxi has no tools.

%package -n herkos-manifests
Summary:        Sandro manifests for programs Gloxi may use
License:        GPL-3.0-or-later
Requires:       %{name} = %{version}-%{release}
Requires:       flatpak
BuildArch:      noarch

%description -n herkos-manifests
The catalogue of programs from Flatpak that the Gloxi assistant may use
through Sandro (ADR 0017): for each one, how herkosd starts it in its own
sandbox and the risk level of each of its actions. First the five Tinta
Office programs. Each program stays off until the person turns it on in
Gloxi's settings.

%prep
%autosetup -p1 -a1
# Cargo looks for its config from the working directory up, not next to
# --manifest-path, so the config goes here, at the top of the sources.
mkdir -p .cargo
cat > .cargo/config.toml <<'CARGO'
[source.crates-io]
replace-with = "vendored-sources"

[source.vendored-sources]
directory = "vendor"
CARGO

%build
cargo build --manifest-path rs/Cargo.toml --release --offline --locked -p herkosd -p vilna-netguard
%pyproject_wheel
%sysusers_generate_pre systemd/herkos.sysusers herkos herkos.conf

%install
install -Dm0755 rs/target/release/herkosd %{buildroot}%{_libexecdir}/herkos/herkosd
install -Dm0644 systemd/herkosd.socket %{buildroot}%{_unitdir}/herkosd.socket
install -Dm0644 systemd/herkosd.service %{buildroot}%{_unitdir}/herkosd.service
install -Dm0644 systemd/vilna-mcp-files@.service %{buildroot}%{_unitdir}/vilna-mcp-files@.service
install -Dm0644 systemd/vilna-mcp-backup@.service %{buildroot}%{_unitdir}/vilna-mcp-backup@.service
install -Dm0644 systemd/vilna-mcp-cloudfolders@.service %{buildroot}%{_unitdir}/vilna-mcp-cloudfolders@.service
install -Dm0644 systemd/vilna-mcp-settings@.service %{buildroot}%{_unitdir}/vilna-mcp-settings@.service
install -Dm0644 systemd/vilna-mcp-calendar@.service %{buildroot}%{_unitdir}/vilna-mcp-calendar@.service
install -Dm0644 systemd/vilna-mcp-mail@.service %{buildroot}%{_unitdir}/vilna-mcp-mail@.service
# Tools behind a D-Bus filter (ADR 0031): each with its vilna-dbus-proxy-<name>@.
for t in desktop portals atspi; do
  install -Dm0644 systemd/vilna-mcp-$t@.service %{buildroot}%{_unitdir}/vilna-mcp-$t@.service
  install -Dm0644 systemd/vilna-dbus-proxy-$t@.service %{buildroot}%{_unitdir}/vilna-dbus-proxy-$t@.service
done
install -Dm0644 systemd/vilna-mcp-system@.service %{buildroot}%{_unitdir}/vilna-mcp-system@.service
# Programs through Gloxi (ADR 0012): as vilna-apps, and the launcher as the person.
install -Dm0644 systemd/vilna-mcp-apps@.service %{buildroot}%{_unitdir}/vilna-mcp-apps@.service
install -Dm0644 systemd/vilna-mcp-launcher@.service %{buildroot}%{_unitdir}/vilna-mcp-launcher@.service
# The VPN kill switch and encrypted DNS (ADR 0027).
install -Dm0644 systemd/vilna-mcp-vpn@.service %{buildroot}%{_unitdir}/vilna-mcp-vpn@.service
install -Dm0755 rs/target/release/vilna-netguard %{buildroot}%{_bindir}/vilna-netguard
install -Dm0644 systemd/vilna-netguard.service %{buildroot}%{_unitdir}/vilna-netguard.service
# New homes useradd could not finish under SELinux (ADR 0026).
install -Dm0755 systemd/vilna-home-setup %{buildroot}%{_libexecdir}/herkos/vilna-home-setup
install -Dm0644 systemd/vilna-home-setup.service %{buildroot}%{_unitdir}/vilna-home-setup.service
install -Dm0644 systemd/vilna-home-setup.path %{buildroot}%{_unitdir}/vilna-home-setup.path
install -Dm0644 systemd/50-herkos.rules %{buildroot}%{_datadir}/polkit-1/rules.d/50-herkos.rules
# Sandro's own polkit actions for what changes the whole computer, who may
# carry them out, and nothing from polkit for Gloxi (permissions.md 9.2).
install -Dm0644 systemd/org.vilna.herkos.policy %{buildroot}%{_datadir}/polkit-1/actions/org.vilna.herkos.policy
install -Dm0644 systemd/50-herkos-actions.rules %{buildroot}%{_datadir}/polkit-1/rules.d/50-herkos-actions.rules
install -Dm0644 systemd/40-herkos-gloxi.rules %{buildroot}%{_datadir}/polkit-1/rules.d/40-herkos-gloxi.rules
install -Dm0644 systemd/herkos.sysusers %{buildroot}%{_sysusersdir}/herkos.conf
install -Dm0644 selinux/herkos.cil %{buildroot}%{_datadir}/selinux/packages/herkos/herkos.cil
install -Dm0644 systemd/system.toml %{buildroot}%{_sysconfdir}/herkos/system.toml
install -Dm0644 systemd/herkos-agent.service %{buildroot}%{_userunitdir}/herkos-agent.service
# The «Дозволи» window (herkos-permissions) in the app grid.
install -Dm0644 data/io.github.stdenis1980.VilnaPermissions.desktop %{buildroot}%{_datadir}/applications/io.github.stdenis1980.VilnaPermissions.desktop
install -Dm0644 data/vilna-permissions.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/vilna-permissions.svg
install -Dm0644 data/vilna-permissions-symbolic.svg %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps/vilna-permissions-symbolic.svg
# The catalogue (herkos/catalogue) and, for each program in it, the unit
# that runs it for a person, made from its manifest.
install -d %{buildroot}%{_datadir}/herkos/manifests
for manifest in catalogue/*.toml; do
  install -m0644 "$manifest" %{buildroot}%{_datadir}/herkos/manifests/
  program=$(sed -n 's/^program = "\(vilna-mcp-ext-[a-z0-9-]*\)"$/\1/p' "$manifest")
  rs/target/release/herkosd ext-unit "$manifest" > %{buildroot}%{_unitdir}/"$program"@.service
done
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}

%check
cargo test --manifest-path rs/Cargo.toml --release --offline --locked
%{buildroot}%{_libexecdir}/herkos/herkosd --version

%pre -f herkos.pre
%service_add_pre herkosd.socket herkosd.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%post
%service_add_post herkosd.socket herkosd.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%preun
%service_del_preun herkosd.socket herkosd.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%postun
%service_del_postun herkosd.socket herkosd.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%post selinux
# Also inside an image build (chroot): semodule works on the policy store.
# A policy store semodule cannot load into must not fail the installation
# (OBS herkos build 66.1); `semodule -l | grep herkos` shows whether it loaded.
%{_sbindir}/semodule -X 200 -i %{_datadir}/selinux/packages/herkos/herkos.cil || \
  echo "herkos-selinux: semodule could not load the module herkos" >&2

%postun selinux
if [ $1 -eq 0 ]; then
  %{_sbindir}/semodule -X 200 -r herkos || :
fi

%post agent
%systemd_user_post herkos-agent.service

%preun agent
%systemd_user_preun herkos-agent.service

%files
%license LICENSE
%doc README.md
%dir %{_libexecdir}/herkos
%{_libexecdir}/herkos/herkosd
%{_libexecdir}/herkos/vilna-home-setup
%{_unitdir}/vilna-home-setup.service
%{_unitdir}/vilna-home-setup.path
%{_unitdir}/herkosd.socket
%{_unitdir}/herkosd.service
%{_unitdir}/vilna-mcp-files@.service
%{_unitdir}/vilna-mcp-backup@.service
%{_unitdir}/vilna-mcp-cloudfolders@.service
%{_unitdir}/vilna-mcp-settings@.service
%{_unitdir}/vilna-mcp-calendar@.service
%{_unitdir}/vilna-mcp-mail@.service
%{_unitdir}/vilna-mcp-desktop@.service
%{_unitdir}/vilna-dbus-proxy-desktop@.service
%{_unitdir}/vilna-mcp-portals@.service
%{_unitdir}/vilna-dbus-proxy-portals@.service
%{_unitdir}/vilna-mcp-atspi@.service
%{_unitdir}/vilna-dbus-proxy-atspi@.service
%{_unitdir}/vilna-mcp-system@.service
%{_unitdir}/vilna-mcp-apps@.service
%{_unitdir}/vilna-mcp-launcher@.service
%{_unitdir}/vilna-mcp-vpn@.service
%{_bindir}/vilna-netguard
%{_unitdir}/vilna-netguard.service
%{_datadir}/polkit-1/rules.d/50-herkos.rules
%{_datadir}/polkit-1/rules.d/50-herkos-actions.rules
%{_datadir}/polkit-1/rules.d/40-herkos-gloxi.rules
%{_datadir}/polkit-1/actions/org.vilna.herkos.policy
%{_sysusersdir}/herkos.conf
%dir %{_sysconfdir}/herkos
%config(noreplace) %{_sysconfdir}/herkos/system.toml

%files selinux
%license LICENSE
%dir %{_datadir}/selinux
%dir %{_datadir}/selinux/packages
%dir %{_datadir}/selinux/packages/herkos
%{_datadir}/selinux/packages/herkos/herkos.cil

%files -n herkos-manifests
%license LICENSE
%dir %{_datadir}/herkos
%{_datadir}/herkos/manifests
%{_unitdir}/vilna-mcp-ext-*@.service

%files agent
%license LICENSE
%{_bindir}/herkos
%{_bindir}/herkos-agent
%{_bindir}/herkos-dialog
%{_bindir}/herkos-permissions
%{_userunitdir}/herkos-agent.service
%{_datadir}/applications/io.github.stdenis1980.VilnaPermissions.desktop
%{_datadir}/icons/hicolor/scalable/apps/vilna-permissions.svg
%{_datadir}/icons/hicolor/symbolic/apps/vilna-permissions-symbolic.svg
%{python_sitelib}/herkos
%{python_sitelib}/herkos-*.dist-info

%changelog
