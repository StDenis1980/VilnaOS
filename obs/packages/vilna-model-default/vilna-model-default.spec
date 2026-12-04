#
# spec file for package vilna-model-default
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# Qwen's own Q8_0 is quantised to Q4_0 while the package is built (ADR 0008,
# addendum of 2026-12-02): Qwen publishes no Q4_0, and we take weights only
# from their publisher.
%define source_gguf Qwen3-4B-Q8_0.gguf
%define sha256 8c2f07f26af9747e41988551106f149b03eb9b5cb6df636027b6bf6278473300
%define gguf Qwen3-4B-Q4_0.gguf

Name:           vilna-model-default
Version:        2025.04.1
Release:        0
Summary:        Default local language model of Vilna (Qwen3 4B, Q4_0)
# The packaging is GPL-3.0-or-later; the weights are Qwen3's, Apache-2.0.
License:        Apache-2.0
URL:            https://huggingface.co/Qwen/Qwen3-4B-GGUF
# Fetched by OBS from the URL above and checked against %%{sha256} (_service).
Source0:        %{source_gguf}
Source1:        LICENSE-Qwen3
# llama-quantize
BuildRequires:  llamacpp
BuildArch:      noarch
Provides:       vilna-model = %{version}

%description
The weights of the model Gloxi uses on this computer: Qwen3 4B, quantised
to Q4_0 (about 2.4 GB), chosen in ADR 0008. llama.cpp repacks Q4_0 for AVX2,
so it writes faster than Q4_K_M on the processor (13.0 instead of 12.0
tokens a second on an i5-1340P) with the same results on Gloxi's tests.
vilna-llm.service serves them for everybody on the computer, so the
installer and the first conversation work without a network (ADR 0006,
ADR 0025).

%prep
cp %{SOURCE1} LICENSE
echo "%{sha256}  %{SOURCE0}" | sha256sum -c -

%build
# The same llama.cpp gives the same file: two runs with 4 and 8 threads
# gave one SHA-256 (b12359, 2.12.2026).
llama-quantize --allow-requantize %{SOURCE0} %{gguf} Q4_0
sha256sum %{gguf}

%install
install -Dm0644 %{gguf} %{buildroot}%{_datadir}/vilna/models/%{gguf}
ln -s %{gguf} %{buildroot}%{_datadir}/vilna/models/default.gguf
# A stable path and sum for whoever copies the weights elsewhere (the
# installer copies them from the live medium to the new disk).
sha256sum %{gguf} > %{buildroot}%{_datadir}/vilna/models/default.gguf.sha256

%files
%license LICENSE
%dir %{_datadir}/vilna
%dir %{_datadir}/vilna/models
%{_datadir}/vilna/models/%{gguf}
%{_datadir}/vilna/models/default.gguf
%{_datadir}/vilna/models/default.gguf.sha256

%changelog
