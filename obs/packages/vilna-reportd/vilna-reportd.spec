#
# spec file for package vilna-reportd
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# Version comes from reports/Cargo.toml (workspace); obs/tools/obs_sync.py fills it in.
Name:           vilna-reportd
Version:        0.1.0
Release:        0
Summary:        Crash report collector of Vilna
# The crates of reports/Cargo.lock (vendor.tar.xz) are MIT, Apache-2.0, Unicode-3.0, Unlicense or Zlib.
License:        GPL-3.0-or-later AND (Apache-2.0 OR MIT) AND Unicode-3.0
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
# The Rust crates of reports/Cargo.lock: OBS builds without network.
Source1:        vendor.tar.xz
BuildRequires:  cargo >= 1.85
BuildRequires:  sysuser-tools
BuildRequires:  systemd-rpm-macros
%sysusers_requires
# Crash entries come from systemd-coredump through the journal (ADR 0018).
Requires:       systemd-coredump
%{?systemd_ordering}

%description
vilna-reportd reads the crash entries of systemd-coredump from the journal
and keeps a small report of each on the device: the program, its version,
the signal and the first thread's stack, never the memory dump, the command
line or anything about the person. It sends a report only as the person
answered in the installer (automatically, ask every time, or never). With no
answer, nothing leaves the computer. See ADR 0018.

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
# The build directory must not end up in the program (reproducible builds).
export RUSTFLAGS="--remap-path-prefix=%{_builddir}=."
cargo build --release --offline --locked -p vilna-reportd
%sysusers_generate_pre client/data/vilna-reportd.sysusers vilna-reportd vilna-reportd.conf

%install
install -Dm0755 target/release/vilna-reportd %{buildroot}%{_bindir}/vilna-reportd
install -Dm0644 client/data/vilna-reportd.service %{buildroot}%{_unitdir}/vilna-reportd.service
install -Dm0644 client/data/vilna-reportd-pstore.service %{buildroot}%{_unitdir}/vilna-reportd-pstore.service
install -Dm0644 client/data/vilna-reportd.sysusers %{buildroot}%{_sysusersdir}/vilna-reportd.conf

%check
cargo test --release --offline --locked -p vilna-reportd -p vilna-reports-protocol
%{buildroot}%{_bindir}/vilna-reportd --help >/dev/null 2>&1 || :

%pre -f vilna-reportd.pre
%service_add_pre vilna-reportd.service vilna-reportd-pstore.service

%post
%service_add_post vilna-reportd.service vilna-reportd-pstore.service

%preun
%service_del_preun vilna-reportd.service vilna-reportd-pstore.service

%postun
%service_del_postun vilna-reportd.service vilna-reportd-pstore.service

%files
%license LICENSE
%doc client/README.md
%{_bindir}/vilna-reportd
%{_unitdir}/vilna-reportd.service
%{_unitdir}/vilna-reportd-pstore.service
%{_sysusersdir}/vilna-reportd.conf

%changelog
