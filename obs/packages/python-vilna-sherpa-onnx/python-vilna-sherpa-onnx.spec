#
# spec file for package python-vilna-sherpa-onnx
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

# The speech engine of Gloxi's voice and dictation (ADR 0015). openSUSE has no
# sherpa-onnx, so this repackages the upstream binary wheels that the Gloxi
# Flatpak pins too (_service checks their SHA-256). No model is inside: Gloxi
# downloads the models after the person agrees.

# Only Gloxi uses it, and Gloxi is built for the primary Python. The wheel is
# for CPython 3.13: %%check fails when the primary Python moves on.
%define pythons python3
%define wheel_python cp313
# Prebuilt upstream binaries: no debuginfo to extract, nothing to strip.
%global debug_package %{nil}
%global __strip /bin/true
# Private libraries: they satisfy nobody else's dependencies.
%global __provides_exclude_from ^%{_libdir}/python3[.0-9]*/site-packages/sherpa_onnx/.*$
%global __requires_exclude ^lib(onnxruntime|sherpa-onnx.*)\\.so.*$
Name:           python-vilna-sherpa-onnx
# Built for the primary Python only, without %%python_subpackages, so the
# binary keeps this name; gloxi-session asks for the python3- one.
Provides:       python3-vilna-sherpa-onnx = %{version}
Version:        2.0.1
Release:        0
Summary:        Speech recognition and synthesis on this computer (sherpa-onnx)
# sherpa-onnx: Apache-2.0; the ONNX Runtime library inside it: MIT.
License:        Apache-2.0 AND MIT
URL:            https://github.com/k2-fsa/sherpa-onnx
Source0:        sherpa_onnx-%{version}-%{wheel_python}-%{wheel_python}-manylinux2014_x86_64.manylinux_2_17_x86_64.whl
Source1:        sherpa_onnx_core-%{version}-py3-none-manylinux2014_x86_64.whl
Source2:        LICENSE-onnxruntime
Source3:        ThirdPartyNotices-onnxruntime.txt
BuildRequires:  %{python_module base >= 3.13}
BuildRequires:  fdupes
# The wheel brings its own copy of ALSA (LGPL); the system one is used instead.
BuildRequires:  alsa-devel
BuildRequires:  patchelf
BuildRequires:  python-rpm-macros
BuildRequires:  unzip
ExclusiveArch:  x86_64

%description
sherpa-onnx turns speech into text and text into speech on the computer's
own processor, with ONNX Runtime. Gloxi uses it for dictation and for
reading its answers aloud. This package holds the upstream binaries and no
models.

%prep
%setup -q -c -T
unzip -q -o %{SOURCE0}
unzip -q -o %{SOURCE1}
cp %{SOURCE2} %{SOURCE3} .

%build

%install
site=%{buildroot}%{python3_sitearch}
install -d $site
cp -r sherpa_onnx sherpa_onnx-%{version}.dist-info sherpa_onnx_core-%{version}.dist-info $site/
# C headers are for compiling against the library; nobody does.
rm -r $site/sherpa_onnx/include
rm $site/*.dist-info/RECORD
# The system's ALSA instead of the copy in sherpa_onnx.libs, and only the
# package's own folders on the library search path.
ext=$(echo $site/sherpa_onnx/lib/_sherpa_onnx.*.so)
bundled=$(patchelf --print-needed $ext | grep '^libasound-')
patchelf --replace-needed "$bundled" libasound.so.2 $ext
patchelf --set-rpath '$ORIGIN' $ext
chmod 0755 $site/sherpa_onnx/lib/*.so
%fdupes $site

%check
PYTHONPATH=%{buildroot}%{python3_sitearch} PYTHONDONTWRITEBYTECODE=1 python3 -c '
import sherpa_onnx
assert sherpa_onnx.__version__.startswith("%{version}"), sherpa_onnx.__version__
sherpa_onnx.VadModelConfig()
'

%files
%license sherpa_onnx-%{version}.dist-info/licenses/LICENSE
%license LICENSE-onnxruntime ThirdPartyNotices-onnxruntime.txt
%{python3_sitearch}/sherpa_onnx
%{python3_sitearch}/sherpa_onnx-%{version}.dist-info
%{python3_sitearch}/sherpa_onnx_core-%{version}.dist-info

%changelog
