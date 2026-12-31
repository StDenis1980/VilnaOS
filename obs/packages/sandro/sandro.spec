#
# spec file for package sandro
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# The Python part (sandro-agent) is an application: primary Python only.
%define pythons python3
# Version comes from sandro/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           sandro
Version:        0.1.0~dev0
Release:        0
Summary:        Permission gate of Vilna OS
# sandrod links crates under MIT, Apache-2.0, Unicode-3.0, Unlicense, Zlib (vendor.tar.xz).
License:        GPL-3.0-or-later AND (Apache-2.0 OR MIT) AND Unicode-3.0
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
# The Rust crates of sandro/rs/Cargo.lock: OBS builds without network.
Source1:        vendor.tar.xz
BuildRequires:  cargo >= 1.85
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
# Owns the icon directories of sandro-agent (OBS filelist check).
BuildRequires:  hicolor-icon-theme
BuildRequires:  python-rpm-macros
BuildRequires:  sysuser-tools
BuildRequires:  systemd-rpm-macros
%sysusers_requires
# 50-sandro.rules: sandrod may start only its tool units. sandrod asks
# polkit (pkcheck) about Sandro's own actions, org.vilna.sandro.policy.
Requires:       polkit
# vilna-home-setup: restorecon, pgrep.
Requires:       policycoreutils
Requires:       procps
# vilna-userdel-home: btrfs subvolume delete.
Requires:       btrfsprogs
# With SELinux, systemd may connect a tool unit to sandrod only with this module.
Requires:       (sandro-selinux if selinux-policy-targeted)
# Sandro was called Herkos until December 2026: the new package replaces
# the old one on update (sandro-migrate moves its state).
Provides:       herkos = %{version}-%{release}
# sandrod takes "ask": false in a request (gloxi requires it).
Provides:       sandro(ask)
Obsoletes:      herkos < 0.2
# The tools run as the person (vilna-mcp-*@.service); packaged separately.
Recommends:     vilna-mcp-files
Recommends:     vilna-mcp-backup
Recommends:     vilna-mcp-cloudfolders
Recommends:     vilna-mcp-settings
Recommends:     vilna-mcp-hardware
Recommends:     vilna-mcp-speedtest
Recommends:     vilna-mcp-reminders
Recommends:     vilna-mcp-reference
Recommends:     vilna-mcp-news
Recommends:     vilna-mcp-rates
Recommends:     vilna-mcp-weather
Recommends:     vilna-mcp-websearch
Recommends:     vilna-mcp-calendar
Recommends:     vilna-mcp-mail
# Desktop, app permissions of the portals and other apps' windows (ADR 0031).
Recommends:     vilna-mcp-desktop
Recommends:     vilna-mcp-apps
# The door for outside AI agents (ADR 0038); off until the person turns it on.
Recommends:     vilna-agent-bridge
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

This package is the system service sandrod: one for the whole computer,
as the system user sandro, with separate permissions and journals for
each person.

%package agent
Summary:        Confirmation windows of the Sandro permission gate
License:        GPL-3.0-or-later
Requires:       python3-gobject
# gdbus: the agent asks GNOME whether the screen is locked while a question
# waits (sandro.agent.away).
Requires:       glib2-tools
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
# /usr/share/icons/hicolor/{scalable,symbolic}/apps for the Permissions icons.
Requires:       hicolor-icon-theme
Provides:       herkos-agent = %{version}-%{release}
# The client library takes ask= (gloxi requires it).
Provides:       sandro-agent(ask)
Obsoletes:      herkos-agent < 0.2
BuildArch:      noarch

%description agent
The session agent of Sandro: shows the questions of the system sandrod on
the person's screen (sandro-agent, a user service) in Sandro's own
window. The "Permissions" window (sandro-permissions) shows what Gloxi
did, undoes a change, and takes back a permission. It also contains Sandro-lite, the preview gate that runs in the
person's session.

%package selinux
Summary:        SELinux module for the Sandro permission gate
License:        GPL-3.0-or-later
Requires:       %{name} = %{version}-%{release}
Requires:       selinux-policy-targeted
Requires(post): policycoreutils
Requires(postun): policycoreutils
Provides:       herkos-selinux = %{version}-%{release}
Obsoletes:      herkos-selinux < 0.2
BuildArch:      noarch

%description selinux
Lets systemd connect the tools sandrod starts for a person
(vilna-mcp-*@<uid>.service) to sandrod's own socket. Without it SELinux
refuses that connection and Gloxi has no tools.

%package -n sandro-manifests
Summary:        Sandro manifests for programs Gloxi may use
License:        GPL-3.0-or-later
Requires:       %{name} = %{version}-%{release}
Requires:       flatpak
Provides:       herkos-manifests = %{version}-%{release}
Obsoletes:      herkos-manifests < 0.2
BuildArch:      noarch

%description -n sandro-manifests
The catalogue of programs from Flatpak that the Gloxi assistant may use
through Sandro (ADR 0017): for each one, how sandrod starts it in its own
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
cargo build --manifest-path rs/Cargo.toml --release --offline --locked -p sandrod -p vilna-netguard
%pyproject_wheel
%sysusers_generate_pre systemd/sandro.sysusers sandro sandro.conf

%install
install -Dm0755 rs/target/release/sandrod %{buildroot}%{_libexecdir}/sandro/sandrod
install -Dm0644 systemd/sandrod.socket %{buildroot}%{_unitdir}/sandrod.socket
install -Dm0644 systemd/sandrod.service %{buildroot}%{_unitdir}/sandrod.service
# Once after the rename from Herkos (sandro-migrate).
install -Dm0755 systemd/sandro-migrate %{buildroot}%{_libexecdir}/sandro/sandro-migrate
install -Dm0644 systemd/sandro-migrate.service %{buildroot}%{_unitdir}/sandro-migrate.service
install -Dm0644 systemd/vilna-mcp-files@.service %{buildroot}%{_unitdir}/vilna-mcp-files@.service
install -Dm0644 systemd/vilna-mcp-backup@.service %{buildroot}%{_unitdir}/vilna-mcp-backup@.service
install -Dm0644 systemd/vilna-mcp-cloudfolders@.service %{buildroot}%{_unitdir}/vilna-mcp-cloudfolders@.service
install -Dm0644 systemd/vilna-mcp-settings@.service %{buildroot}%{_unitdir}/vilna-mcp-settings@.service
install -Dm0644 systemd/vilna-mcp-hardware@.service %{buildroot}%{_unitdir}/vilna-mcp-hardware@.service
install -Dm0644 systemd/vilna-mcp-speedtest@.service %{buildroot}%{_unitdir}/vilna-mcp-speedtest@.service
install -Dm0644 systemd/vilna-mcp-reminders@.service %{buildroot}%{_unitdir}/vilna-mcp-reminders@.service
install -Dm0644 systemd/vilna-mcp-reference@.service %{buildroot}%{_unitdir}/vilna-mcp-reference@.service
install -Dm0644 systemd/vilna-mcp-news@.service %{buildroot}%{_unitdir}/vilna-mcp-news@.service
install -Dm0644 systemd/vilna-mcp-rates@.service %{buildroot}%{_unitdir}/vilna-mcp-rates@.service
install -Dm0644 systemd/vilna-mcp-weather@.service %{buildroot}%{_unitdir}/vilna-mcp-weather@.service
install -Dm0644 systemd/vilna-mcp-websearch@.service %{buildroot}%{_unitdir}/vilna-mcp-websearch@.service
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
install -Dm0644 systemd/vilna-mcp-apps-mine@.service %{buildroot}%{_unitdir}/vilna-mcp-apps-mine@.service
install -Dm0644 systemd/vilna-mcp-apps-mine@.socket %{buildroot}%{_unitdir}/vilna-mcp-apps-mine@.socket
install -Dm0644 systemd/vilna-mcp-launcher@.service %{buildroot}%{_unitdir}/vilna-mcp-launcher@.service
# The VPN kill switch and encrypted DNS (ADR 0027).
install -Dm0644 systemd/vilna-mcp-vpn@.service %{buildroot}%{_unitdir}/vilna-mcp-vpn@.service
install -Dm0755 rs/target/release/vilna-netguard %{buildroot}%{_bindir}/vilna-netguard
install -Dm0644 systemd/vilna-netguard.service %{buildroot}%{_unitdir}/vilna-netguard.service
# New homes useradd could not finish under SELinux (ADR 0026).
install -Dm0755 systemd/vilna-home-setup %{buildroot}%{_libexecdir}/sandro/vilna-home-setup
install -Dm0644 systemd/vilna-home-setup.service %{buildroot}%{_unitdir}/vilna-home-setup.service
install -Dm0644 systemd/vilna-home-setup.path %{buildroot}%{_unitdir}/vilna-home-setup.path
# A removed person's files go too (userdel hook, run by shadow).
install -Dm0755 systemd/vilna-userdel-home %{buildroot}%{_libexecdir}/sandro/vilna-userdel-home
install -d %{buildroot}%{_sysconfdir}/shadow-maint/userdel-pre.d
ln -s %{_libexecdir}/sandro/vilna-userdel-home %{buildroot}%{_sysconfdir}/shadow-maint/userdel-pre.d/50-vilna-userdel-home
# Settings remove a person inside accounts-daemon, where /var is read-only.
install -Dm0644 systemd/accounts-daemon.service.d/50-vilna-userdel.conf \
  %{buildroot}%{_unitdir}/accounts-daemon.service.d/50-vilna-userdel.conf
install -Dm0644 systemd/vilna-userdel.tmpfiles %{buildroot}%{_tmpfilesdir}/vilna-userdel.conf
install -Dm0644 systemd/50-sandro.rules %{buildroot}%{_datadir}/polkit-1/rules.d/50-sandro.rules
# Sandro's own polkit actions for what changes the whole computer, who may
# carry them out, and nothing from polkit for Gloxi (permissions.md 9.2).
install -Dm0644 systemd/org.vilna.sandro.policy %{buildroot}%{_datadir}/polkit-1/actions/org.vilna.sandro.policy
install -Dm0644 systemd/50-sandro-actions.rules %{buildroot}%{_datadir}/polkit-1/rules.d/50-sandro-actions.rules
install -Dm0644 systemd/40-sandro-gloxi.rules %{buildroot}%{_datadir}/polkit-1/rules.d/40-sandro-gloxi.rules
install -Dm0644 systemd/sandro.sysusers %{buildroot}%{_sysusersdir}/sandro.conf
install -Dm0644 selinux/sandro.cil %{buildroot}%{_datadir}/selinux/packages/sandro/sandro.cil
install -Dm0644 systemd/system.toml %{buildroot}%{_sysconfdir}/sandro/system.toml
install -Dm0644 systemd/sandro-agent.service %{buildroot}%{_userunitdir}/sandro-agent.service
# On in every graphical session, whatever the order in which packages and presets
# were installed (a unit that was "disabled; preset: enabled" gave no windows).
mkdir -p %{buildroot}%{_userunitdir}/graphical-session.target.wants
ln -s ../sandro-agent.service %{buildroot}%{_userunitdir}/graphical-session.target.wants/sandro-agent.service
# The «Дозволи» window (sandro-permissions) in the app grid.
install -Dm0644 data/io.github.stdenis1980.VilnaPermissions.desktop %{buildroot}%{_datadir}/applications/io.github.stdenis1980.VilnaPermissions.desktop
install -Dm0644 data/vilna-permissions.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/vilna-permissions.svg
install -Dm0644 data/vilna-permissions-symbolic.svg %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps/vilna-permissions-symbolic.svg
# The catalogue (sandro/catalogue) and, for each program in it, the unit
# that runs it for a person, made from its manifest.
install -d %{buildroot}%{_datadir}/sandro/manifests
for manifest in catalogue/*.toml; do
  install -m0644 "$manifest" %{buildroot}%{_datadir}/sandro/manifests/
  program=$(sed -n 's/^program = "\(vilna-mcp-ext-[a-z0-9-]*\)"$/\1/p' "$manifest")
  rs/target/release/sandrod ext-unit "$manifest" > %{buildroot}%{_unitdir}/"$program"@.service
done
%pyproject_install
# The session agent runs isolated: python -I ignores PYTHON* and the user site (sandrod refuses
# a command line without -I, system.rs cmdline_is_agent). The shebang, not the
# unit, so the file itself is the entry point of Sandro's SELinux domain.
sed -i '1s|^#!.*|#!%{_bindir}/python3 -I|' %{buildroot}%{_bindir}/sandro-agent
# The build fails, not the person's session, if the line did not take.
head -n 1 %{buildroot}%{_bindir}/sandro-agent | grep -qx '#!%{_bindir}/python3 -I'
%python_expand %fdupes %{buildroot}%{$python_sitelib}

%check
cargo test --manifest-path rs/Cargo.toml --release --offline --locked
%{buildroot}%{_libexecdir}/sandro/sandrod --version

%pre -f sandro.pre
%service_add_pre sandrod.socket sandrod.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%post
%service_add_post sandrod.socket sandrod.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%preun
%service_del_preun sandrod.socket sandrod.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%postun
%service_del_postun sandrod.socket sandrod.service vilna-home-setup.service vilna-home-setup.path vilna-netguard.service

%post selinux
# Also inside an image build (chroot): semodule works on the policy store.
# A policy store semodule cannot load into must not fail the installation
# (OBS sandro build 66.1); `semodule -l | grep sandro` shows whether it loaded.
%{_sbindir}/semodule -X 200 -i %{_datadir}/selinux/packages/sandro/sandro.cil || \
  echo "sandro-selinux: semodule could not load the module sandro" >&2

%posttrans selinux
# An earlier module labelled /usr/bin/sandro-agent sandro_agent_exec_t, the way
# into a domain that could not run python3 (VilnaOS #818). Give the file its
# normal label back. After the whole transaction, so the file is there whatever
# the order of sandro-agent and this package. In a transactional-update
# snapshot SELinux is not active and restorecon does nothing (KLX 21.12.2026),
# so the old label is also replaced on the file directly. Not fatal.
if [ -x %{_sbindir}/restorecon ]; then
  %{_sbindir}/restorecon -F %{_bindir}/sandro-agent 2>/dev/null || :
fi
# The userdel hook needs its own label to leave useradd_t; same way.
if [ -x %{_sbindir}/restorecon ]; then
  %{_sbindir}/restorecon -F %{_libexecdir}/sandro/vilna-userdel-home 2>/dev/null || :
fi
python3 - <<'PY' || :
import os
try:
    os.setxattr("/usr/libexec/sandro/vilna-userdel-home", "security.selinux",
                b"system_u:object_r:vilna_userdel_exec_t:s0\0")
except OSError:
    pass
PY
python3 - <<'PY' || :
import os
path = "/usr/bin/sandro-agent"
try:
    old = b":sandro_agent_exec_t:" in os.getxattr(path, "security.selinux")
    old and os.setxattr(path, "security.selinux", b"system_u:object_r:bin_t:s0\0")
except OSError:
    pass
PY

%postun selinux
if [ $1 -eq 0 ]; then
  %{_sbindir}/semodule -X 200 -r sandro || :
fi

%post agent
%systemd_user_post sandro-agent.service

%preun agent
%systemd_user_preun sandro-agent.service

%files
%license LICENSE
%doc README.md
%dir %{_libexecdir}/sandro
%{_libexecdir}/sandro/sandrod
%{_libexecdir}/sandro/vilna-home-setup
%{_libexecdir}/sandro/sandro-migrate
%{_libexecdir}/sandro/vilna-userdel-home
%dir %{_sysconfdir}/shadow-maint
%dir %{_sysconfdir}/shadow-maint/userdel-pre.d
%{_sysconfdir}/shadow-maint/userdel-pre.d/50-vilna-userdel-home
%dir %{_unitdir}/accounts-daemon.service.d
%{_unitdir}/accounts-daemon.service.d/50-vilna-userdel.conf
%{_tmpfilesdir}/vilna-userdel.conf
%{_unitdir}/sandro-migrate.service
%{_unitdir}/vilna-home-setup.service
%{_unitdir}/vilna-home-setup.path
%{_unitdir}/sandrod.socket
%{_unitdir}/sandrod.service
%{_unitdir}/vilna-mcp-files@.service
%{_unitdir}/vilna-mcp-backup@.service
%{_unitdir}/vilna-mcp-cloudfolders@.service
%{_unitdir}/vilna-mcp-settings@.service
%{_unitdir}/vilna-mcp-hardware@.service
%{_unitdir}/vilna-mcp-speedtest@.service
%{_unitdir}/vilna-mcp-reminders@.service
%{_unitdir}/vilna-mcp-reference@.service
%{_unitdir}/vilna-mcp-news@.service
%{_unitdir}/vilna-mcp-rates@.service
%{_unitdir}/vilna-mcp-weather@.service
%{_unitdir}/vilna-mcp-websearch@.service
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
%{_unitdir}/vilna-mcp-apps-mine@.service
%{_unitdir}/vilna-mcp-apps-mine@.socket
%{_unitdir}/vilna-mcp-launcher@.service
%{_unitdir}/vilna-mcp-vpn@.service
%{_bindir}/vilna-netguard
%{_unitdir}/vilna-netguard.service
%{_datadir}/polkit-1/rules.d/50-sandro.rules
%{_datadir}/polkit-1/rules.d/50-sandro-actions.rules
%{_datadir}/polkit-1/rules.d/40-sandro-gloxi.rules
%{_datadir}/polkit-1/actions/org.vilna.sandro.policy
%{_sysusersdir}/sandro.conf
%dir %{_sysconfdir}/sandro
%config(noreplace) %{_sysconfdir}/sandro/system.toml

%files selinux
%license LICENSE
%dir %{_datadir}/selinux
%dir %{_datadir}/selinux/packages
%dir %{_datadir}/selinux/packages/sandro
%{_datadir}/selinux/packages/sandro/sandro.cil

%files -n sandro-manifests
%license LICENSE
%dir %{_datadir}/sandro
%{_datadir}/sandro/manifests
%{_unitdir}/vilna-mcp-ext-*@.service

%files agent
%license LICENSE
%{_bindir}/sandro
%{_bindir}/sandro-agent
%{_bindir}/sandro-dialog
%{_bindir}/sandro-permissions
%{_userunitdir}/sandro-agent.service
%dir %{_userunitdir}/graphical-session.target.wants
%{_userunitdir}/graphical-session.target.wants/sandro-agent.service
%{_datadir}/applications/io.github.stdenis1980.VilnaPermissions.desktop
%{_datadir}/icons/hicolor/scalable/apps/vilna-permissions.svg
%{_datadir}/icons/hicolor/symbolic/apps/vilna-permissions-symbolic.svg
%{python_sitelib}/sandro
%{python_sitelib}/sandro-*.dist-info

%changelog
