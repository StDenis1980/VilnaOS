#
# spec file for package gloxi
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# Gloxi is an application, not a library: build for the primary Python only.
%define pythons python3
# Version comes from gloxi/pyproject.toml; obs/tools/obs_sync.py fills it in.
Name:           gloxi
Version:        0.2.0
Release:        0
Summary:        AI assistant of Vilna OS
License:        GPL-3.0-or-later
URL:            https://github.com/StDenis1980/VilnaOS
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  %{python_module base >= 3.11}
BuildRequires:  %{python_module cryptography >= 42}
BuildRequires:  %{python_module hatchling >= 1.26}
BuildRequires:  %{python_module httpx >= 0.27}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module pytest >= 8}
BuildRequires:  %{python_module vilna-privacy-gateway}
BuildRequires:  %{python_module wheel}
BuildRequires:  fdupes
BuildRequires:  hicolor-icon-theme
BuildRequires:  python-rpm-macros
BuildRequires:  sysuser-tools
BuildRequires:  systemd-rpm-macros
%sysusers_requires
Requires:       python3-httpx >= 0.27
# Seals what the person asked Gloxi to remember (ADR 0040), on by default: without
# them nothing can be saved. secret-tool keeps the key in GNOME Keyring.
Requires:       python3-cryptography >= 42
Requires:       secret-tool
# Masks personal data before it goes to the cloud (on by default).
Requires:       python3-vilna-privacy-gateway
# Everything Gloxi does goes through the system Sandro (sandrod); the
# client library is in sandro-agent.
Requires:       sandro
Requires:       sandro-agent
# A schedule tells Sandro not to open a window: an older Sandro refuses the
# whole request. The package versions do not move, so ask by capability.
Requires:       sandro(ask)
Requires:       sandro-agent(ask)
# useradd/userdel for vilna-people-sync.
Requires:       shadow
# The shared local model (vilna-llm.service).
Requires:       llamacpp
# It reads the prompt on the graphics chip (Vulkan), 3x faster than on the
# processor; without a Vulkan device it stays on the processor.
Requires:       libggml-vulkan
# taskset: vilna-llm-start keeps the model on the P-cores of hybrid Intel
# processors.
Requires:       util-linux
# vilna-llm.service starts only when the weights are there.
Recommends:     vilna-model-default
# The optional translation model for text.translate ("[translate] engine =
# madlad"): the weights and the two libraries it needs. Suggested, so that
# neither the image nor an update pulls in about 3 GB or the C++ libraries
# for somebody who did not ask (gloxi translate-model fetches the weights too).
Suggests:       vilna-model-translate
Suggests:       python3-ctranslate2
Suggests:       python3-sentencepiece
%{?systemd_ordering}
BuildArch:      noarch

%description
Gloxi is the AI assistant of Vilna OS. It answers simple and private
requests with a small local model and does everything on the system only
through the Sandro permission gateway.

This package is the Gloxi service (ADR 0025): each person's Gloxi runs
as its own system user (gloxi@<uid>.service) and talks to the system
Sandro; one local model (vilna-llm.service) serves everybody, and
vilna-people-sync gives every person on the computer their Gloxi.

%package session
Summary:        Gloxi window in the person's session
License:        GPL-3.0-or-later
Requires:       %{name} = %{version}-%{release}
# The chat window (gloxi-gtk): PyGObject with GTK 4 and libadwaita.
Requires:       python3-gobject
Requires:       typelib(Adw) = 1
Requires:       typelib(Gtk) = 4.0
# Voice and dictation (ADR 0015): the speech engine, the microphone and the
# speakers through GStreamer, eSpeak NG for the languages without a model.
# The models are downloaded only after the person agrees.
Requires:       python3-vilna-sherpa-onnx
Requires:       python3-numpy
Requires:       espeak-ng
Requires:       typelib(Gst) = 1.0
Requires:       gstreamer-plugins-base
Requires:       gstreamer-plugins-good
# Ukrainian word stress when reading aloud; without it Gloxi reads unstressed.
Recommends:     python3-marisa-trie
# /usr/share/icons/hicolor/{scalable,symbolic}/apps for the Gloxi owl.
Requires:       hicolor-icon-theme
BuildArch:      noarch

%description session
The Gloxi window (gloxi-gtk): the side panel, the hotkey and the
conversation. It only shows the person's Gloxi service and passes on
what the person types.

%prep
%autosetup -p1

%build
%pyproject_wheel

%sysusers_generate_pre systemd/gloxi.sysusers gloxi gloxi.conf

%install
%pyproject_install
%python_expand %fdupes %{buildroot}%{$python_sitelib}
install -Dm0644 data/io.github.stdenis1980.Gloxi.desktop \
  %{buildroot}%{_datadir}/applications/io.github.stdenis1980.Gloxi.desktop
install -Dm0644 data/autostart/io.github.stdenis1980.Gloxi-wake.desktop \
  %{buildroot}%{_sysconfdir}/xdg/autostart/io.github.stdenis1980.Gloxi-wake.desktop
# The owl the .desktop file names (Icon=io.github.stdenis1980.Gloxi): without
# it the dock and the app grid show a generic icon.
install -Dm0644 data/icons/io.github.stdenis1980.Gloxi.svg \
  %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.Gloxi.svg
install -Dm0644 data/icons/io.github.stdenis1980.Gloxi-symbolic.svg \
  %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps/io.github.stdenis1980.Gloxi-symbolic.svg
for unit in gloxi@.socket gloxi@.service gloxi.slice vilna-llm.service \
            vilna-people-sync.service vilna-people-sync.path \
            vilna-mcp-gloxi-network@.service; do
  install -Dm0644 systemd/$unit %{buildroot}%{_unitdir}/$unit
done
install -Dm0755 systemd/vilna-llm-start \
  %{buildroot}%{_libexecdir}/vilna-llm/vilna-llm-start
install -Dm0644 systemd/system.slice.d/50-vilna-llm.conf \
  %{buildroot}%{_unitdir}/system.slice.d/50-vilna-llm.conf
install -Dm0644 systemd/gloxi.sysusers %{buildroot}%{_sysusersdir}/gloxi.conf
install -d %{buildroot}%{_datadir}/vilna/models

%check
%pytest

%pre -f gloxi.pre
%service_add_pre vilna-people-sync.service vilna-people-sync.path vilna-llm.service

%post
%service_add_post vilna-people-sync.service vilna-people-sync.path vilna-llm.service

%preun
%service_del_preun vilna-people-sync.service vilna-people-sync.path vilna-llm.service

%postun
%service_del_postun vilna-people-sync.service vilna-people-sync.path vilna-llm.service

%files
%license LICENSE
%doc README.md
%{_bindir}/gloxi
%{_bindir}/gloxid
%{_bindir}/vilna-people-sync
%{_bindir}/vilna-child-account
%{_bindir}/vilna-mcp-gloxi-network
%{_bindir}/gloxi-bench
%{_unitdir}/gloxi@.socket
%{_unitdir}/gloxi@.service
%{_unitdir}/vilna-llm.service
%dir %{_libexecdir}/vilna-llm
%{_libexecdir}/vilna-llm/vilna-llm-start
%{_unitdir}/gloxi.slice
%{_unitdir}/vilna-people-sync.service
%{_unitdir}/vilna-people-sync.path
%{_unitdir}/vilna-mcp-gloxi-network@.service
%dir %{_unitdir}/system.slice.d
%{_unitdir}/system.slice.d/50-vilna-llm.conf
%{_sysusersdir}/gloxi.conf
%dir %{_datadir}/vilna
%dir %{_datadir}/vilna/models
%{python_sitelib}/gloxi
%{python_sitelib}/gloxi-*.dist-info

%files session
%license LICENSE
%{_bindir}/gloxi-gtk
%{_datadir}/applications/io.github.stdenis1980.Gloxi.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.stdenis1980.Gloxi.svg
%{_datadir}/icons/hicolor/symbolic/apps/io.github.stdenis1980.Gloxi-symbolic.svg
%dir %{_sysconfdir}/xdg/autostart
%config %{_sysconfdir}/xdg/autostart/io.github.stdenis1980.Gloxi-wake.desktop

%changelog
