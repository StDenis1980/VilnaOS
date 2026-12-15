#
# spec file for package vilna-agent-bridge
#
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Vilna contributors
#

# Version comes from mcp/agent-bridge/Cargo.toml; obs/tools/obs_sync.py fills it in.
Name:           vilna-agent-bridge
Version:        0.1.0
Release:        0
Summary:        MCP server that lets an outside AI agent reach Vilna through Sandro
# The crates of mcp/agent-bridge/Cargo.lock (vendor.tar.xz) are MIT, Apache-2.0, Unicode-3.0 or Zlib.
License:        Apache-2.0 AND (Apache-2.0 OR MIT)
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
# The Rust crates of mcp/agent-bridge/Cargo.lock: OBS builds without network.
Source1:        vendor.tar.xz
BuildRequires:  cargo >= 1.85
# The bridge talks to the system service; without it there is nothing to reach.
Requires:       sandro

%description
An AI agent that is not Gloxi (Claude Desktop, Cursor, Goose and others)
starts vilna-agent-bridge as an MCP server over stdio. The bridge hands the
agent's requests to the system Sandro through /run/sandro-agents/agents.sock
and nothing else: Sandro decides, asks the person and keeps the journal. It
reads no files and runs no programs itself. Sandro lets agents in only after
the person turns "Vilna for agents" on (ADR 0038); until then every call
fails with a plain message.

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
cargo build --release --offline --locked

%install
install -Dm0755 target/release/vilna-agent-bridge %{buildroot}%{_bindir}/vilna-agent-bridge

%check
cargo test --release --offline --locked

%files
%license LICENSE
%{_bindir}/vilna-agent-bridge

%changelog
