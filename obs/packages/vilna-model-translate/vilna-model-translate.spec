#
# spec file for package vilna-model-translate
#
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
#

%define folder madlad400-3b-ct2

Name:           vilna-model-translate
Version:        2026.12.7
Release:        0
Summary:        Optional translation model of Gloxi (MADLAD-400 3B, int8)
# The packaging is GPL-3.0-or-later; the weights are Google's, Apache-2.0.
License:        Apache-2.0
URL:            https://huggingface.co/StDenys1980/madlad400-3b-mt-ct2-int8
# Fetched by OBS from the URL above at revision 10eb4cd and checked
# against the SHA-256 sums below (_service).
Source0:        model.bin
Source1:        config.json
Source2:        shared_vocabulary.json
Source3:        sentencepiece.model
Source4:        LICENSE
BuildArch:      noarch

%description
The weights of the model that translates public texts for Gloxi (the weather
warnings, for one): Google's MADLAD-400 3B converted to CTranslate2 int8
(about 2.8 GB). Gloxi uses it only when "[translate] engine = madlad" is set
and ctranslate2 and sentencepiece are installed; otherwise the chat model
translates. The same files can be fetched without this package by
"gloxi translate-model".

%prep
echo "890ed3b7e4654dcf1b9e7f2ce6ce641447462e782881e81aac443568eb1ca702  %{SOURCE0}" | sha256sum -c -
echo "90fb54962455a4e0a0bc7235c0f063d7e46d9c1a1ae003af8059809abd6aeece  %{SOURCE1}" | sha256sum -c -
echo "c327551ce3ca6efc7b437e11a267f79979893332dda8a1d146e2c950815193f8  %{SOURCE2}" | sha256sum -c -
echo "ef11ac9a22c7503492f56d48dce53be20e339b63605983e9f27d2cd0e0f3922c  %{SOURCE3}" | sha256sum -c -
echo "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4  %{SOURCE4}" | sha256sum -c -

%install
install -Dm0644 %{SOURCE0} %{buildroot}%{_datadir}/vilna/models/%{folder}/model.bin
install -Dm0644 %{SOURCE1} %{buildroot}%{_datadir}/vilna/models/%{folder}/config.json
install -Dm0644 %{SOURCE2} %{buildroot}%{_datadir}/vilna/models/%{folder}/shared_vocabulary.json
install -Dm0644 %{SOURCE3} %{buildroot}%{_datadir}/vilna/models/%{folder}/sentencepiece.model
install -Dm0644 %{SOURCE4} %{buildroot}%{_datadir}/vilna/models/%{folder}/LICENSE

%files
%dir %{_datadir}/vilna
%dir %{_datadir}/vilna/models
%dir %{_datadir}/vilna/models/%{folder}
%license %{_datadir}/vilna/models/%{folder}/LICENSE
%{_datadir}/vilna/models/%{folder}/model.bin
%{_datadir}/vilna/models/%{folder}/config.json
%{_datadir}/vilna/models/%{folder}/shared_vocabulary.json
%{_datadir}/vilna/models/%{folder}/sentencepiece.model

%changelog
