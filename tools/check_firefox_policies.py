#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lint the Firefox enterprise policies that the Vilna image ships.

The image ships one policy file, ``obs/packages/vilna-flatpak-defaults/firefox-policies.json``.
The package installs it as ``/usr/share/vilna/firefox-policies.json``; at every
boot ``tmpfiles.d`` copies it into the Flatpak extension
``org.mozilla.firefox.systemconfig``, and the live image copies it to
``/etc/firefox/policies/policies.json`` for the RPM Firefox (issue #834).

For every file the linter checks that:

* the file is strict JSON: UTF-8, no comments, no trailing commas, no ``NaN``
  or ``Infinity``, no duplicate keys (a repeated key silently wins in JSON),
  and the top level is ``{"policies": {...}}`` with no other top-level key;
* every policy name and every key inside a policy exists in the Mozilla
  Enterprise Policy schema (policy-templates, commit e52a810f, 21.12.2026),
  so a typo such as ``DisableTelmetry`` is an error, and every value has the
  type and, where the schema lists them, one of the values the schema allows;
  required keys of list entries (``Bookmarks`` needs ``Title`` and ``URL``) are
  present;
* the disables that Vilna decided in issue #834 are in place: studies off
  (``DisableFirefoxStudies: true``); sponsored top sites and sponsored stories
  on the home page, sponsored address-bar suggestions, extension and feature
  recommendations and "More from Mozilla" off by default; the AI sidebar
  chatbot, smart windows and custom widgets blocked by default. Everything
  except studies must stay unlocked, so that the person can turn it back on;
* telemetry and data reporting stay off: ``DisableTelemetry: true``, and no
  ``Preferences`` entry or ``DisableRemoteImprovements: false`` turns
  telemetry, health reports or Normandy back on;
* no policy sends data or traffic somewhere else or weakens security:
  a proxy in ``manual`` or ``autoConfig`` mode, DNS over HTTPS to another
  resolver, a changed update address, certificates installed by policy,
  enterprise roots, add-ons installed or allowed by policy, managed storage
  for add-ons, remote improvements, content analysis, policies for web sites
  (``3rdparty``), turning off tracking protection, and plain preferences that
  change telemetry, updates, proxies, DNS, certificates or the home page;
* every address in the policies (home page, bookmarks, managed bookmarks,
  search engines, support menu, first-run and post-update pages, DNS over
  HTTPS, proxy auto-config, update address, add-on install and update
  addresses, install sources) is ``https`` and its host is on the allowlist
  (empty by default; ``--allow-host`` adds a host or, with a leading dot, a
  domain and its subdomains). ``about:blank``, ``about:home`` and
  ``about:newtab`` are allowed, and so is plain ``http`` to ``localhost``,
  ``127.0.0.1`` or ``[::1]``. A user name or password in the address, a
  backslash, white space, control or invisible characters, percent-encoded
  host tricks, look-alike Unicode letters in the host and any other scheme
  are errors.

Errors (``path:line: error: rule: message``) make the exit code 1. Warnings
(``path:line: warning: rule: message``) are listed but do not fail the check
unless ``--strict`` is given. Messages are English and go through gettext.
Values that may hold secrets (a password inside an address) are never printed.

The linter only reads files. A file that is a symbolic link, a folder or
another special file is not followed and is an error. Nothing is written and
nothing is read from the network.

The check is off unless ``VILNA_CHECK_FIREFOX_POLICIES=1`` is set or
``--enable`` is given; without it the exit code is 2.

Run: VILNA_CHECK_FIREFOX_POLICIES=1 python3 tools/check_firefox_policies.py [FILE ...]
Without FILE, ``obs/packages/vilna-flatpak-defaults/firefox-policies.json`` of
this repository is checked.
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call,
switched off, or an input that cannot be checked.
"""

from __future__ import annotations

import difflib
import gettext
import ipaddress
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = "obs/packages/vilna-flatpak-defaults/firefox-policies.json"
ENABLE_ENV = "VILNA_CHECK_FIREFOX_POLICIES"

MAX_FILE_BYTES = 256 * 1024
MAX_DEPTH = 32
MAX_FILES = 100
MAX_FINDINGS = 500

_translation = gettext.translation("vilna-check-firefox-policies", fallback=True)


def _(message: str) -> str:
    """Translate a message for people (English source strings, gettext)."""
    return _translation.gettext(message)


class InputError(Exception):
    """The input cannot be checked (exit code 2)."""


# Mozilla Enterprise Policy schema, reduced to names, types, allowed values and
# required keys. Source: mozilla/policy-templates .schema-watch/policies-schema.json
# at commit e52a810f (21.12.2026). "URL" marks a string that holds an address.
SCHEMA: dict = json.loads(
    r"""
{"3rdparty":{"t":"object","props":{"Extensions":{"t":"object","pats":{"^.*$":{"t":["object","array"]}}}}},"AIControls":{"t":"object","props":{"Default":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"Translations":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"PDFAltText":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"SmartTabGroups":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"LinkPreviewKeyPoints":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"SidebarChatbot":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"SmartWindow":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"SpeechRecognition":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}},"CustomWidgets":{"t":"object","props":{"Value":{"enum":["available","blocked"],"t":"string"},"Locked":{"t":"boolean"}}}}},"AllowedDomainsForApps":{"t":"string"},"AllowFileSelectionDialogs":{"t":"boolean"},"AppAutoUpdate":{"t":"boolean"},"AppUpdatePin":{"t":"string"},"AppUpdateURL":"URL","Authentication":{"t":"object","props":{"SPNEGO":{"t":"array","items":{"t":"string"}},"Delegated":{"t":"array","items":{"t":"string"}},"NTLM":{"t":"array","items":{"t":"string"}},"AllowNonFQDN":{"t":"object","props":{"SPNEGO":{"t":"boolean"},"NTLM":{"t":"boolean"}}},"AllowProxies":{"t":"object","props":{"SPNEGO":{"t":"boolean"},"NTLM":{"t":"boolean"}}},"Locked":{"t":"boolean"},"PrivateBrowsing":{"t":"boolean"},"DisabledSchemes":{"t":"array","items":{"enum":["basic","digest","ntlm","negotiate"],"t":"string"}}}},"AutofillAddressEnabled":{"t":"boolean"},"AutofillCreditCardEnabled":{"t":"boolean"},"AutoLaunchProtocolsFromOrigins":{"t":"array","items":{"t":"object","props":{"allowed_origins":{"t":"array","items":"URL"},"protocol":{"t":"string"}},"req":["allowed_origins","protocol"]}},"BackgroundAppUpdate":{"t":"boolean"},"BlockAboutAddons":{"t":"boolean"},"BlockAboutConfig":{"t":"boolean"},"BlockAboutProfiles":{"t":"boolean"},"BlockAboutSupport":{"t":"boolean"},"Bookmarks":{"t":"array","items":{"t":"object","props":{"Title":{"t":"string"},"URL":"URL","Favicon":"URL","Placement":{"enum":["toolbar","menu"],"t":"string"},"Folder":{"t":"string"}},"req":["Title","URL"]}},"BrowserDataBackup":{"t":["boolean","object"],"props":{"AllowBackup":{"t":"boolean"},"AllowRestore":{"t":"boolean"}}},"CaptivePortal":{"t":"boolean"},"Certificates":{"t":"object","props":{"ImportEnterpriseRoots":{"t":"boolean"},"Install":{"t":"array","items":{"t":"string"}}}},"ClearOnShutdown":{"t":["boolean","object"],"props":{"BrowsingHistoryAndDownloads":{"t":"boolean"},"CookiesAndStorage":{"t":"boolean"},"Cache":{"t":"boolean"},"FormData":{"t":"boolean"},"SiteSettings":{"t":"boolean"},"Exceptions":{"t":"array","items":"URL"}}},"CNSA2KeyAgreementEnabled":{"t":"boolean"},"CompressionDictionaryTransportEnabled":{"t":"boolean"},"Containers":{"t":"object","props":{"Default":{"t":"array","items":{"t":"object","props":{"name":{"t":"string"},"icon":{"enum":["fingerprint","briefcase","dollar","cart","vacation","gift","food","fruit","pet","tree","chill","circle","fence","robot"],"t":"string"},"color":{"enum":["blue","cyan","green","yellow","orange","red","pink","purple","violet","gray"],"t":"string"}}}}}},"ContentAnalysis":{"t":"object","props":{"Enabled":{"t":"boolean"},"PipePathName":{"t":"string"},"AgentTimeout":{"t":"number"},"AllowUrlRegexList":{"t":"string"},"DenyUrlRegexList":{"t":"string"},"AgentName":{"t":"string"},"ClientSignature":{"t":"string"},"IsPerUser":{"t":"boolean"},"MaxConnectionsCount":{"t":"number"},"ShowBlockedResult":{"t":"boolean"},"DefaultResult":{"t":"number"},"TimeoutResult":{"t":"number"},"BypassForSameTabOperations":{"t":"boolean"},"InterceptionPoints":{"t":"object","props":{"Clipboard":{"t":"object","props":{"Enabled":{"t":"boolean"},"PlainTextOnly":{"t":"boolean"}}},"ClipboardCopy":{"t":"object","props":{"Enabled":{"t":"boolean"},"PlainTextOnly":{"t":"boolean"}}},"Download":{"t":"object","props":{"Enabled":{"t":"boolean"}}},"DragAndDrop":{"t":"object","props":{"Enabled":{"t":"boolean"},"PlainTextOnly":{"t":"boolean"}}},"FileUpload":{"t":"object","props":{"Enabled":{"t":"boolean"}}},"Print":{"t":"object","props":{"Enabled":{"t":"boolean"}}}}}}},"Cookies":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"AllowSession":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"Default":{"t":"boolean"},"AcceptThirdParty":{"enum":["always","never","from-visited"],"t":"string"},"RejectTracker":{"t":"boolean"},"ExpireAtSessionEnd":{"t":"boolean"},"Locked":{"t":"boolean"},"Behavior":{"enum":["accept","reject-foreign","reject","limit-foreign","reject-tracker","reject-tracker-and-partition-foreign","partition-foreign"],"t":"string"},"BehaviorPrivateBrowsing":{"enum":["accept","reject-foreign","reject","limit-foreign","reject-tracker","reject-tracker-and-partition-foreign","partition-foreign"],"t":"string"}}},"DefaultBrowserSettingEnabled":{"t":"boolean"},"DefaultDownloadDirectory":{"t":"string"},"DefaultSerialGuardSetting":{"enum":[2,3],"t":"number"},"DisableAccounts":{"t":"boolean"},"DisableAppUpdate":{"t":"boolean"},"DisableBuiltinPDFViewer":{"t":"boolean"},"DisabledCiphers":{"t":"object","props":{"TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256":{"t":"boolean"},"TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256":{"t":"boolean"},"TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256":{"t":"boolean"},"TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256":{"t":"boolean"},"TLS_ECDHE_ECDSA_WITH_AES_256_GCM_SHA384":{"t":"boolean"},"TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384":{"t":"boolean"},"TLS_ECDHE_RSA_WITH_AES_128_CBC_SHA":{"t":"boolean"},"TLS_ECDHE_ECDSA_WITH_AES_128_CBC_SHA":{"t":"boolean"},"TLS_ECDHE_RSA_WITH_AES_256_CBC_SHA":{"t":"boolean"},"TLS_ECDHE_ECDSA_WITH_AES_256_CBC_SHA":{"t":"boolean"},"TLS_DHE_RSA_WITH_AES_128_CBC_SHA":{"t":"boolean"},"TLS_DHE_RSA_WITH_AES_256_CBC_SHA":{"t":"boolean"},"TLS_RSA_WITH_AES_128_GCM_SHA256":{"t":"boolean"},"TLS_RSA_WITH_AES_256_GCM_SHA384":{"t":"boolean"},"TLS_RSA_WITH_AES_128_CBC_SHA":{"t":"boolean"},"TLS_RSA_WITH_AES_256_CBC_SHA":{"t":"boolean"},"TLS_RSA_WITH_3DES_EDE_CBC_SHA":{"t":"boolean"},"TLS_CHACHA20_POLY1305_SHA256":{"t":"boolean"},"TLS_AES_128_GCM_SHA256":{"t":"boolean"},"TLS_AES_256_GCM_SHA384":{"t":"boolean"}}},"DisableDefaultBrowserAgent":{"t":"boolean"},"DisableDeveloperTools":{"t":"boolean"},"DisableEncryptedClientHello":{"t":"boolean"},"DisableFeedbackCommands":{"t":"boolean"},"DisableFirefoxAccounts":{"t":"boolean"},"DisableFirefoxScreenshots":{"t":"boolean"},"DisableFirefoxStudies":{"t":"boolean"},"DisableForgetButton":{"t":"boolean"},"DisableFormHistory":{"t":"boolean"},"DisableLaunchOnLogin":{"t":"boolean"},"DisableMacOSUserPolicies":{"t":"boolean"},"DisableMasterPasswordCreation":{"t":"boolean"},"DisablePasswordReveal":{"t":"boolean"},"DisablePocket":{"t":"boolean"},"DisablePrivateBrowsing":{"t":"boolean"},"DisableProfileImport":{"t":"boolean"},"DisableProfileRefresh":{"t":"boolean"},"DisableRemoteImprovements":{"t":"boolean"},"DisableRemoteSettingsAndAcceptSecurityConsequences":{"t":"boolean"},"DisableSafeMode":{"t":"boolean"},"DisableSecurityBypass":{"t":"object","props":{"InvalidCertificate":{"t":"boolean"},"SafeBrowsing":{"t":"boolean"}}},"DisableSetDesktopBackground":{"t":"boolean"},"DisableSystemAddonUpdate":{"t":"boolean"},"DisableTelemetry":{"t":"boolean"},"DisableThirdPartyModuleBlocking":{"t":"boolean"},"DisplayBookmarksToolbar":{"any":[{"t":"boolean"},{"enum":["always","never","newtab"],"t":"string"}]},"DisplayMenuBar":{"any":[{"t":"boolean"},{"enum":["always","never","default-on","default-off"],"t":"string"}]},"DNSOverHTTPS":{"t":"object","props":{"Enabled":{"t":"boolean"},"ProviderURL":"URL","ExcludedDomains":{"t":"array","items":{"t":"string"}},"Fallback":{"t":"boolean"},"Locked":{"t":"boolean"}}},"DontCheckDefaultBrowser":{"t":"boolean"},"DownloadDirectory":{"t":"string"},"EnableTrackingProtection":{"t":"object","props":{"Value":{"t":"boolean"},"Locked":{"t":"boolean"},"Cryptomining":{"t":"boolean"},"Fingerprinting":{"t":"boolean"},"EmailTracking":{"t":"boolean"},"SuspectedFingerprinting":{"t":"boolean"},"Exceptions":{"t":"array","items":"URL"},"Category":{"enum":["standard","strict"],"t":"string"},"BaselineExceptions":{"t":"boolean"},"ConvenienceExceptions":{"t":"boolean"}}},"EncryptedMediaExtensions":{"t":"object","props":{"Enabled":{"t":"boolean"},"Locked":{"t":"boolean"}}},"ExemptDomainFileTypePairsFromFileTypeDownloadWarnings":{"t":"array","items":{"t":"object","props":{"file_extension":{"t":"string"},"domains":{"t":"array","items":{"t":"string"}}}}},"ExtensionInstallAllowlist":{"t":"array","items":{"t":"string"}},"ExtensionInstallBlocklist":{"t":"array","items":{"t":"string"}},"ExtensionInstallForcelist":{"t":"array","items":{"t":"string"}},"Extensions":{"t":"object","props":{"Install":{"t":"array","items":{"t":"string"}},"Uninstall":{"t":"array","items":{"t":"string"}},"Locked":{"t":"array","items":{"t":"string"}}}},"ExtensionSettings":{"t":"object","props":{"*":{"t":"object","props":{"installation_mode":{"enum":["allowed","blocked"],"t":"string"},"allowed_types":{"t":"array","items":{"enum":["extension","dictionary","locale","theme","sitepermission"],"t":"string"}},"blocked_install_message":{"t":"string"},"install_sources":{"t":"array","items":{"t":"string"}},"restricted_domains":{"t":"array","items":{"t":"string"}},"runtime_allowed_hosts":{"t":"array","items":{"t":"string"}},"runtime_blocked_hosts":{"t":"array","items":{"t":"string"}},"temporarily_allow_weak_signatures":{"t":"boolean"},"blocked_permissions":{"t":"array","items":{"t":"string"}},"allowed_permissions":{"t":"array","items":{"t":"string"}}}}},"pats":{"^(?!\\*$).*$":{"t":"object","props":{"installation_mode":{"enum":["allowed","blocked","force_installed","normal_installed"],"t":"string"},"install_url":{"t":"string"},"blocked_install_message":{"t":"string"},"updates_disabled":{"t":"boolean"},"update_url":{"t":"string"},"default_area":{"enum":["navbar","menupanel"],"t":"string"},"runtime_allowed_hosts":{"t":"array","items":{"t":"string"}},"runtime_blocked_hosts":{"t":"array","items":{"t":"string"}},"temporarily_allow_weak_signatures":{"t":"boolean"},"private_browsing":{"t":"boolean"},"blocked_permissions":{"t":"array","items":{"t":"string"}},"allowed_permissions":{"t":"array","items":{"t":"string"}}}}}},"ExtensionUpdate":{"t":"boolean"},"FirefoxHome":{"t":"object","props":{"Search":{"t":"boolean"},"Weather":{"t":"boolean"},"TopSites":{"t":"boolean"},"SponsoredTopSites":{"t":"boolean"},"Highlights":{"t":"boolean"},"Pocket":{"t":"boolean"},"Stories":{"t":"boolean"},"SponsoredPocket":{"t":"boolean"},"SponsoredStories":{"t":"boolean"},"Snippets":{"t":"boolean"},"Widgets":{"t":"object","props":{"Enabled":{"t":"boolean"},"Blocked":{"t":"array","items":{"t":"string"}}}},"Locked":{"t":"boolean"}}},"FirefoxSuggest":{"t":"object","props":{"WebSuggestions":{"t":"boolean"},"SponsoredSuggestions":{"t":"boolean"},"ImproveSuggest":{"t":"boolean"},"OnlineEnabled":{"t":"boolean"},"Locked":{"t":"boolean"}}},"GenerativeAI":{"t":"object","props":{"Chatbot":{"t":"boolean"},"SmartWindow":{"t":"boolean"},"LinkPreviews":{"t":"boolean"},"TabGroups":{"t":"boolean"},"Enabled":{"t":"boolean"},"Locked":{"t":"boolean"}}},"GoToIntranetSiteForSingleWordEntryInAddressBar":{"t":"boolean"},"Handlers":{"t":"object","pats":{"^(mimeTypes|extensions|schemes)$":{"t":"object","pats":{"^.*$":{"t":"object","props":{"action":{"enum":["saveToDisk","useHelperApp","useSystemDefault"],"t":"string"},"ask":{"t":"boolean"},"handlers":{"t":"array","items":{"t":"object","props":{"name":{"t":"string"},"path":{"t":"string"},"uriTemplate":{"t":"string"}}}}}}}}}},"HardwareAcceleration":{"t":"boolean"},"Homepage":{"t":"object","props":{"URL":"URL","Locked":{"t":"boolean"},"Additional":{"t":"array","items":"URL"},"StartPage":{"enum":["none","homepage","previous-session","homepage-locked"],"t":"string"},"NewTabOnRestore":{"t":"boolean"}}},"HttpAllowlist":{"t":"array","items":"URL"},"HttpsOnlyMode":{"enum":["allowed","disallowed","enabled","force_enabled"],"t":"string"},"InstallAddonsPermission":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Default":{"t":"boolean"}}},"IPProtectionAvailable":{"t":"boolean"},"LegacyProfiles":{"t":"boolean"},"LegacySameSiteCookieBehaviorEnabled":{"t":"boolean"},"LegacySameSiteCookieBehaviorEnabledForDomainList":{"t":"array","items":{"t":"string"}},"LocalFileLinks":{"t":"array","items":{"t":"string"}},"LocalNetworkAccess":{"t":"object","props":{"Enabled":{"t":"boolean"},"BlockTrackers":{"t":"boolean"},"EnablePrompting":{"t":"boolean"},"SkipDomains":{"t":"array","items":{"t":"string"}},"Locked":{"t":"boolean"}}},"ManagedBookmarks":{"t":"array","items":{"t":"object","props":{"children":{"t":"array","items":{"t":"object","props":{"favicon":"URL","name":{"t":"string"},"toplevel_name":{"t":"string"},"url":{"t":"string"},"children":{"t":"array","items":"MBNODE"}}}},"favicon":"URL","name":{"t":"string"},"toplevel_name":{"t":"string"},"url":{"t":"string"}}}},"ManualAppUpdateOnly":{"t":"boolean"},"MicrosoftEntraSSO":{"t":"boolean"},"NetworkPrediction":{"t":"boolean"},"NewTabPage":{"t":"boolean"},"NoDefaultBookmarks":{"t":"boolean"},"OfferToSaveLogins":{"t":"boolean"},"OfferToSaveLoginsDefault":{"t":"boolean"},"OverrideFirstRunPage":{"t":"string"},"OverridePostUpdatePage":"URL","PasswordManagerEnabled":{"t":"boolean"},"PasswordManagerExceptions":{"t":"array","items":"URL"},"PDFjs":{"t":"object","props":{"Enabled":{"t":"boolean"},"EnablePermissions":{"t":"boolean"}}},"Permissions":{"t":"object","props":{"Camera":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"BlockNewRequests":{"t":"boolean"},"Locked":{"t":"boolean"}}},"Microphone":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"BlockNewRequests":{"t":"boolean"},"Locked":{"t":"boolean"}}},"Autoplay":{"t":"object","props":{"Default":{"enum":["allow-audio-video","block-audio","block-audio-video"],"t":"string"},"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"Locked":{"t":"boolean"}}},"Location":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"BlockNewRequests":{"t":"boolean"},"Locked":{"t":"boolean"}}},"Notifications":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"BlockNewRequests":{"t":"boolean"},"Locked":{"t":"boolean"}}},"VirtualReality":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"BlockNewRequests":{"t":"boolean"},"Locked":{"t":"boolean"}}},"ScreenShare":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"BlockNewRequests":{"t":"boolean"},"Locked":{"t":"boolean"}}},"Clipboard":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Block":{"t":"array","items":"URL"},"BlockNewRequests":{"t":"boolean"},"Locked":{"t":"boolean"}}}}},"PictureInPicture":{"t":"object","props":{"Enabled":{"t":"boolean"},"Locked":{"t":"boolean"}}},"PopupBlocking":{"t":"object","props":{"Allow":{"t":"array","items":"URL"},"Default":{"t":"boolean"},"Locked":{"t":"boolean"}}},"PostQuantumKeyAgreementEnabled":{"t":"boolean"},"Preferences":{"t":"object","pats":{"^.*$":{"t":["number","boolean","string","object"],"props":{"Value":{"t":["number","boolean","string"]},"Status":{"enum":["default","locked","user","clear"],"t":"string"},"Type":{"enum":["number","boolean","string"],"t":"string"}}}}},"PrimaryPassword":{"t":"boolean"},"PrintingEnabled":{"t":"boolean"},"PrivateBrowsingModeAvailability":{"enum":[0,1,2],"t":"number"},"PromptForDownloadLocation":{"t":"boolean"},"Proxy":{"t":"object","props":{"Mode":{"enum":["none","system","manual","autoDetect","autoConfig"],"t":"string"},"Locked":{"t":"boolean"},"AutoConfigURL":"URL","FTPProxy":{"t":"string"},"HTTPProxy":{"t":"string"},"SSLProxy":{"t":"string"},"SOCKSProxy":{"t":"string"},"SOCKSVersion":{"enum":[4,5],"t":"number"},"UseHTTPProxyForAllProtocols":{"t":"boolean"},"Passthrough":{"t":"string"},"UseProxyForDNS":{"t":"boolean"},"AutoLogin":{"t":"boolean"}}},"RelaunchRequired":{"t":"object","props":{"NotificationPeriodHours":{"t":"number"},"RestartTimeOfDay":{"t":"object","props":{"Hour":{"t":"number"},"Minute":{"t":"number"}}}}},"RequestedLocales":{"t":["string","array"],"items":{"t":"string"}},"SanitizeOnShutdown":{"t":["boolean","object"],"props":{"Cache":{"t":"boolean"},"Cookies":{"t":"boolean"},"Downloads":{"t":"boolean"},"FormData":{"t":"boolean"},"History":{"t":"boolean"},"Sessions":{"t":"boolean"},"SiteSettings":{"t":"boolean"},"OfflineApps":{"t":"boolean"},"Locked":{"t":"boolean"},"Exceptions":{"t":"array","items":"URL"}}},"SearchBar":{"enum":["unified","separate"],"t":"string"},"SearchEngines":{"t":"object","props":{"Add":{"t":"array","items":{"t":"object","props":{"Name":{"t":"string"},"IconURL":"URL","Alias":{"t":"string"},"Description":{"t":"string"},"Encoding":{"t":"string"},"Method":{"enum":["GET","POST"],"t":"string"},"URLTemplate":{"t":"string"},"PostData":{"t":"string"},"SuggestURLTemplate":{"t":"string"}},"req":["Name","URLTemplate"]}},"Default":{"t":"string"},"DefaultPrivate":{"t":"string"},"PreventInstalls":{"t":"boolean"},"Remove":{"t":"array","items":{"t":"string"}},"RemoveAll":{"t":"boolean"}}},"SearchSuggestEnabled":{"t":"boolean"},"SecurityDevices":{"t":"object","props":{"Add":{"t":"object","pats":{"^.*$":{"t":"string"}}},"Delete":{"t":"array","items":{"t":"string"}}},"pats":{"^(?!Add$|Delete$).*$":{"t":"string"}}},"ShowHomeButton":{"t":"boolean"},"SitePolicies":{"t":"array","items":{"t":"object","props":{"Match":{"t":"array","items":{"t":"string"}},"Exceptions":{"t":"array","items":{"t":"string"}},"Policies":{"t":"object","props":{"DisableJit":{"t":"boolean"},"HttpsOnly":{"t":"boolean"},"DisableServiceWorkers":{"t":"boolean"},"Container":{"t":"object","props":{"id":{"t":"string"},"ephemeral":{"t":"boolean"}},"req":["id"]}}}},"req":["Policies"]}},"SkipTermsOfUse":{"t":"boolean"},"SSLVersionMax":{"enum":["tls1","tls1.1","tls1.2","tls1.3"],"t":"string"},"SSLVersionMin":{"enum":["tls1","tls1.1","tls1.2","tls1.3"],"t":"string"},"StartDownloadsInTempDirectory":{"t":"boolean"},"SupportMenu":{"t":"object","props":{"Title":{"t":"string"},"URL":"URL","AccessKey":{"t":"string"}},"req":["Title","URL"]},"TranslateEnabled":{"t":"boolean"},"UserMessaging":{"t":"object","props":{"WhatsNew":{"t":"boolean"},"ExtensionRecommendations":{"t":"boolean"},"FeatureRecommendations":{"t":"boolean"},"UrlbarInterventions":{"t":"boolean"},"SkipOnboarding":{"t":"boolean"},"MoreFromMozilla":{"t":"boolean"},"FirefoxLabs":{"t":"boolean"},"Locked":{"t":"boolean"}}},"UseSystemPrintDialog":{"t":"boolean"},"VisualSearchEnabled":{"t":"boolean"},"WebsiteFilter":{"t":"object","props":{"Block":{"t":"array","items":{"t":"string"}},"Exceptions":{"t":"array","items":{"t":"string"}}}},"WindowsSSO":{"t":"boolean"},"XSLTEnabled":{"t":"boolean"}}
"""
)


MB_NODE = SCHEMA["ManagedBookmarks"]["items"]["props"]["children"]["items"]

# Policies whose values may be given as a JSON string (contentMediaType).
STRING_ENCODED = frozenset(
    {
        "AutoLaunchProtocolsFromOrigins",
        "Containers",
        "ExtensionSettings",
        "Handlers",
        "ManagedBookmarks",
        "Preferences",
        "WebsiteFilter",
    }
)

# Issue #834: what the shipped policies switch off, and whether it stays unlocked.
# (path, expected value, must stay unlocked)
REQUIRED: tuple[tuple[tuple[str, ...], object, bool], ...] = (
    (("DisableFirefoxStudies",), True, False),
    (("FirefoxHome", "SponsoredTopSites"), False, True),
    (("FirefoxHome", "SponsoredStories"), False, True),
    (("FirefoxSuggest", "SponsoredSuggestions"), False, True),
    (("UserMessaging", "ExtensionRecommendations"), False, True),
    (("UserMessaging", "FeatureRecommendations"), False, True),
    (("UserMessaging", "MoreFromMozilla"), False, True),
    (("AIControls", "SidebarChatbot", "Value"), "blocked", True),
    (("AIControls", "SmartWindow", "Value"), "blocked", True),
    (("AIControls", "CustomWidgets", "Value"), "blocked", True),
)

# Policies that are errors because they send data or traffic elsewhere or
# weaken security, with the reason shown in the message.
FORBIDDEN = {
    "3rdparty": "managed storage can configure add-ons that send data elsewhere",
    "AppUpdateURL": "updates would come from another address",
    "ContentAnalysis": "page content would be sent to an analysis agent",
    "DisableRemoteSettingsAndAcceptSecurityConsequences": (
        "turning Remote Settings off stops security updates of lists and certificates"
    ),
}

# Preference prefixes that change telemetry, updates, proxies, DNS, certificates,
# add-on sources or the start page behind the back of the policy checks.
PREF_FORBIDDEN = (
    "toolkit.telemetry.",
    "datareporting.",
    "app.update.",
    "network.proxy.",
    "network.trr.",
    "security.enterprise_roots.",
    "browser.startup.homepage",
    "extensions.",
    "xpinstall.",
    "app.normandy.",
    "network.captive-portal-service.",
    "network.connectivity-service.",
    "security.tls.",
    "security.ssl.",
    "security.cert_pinning.",
    "security.OCSP.",
    "network.dns.",
    "browser.contentanalysis.",
)

# Telemetry-related preferences: an entry that switches them on is an error.
TELEMETRY_PREFS = (
    "toolkit.telemetry.enabled",
    "toolkit.telemetry.unified",
    "datareporting.healthreport.uploadenabled",
    "datareporting.policy.datasubmissionenabled",
    "app.shield.optoutstudies.enabled",
    "browser.discovery.enabled",
)

ALLOWED_ABOUT = frozenset({"about:blank", "about:home", "about:newtab"})
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# Characters that hide or reorder text: control and format characters, line and
# paragraph separators, surrogates, private use and unassigned code points.
INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"})

# Keys whose string values are addresses even when the schema types them as
# plain strings.
URL_KEYS = frozenset(
    {
        "URL",
        "Favicon",
        "favicon",
        "url",
        "URLTemplate",
        "SuggestURLTemplate",
        "IconURL",
        "ProviderURL",
        "AutoConfigURL",
        "install_url",
        "update_url",
        "uriTemplate",
        "install_sources",
    }
)
# Keys whose values are match patterns or origins, checked as addresses only
# when they carry a scheme or look like an address.
PATTERN_KEYS = frozenset(
    {
        "Match",
        "Exceptions",
        "Block",
        "Allow",
        "SkipDomains",
        "ExcludedDomains",
        "domains",
        "restricted_domains",
        "runtime_allowed_hosts",
        "runtime_blocked_hosts",
    }
)

HOST_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
    r"(\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str
    warning: bool = False

    def __str__(self) -> str:
        level = "warning" if self.warning else "error"
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {level}: {self.rule}: {self.message}"


def show(value: object) -> str:
    """A short, safe representation of a value for a message."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=True)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text if len(text) <= 80 else text[:77] + "..."


def type_name(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


# ------------------------------------------------------------------ JSON reading


class DuplicateKey(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def _pairs(pairs: list[tuple[str, object]]) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise DuplicateKey(key)
        out[key] = value
    return out


def _constant(name: str) -> object:
    raise ValueError(name)


def depth_of(value: object) -> int:
    """Nesting depth of containers, counted iteratively."""
    best = 0
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        item, lvl = stack.pop()
        if isinstance(item, dict):
            best = max(best, lvl)
            stack.extend((v, lvl + 1) for v in item.values())
        elif isinstance(item, list):
            best = max(best, lvl)
            stack.extend((v, lvl + 1) for v in item)
        if best > MAX_DEPTH:
            return best
    return best


class LineIndex:
    """Best-effort line numbers: the line of an occurrence of a key in the text."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.starts = [0]
        for i, ch in enumerate(text):
            if ch == "\n":
                self.starts.append(i + 1)

    def line_at(self, pos: int) -> int:
        lo, hi = 0, len(self.starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def _needles(self, key: str) -> list[str]:
        out = [json.dumps(key)]
        raw = json.dumps(key, ensure_ascii=False)
        if raw not in out:
            out.append(raw)
        return out

    def key_line(self, key: str) -> int:
        best = -1
        for needle in self._needles(key):
            pos = self.text.find(needle)
            if pos >= 0 and (best < 0 or pos < best):
                best = pos
        return self.line_at(best) if best >= 0 else 0

    def dup_line(self, key: str) -> int:
        for needle in self._needles(key):
            first = self.text.find(needle)
            if first < 0:
                continue
            second = self.text.find(needle, first + len(needle))
            return self.line_at(second if second >= 0 else first)
        return 0


# ------------------------------------------------------------------ the checker


class Checker:
    def __init__(self, path: str, text: str, allow_hosts: Sequence[str]) -> None:
        self.path = path
        self.lines = LineIndex(text)
        self.allow_hosts = list(allow_hosts)
        self.findings: list[Finding] = []

    def error(self, line: int, rule: str, message: str) -> None:
        if len(self.findings) < MAX_FINDINGS:
            self.findings.append(Finding(self.path, line, rule, message))

    def warn(self, line: int, rule: str, message: str) -> None:
        if len(self.findings) < MAX_FINDINGS:
            self.findings.append(Finding(self.path, line, rule, message, warning=True))

    def line_of(self, key: str) -> int:
        return self.lines.key_line(key)

    # ---------------------------------------------------------- schema
    def check_value(self, schema: object, value: object, where: str, key: str) -> None:
        line = self.line_of(key)
        if schema == "URL":
            if not isinstance(value, str):
                self.error(
                    line,
                    "type",
                    _("{where}: must be a string address, got {t}").format(
                        where=where, t=type_name(value)
                    ),
                )
                return
            if value == "":
                return
            self.check_url(value, where, line, key)
            return
        if schema == "MBNODE":
            schema = MB_NODE
        assert isinstance(schema, dict)
        if "any" in schema:
            for option in schema["any"]:
                if self.matches(option, value):
                    return
            self.error(
                line,
                "value",
                _("{where}: value {v} is not allowed").format(where=where, v=show(value)),
            )
            return
        types = schema.get("t")
        types = [types] if isinstance(types, str) else list(types or [])
        actual = type_name(value)
        if actual not in types:
            self.error(
                line,
                "type",
                _("{where}: must be {want}, got {t}").format(
                    where=where, want=" or ".join(types), t=actual
                ),
            )
            return
        if "enum" in schema and value not in schema["enum"]:
            self.error(
                line,
                "value",
                _("{where}: value {v} is not one of {allowed}").format(
                    where=where,
                    v=show(value),
                    allowed=", ".join(json.dumps(x) for x in schema["enum"]),
                ),
            )
            return
        if isinstance(value, dict):
            self.check_object(schema, value, where)
        if isinstance(value, list) and "items" in schema:
            for i, item in enumerate(value):
                self.check_value(schema["items"], item, f"{where}[{i}]", key)

    def matches(self, schema: object, value: object) -> bool:
        if schema == "URL":
            return isinstance(value, str)
        assert isinstance(schema, dict)
        types = schema.get("t")
        types = [types] if isinstance(types, str) else list(types or [])
        if type_name(value) not in types:
            return False
        return "enum" not in schema or value in schema["enum"]

    def check_object(self, schema: dict, value: dict, where: str) -> None:
        props = schema.get("props", {})
        pats = schema.get("pats", {})
        for key, item in value.items():
            sub = f"{where}.{key}" if where else key
            if key in props:
                self.check_value(props[key], item, sub, key)
                continue
            matched = [s for p, s in pats.items() if re.search(p, key)]
            if matched:
                self.check_preference_like(matched[0], item, sub, key, where)
                continue
            known = list(props)
            self.unknown(key, sub, known)
        for req in schema.get("req", []):
            if req not in value:
                top = where.split(".")[0].split("[")[0]
                self.error(
                    self.line_of(top),
                    "required-key",
                    _("{where}: required key {k} is missing").format(where=where, k=req),
                )

    def check_preference_like(
        self, schema: object, item: object, sub: str, key: str, parent: str
    ) -> None:
        if parent == "Preferences":
            self.check_preference(key, item)
            return
        if parent == "3rdparty.Extensions":
            # Managed storage of add-ons: free-form, but addresses inside are checked.
            self.scan_free(item, sub)
            return
        self.check_value(schema, item, sub, key)

    def unknown(self, key: str, where: str, known: list[str]) -> None:
        close = difflib.get_close_matches(key, known, n=1, cutoff=0.6)
        if not close:
            lower = difflib.get_close_matches(
                key.lower(), [k.lower() for k in known], n=1, cutoff=0.8
            )
            if lower:
                close = [k for k in known if k.lower() == lower[0]]
        hint = _("; did you mean {k}?").format(k=close[0]) if close else ""
        self.error(
            self.line_of(key),
            "unknown-key",
            _("{where}: unknown key{hint}").format(where=show(where), hint=hint),
        )

    def check_preference(self, name: str, value: object) -> None:
        line = self.line_of(name)
        where = f"Preferences.{name}"
        if isinstance(value, dict):
            for key in value:
                if key not in ("Value", "Status", "Type"):
                    self.unknown(key, where, ["Value", "Status", "Type"])
            if "Value" in value and not isinstance(value["Value"], (str, int, float, bool)):
                self.error(
                    line,
                    "type",
                    _("{where}.Value: must be a string, number or boolean").format(where=where),
                )
            if "Status" in value and value["Status"] not in ("default", "locked", "user", "clear"):
                self.error(
                    line,
                    "value",
                    _("{where}.Status: value {v} is not allowed").format(
                        where=where, v=show(value["Status"])
                    ),
                )
            if "Type" in value and value["Type"] not in ("number", "boolean", "string"):
                self.error(
                    line,
                    "value",
                    _("{where}.Type: value {v} is not allowed").format(
                        where=where, v=show(value["Type"])
                    ),
                )
            inner = value.get("Value")
            status = value.get("Status")
        elif isinstance(value, (str, int, float, bool)):
            inner = value
            status = None
        else:
            self.error(line, "type", _("{where}: must be a value or an object").format(where=where))
            return
        lower = name.lower()
        if status == "clear":
            return
        if lower in TELEMETRY_PREFS and inner is not False and inner != 0:
            self.error(
                line,
                "telemetry",
                _("{where}: turns telemetry or data reporting on").format(where=where),
            )
            return
        for prefix in PREF_FORBIDDEN:
            if lower.startswith(prefix.lower()):
                self.error(
                    line,
                    "preference",
                    _("{where}: preferences under {p} are not allowed in the image").format(
                        where=where, p=prefix
                    ),
                )
                return
        if isinstance(inner, str) and ("://" in inner or SCHEME_RE.match(inner)):
            self.check_url(inner, where, line, name)

    def scan_free(self, value: object, where: str) -> None:
        stack: list[tuple[object, str]] = [(value, where)]
        while stack:
            item, path = stack.pop()
            if isinstance(item, dict):
                stack.extend((v, f"{path}.{k}") for k, v in item.items())
            elif isinstance(item, list):
                stack.extend((v, f"{path}[{i}]") for i, v in enumerate(item))
            elif isinstance(item, str) and ("://" in item or SCHEME_RE.match(item)):
                self.check_url(item, path, 0, "")

    # ---------------------------------------------------------- top level
    def check_document(self, doc: object) -> None:
        if not isinstance(doc, dict):
            self.error(1, "structure", _('the top level must be an object {"policies": {...}}'))
            return
        for key in doc:
            if key != "policies":
                self.unknown(key, key, ["policies"])
        if "policies" not in doc:
            self.error(1, "structure", _('the top-level key "policies" is missing'))
            return
        policies = doc["policies"]
        if not isinstance(policies, dict):
            self.error(self.line_of("policies"), "structure", _('"policies" must be an object'))
            return
        for name, value in policies.items():
            if name not in SCHEMA:
                self.unknown(name, f"policies.{name}", list(SCHEMA))
                continue
            if name in STRING_ENCODED and isinstance(value, str):
                try:
                    decoded = json.loads(value, object_pairs_hook=_pairs, parse_constant=_constant)
                except (ValueError, DuplicateKey, RecursionError):
                    self.error(
                        self.line_of(name),
                        "json",
                        _("policies.{n}: the JSON string cannot be read").format(n=name),
                    )
                    continue
                if name == "Preferences" or not isinstance(decoded, (dict, list)):
                    self.error(
                        self.line_of(name),
                        "type",
                        _("{n}: must be {want}, got string").format(
                            n=name,
                            want="array"
                            if name in ("ManagedBookmarks", "AutoLaunchProtocolsFromOrigins")
                            else "object",
                        ),
                    )
                    continue
                value = decoded
            self.check_value(SCHEMA[name], value, name, name)
            self.check_policy_rules(name, value)
            self.scan_urls(name, value)
        self.check_required(policies)
        self.check_telemetry(policies)

    # ---------------------------------------------------------- issue #834
    def check_required(self, policies: dict) -> None:
        base = self.line_of("policies")
        locked_reported: set[str] = set()
        for path, want, unlocked in REQUIRED:
            node: object = policies
            missing = False
            for part in path:
                if isinstance(node, dict) and part in node:
                    node = node[part]
                else:
                    missing = True
                    break
            label = ".".join(path)
            if missing:
                self.error(
                    base,
                    "required-disable",
                    _("{p} is missing: issue #834 switches it off by default").format(p=label),
                )
                continue
            if isinstance(want, bool):
                same = node is want
            else:
                same = isinstance(node, str) and node == want
            if not same:
                self.error(
                    self.line_of(path[-1]),
                    "required-disable",
                    _("{p} is {v}, must be {w} (issue #834)").format(
                        p=label, v=show(node), w=json.dumps(want)
                    ),
                )
            if unlocked and len(path) > 1:
                parent = policies.get(path[0])
                if isinstance(parent, dict):
                    spots = [(path[0], parent)]
                    if len(path) > 2 and isinstance(parent.get(path[1]), dict):
                        spots.append((".".join(path[:2]), parent[path[1]]))
                    for spot, obj in spots:
                        if obj.get("Locked") is True and spot not in locked_reported:
                            locked_reported.add(spot)
                            self.error(
                                self.line_of(spot.split(".")[-1]),
                                "locked",
                                _(
                                    "{p}.Locked is true: issue #834 lets the person turn it back on"
                                ).format(p=spot),
                            )
        home = policies.get("FirefoxHome")
        if isinstance(home, dict) and home.get("SponsoredPocket") is True:
            self.error(
                self.line_of("SponsoredPocket"),
                "required-disable",
                _("FirefoxHome.SponsoredPocket is true: sponsored content must be off"),
            )
        ai = policies.get("AIControls")
        if (
            isinstance(ai, dict)
            and isinstance(ai.get("Default"), dict)
            and ai["Default"].get("Value") == "available"
        ):
            self.error(
                self.line_of("Default"),
                "required-disable",
                _("AIControls.Default.Value is available: AI features must stay blocked"),
            )

    def check_telemetry(self, policies: dict) -> None:
        if policies.get("DisableTelemetry") is not True:
            line = (
                self.line_of("DisableTelemetry")
                if "DisableTelemetry" in policies
                else self.line_of("policies")
            )
            self.error(
                line, "telemetry", _("DisableTelemetry: true is missing: telemetry must be off")
            )
        if policies.get("DisableRemoteImprovements") is False:
            self.error(
                self.line_of("DisableRemoteImprovements"),
                "telemetry",
                _("DisableRemoteImprovements is false: remote experiments stay on"),
            )
        if policies.get("DisableFirefoxStudies") is False:
            pass  # reported by check_required

    # ---------------------------------------------------------- risky policies
    def check_policy_rules(self, name: str, value: object) -> None:
        line = self.line_of(name)
        if name in FORBIDDEN:
            if name == "DisableRemoteSettingsAndAcceptSecurityConsequences" and value is not True:
                return
            if (
                name == "ContentAnalysis"
                and isinstance(value, dict)
                and value.get("Enabled") is False
            ):
                return
            self.error(
                line,
                "forbidden-policy",
                _("{n} is not allowed: {why}").format(n=name, why=_(FORBIDDEN[name])),
            )
            return
        if name == "Proxy" and isinstance(value, dict):
            mode = value.get("Mode")
            servers = [
                k
                for k in ("HTTPProxy", "SSLProxy", "FTPProxy", "SOCKSProxy", "AutoConfigURL")
                if value.get(k)
            ]
            if mode in ("manual", "autoConfig", "autoDetect"):
                self.error(
                    line,
                    "proxy",
                    _("Proxy.Mode {m}: traffic would go through another server").format(m=mode),
                )
            elif servers:
                self.error(line, "proxy", _("Proxy names a proxy server"))
        elif name == "DNSOverHTTPS" and isinstance(value, dict):
            if value.get("Enabled") is True or value.get("ProviderURL"):
                self.error(line, "doh", _("DNSOverHTTPS sends DNS queries to another resolver"))
        elif name == "Certificates" and isinstance(value, dict):
            if value.get("Install"):
                self.error(line, "certificates", _("Certificates.Install adds certificates"))
            if value.get("ImportEnterpriseRoots") is True:
                self.error(
                    line,
                    "certificates",
                    _("Certificates.ImportEnterpriseRoots trusts the system store"),
                )
        elif name == "Extensions" and isinstance(value, dict) and value.get("Install"):
            self.error(line, "extensions", _("Extensions.Install installs add-ons by policy"))
        elif name == "ExtensionSettings" and isinstance(value, dict):
            for ext, conf in value.items():
                if not isinstance(conf, dict):
                    continue
                if conf.get("installation_mode") in ("force_installed", "normal_installed"):
                    self.error(
                        line,
                        "extensions",
                        _("ExtensionSettings.{e}: add-ons must not be installed by policy").format(
                            e=show(ext)
                        ),
                    )
                if conf.get("install_sources"):
                    self.error(
                        line,
                        "extensions",
                        _(
                            "ExtensionSettings.{e}.install_sources allows other add-on sources"
                        ).format(e=show(ext)),
                    )
        elif name == "ExtensionInstallForcelist" and value:
            self.error(
                line, "extensions", _("ExtensionInstallForcelist installs add-ons by policy")
            )
        elif (
            name == "EnableTrackingProtection"
            and isinstance(value, dict)
            and value.get("Value") is False
        ):
            self.error(
                line,
                "tracking-protection",
                _("EnableTrackingProtection.Value is false: tracking protection is off"),
            )
        elif name == "NetworkPrediction" and value is True:
            self.warn(
                line,
                "network-prediction",
                _("NetworkPrediction is true: Firefox pre-connects to sites"),
            )
        elif name == "OverrideFirstRunPage" and isinstance(value, str) and value == "":
            pass
        elif name in ("DisableFirefoxAccounts", "DisableAccounts") and value is False:
            self.warn(line, "accounts", _("{n} is false").format(n=name))

    # ---------------------------------------------------------- addresses
    def scan_urls(self, name: str, value: object) -> None:
        """Check addresses in places the schema types as plain strings."""
        if isinstance(value, str) and name in ("OverrideFirstRunPage",):
            if value:
                self.check_url(value, name, self.line_of(name), name)
            return
        stack: list[tuple[object, str, str]] = [(value, name, name)]
        while stack:
            item, path, key = stack.pop()
            if isinstance(item, dict):
                for k, v in item.items():
                    stack.append((v, f"{path}.{k}", k))
            elif isinstance(item, list):
                for i, v in enumerate(item):
                    stack.append((v, f"{path}[{i}]", key))
            elif isinstance(item, str) and item:
                if key in URL_KEYS and not self.schema_url_field(name, key):
                    self.check_url(item, path, self.line_of(key), key)
                elif (
                    key in PATTERN_KEYS
                    or name
                    in (
                        "Extensions",
                        "ExtensionInstallForcelist",
                        "ExtensionInstallAllowlist",
                        "ExtensionInstallBlocklist",
                    )
                ) and ("://" in item or SCHEME_RE.match(item)):
                    self.check_url(item, path, self.line_of(key), key, pattern=True)

    def schema_url_field(self, name: str, key: str) -> bool:
        """Fields the schema already types as URL (checked during schema validation)."""
        if name in ("AppUpdateURL", "OverridePostUpdatePage"):
            return True
        if name == "AutoLaunchProtocolsFromOrigins" and key == "allowed_origins":
            return True
        return key in ("URL", "Favicon", "favicon", "ProviderURL", "AutoConfigURL")

    def host_allowed(self, host: str) -> bool:
        for allowed in self.allow_hosts:
            if allowed.startswith("."):
                if host == allowed[1:] or host.endswith(allowed):
                    return True
            elif host == allowed:
                return True
        return False

    def check_url(self, url: str, where: str, line: int, key: str, pattern: bool = False) -> None:
        def bad(message: str) -> None:
            self.error(line, "url", f"{where}: {message}")

        if len(url) > 2048:
            bad(_("address longer than 2048 characters"))
            return
        for ch in url:
            if ch.isspace() or unicodedata.category(ch) in INVISIBLE_CATEGORIES:
                bad(_("address contains white space or an invisible character"))
                return
        if "\\" in url:
            bad(_("address contains a backslash"))
            return
        if url.lower() in ALLOWED_ABOUT:
            return
        if pattern:
            # Match patterns: *://host/*, scheme://host/*, <all_urls>, host.
            if url == "<all_urls>":
                bad(_("<all_urls> covers every site"))
                return
            m = re.match(r"^(\*|https?|file|ftp)://", url)
            if m:
                if m.group(1) in ("*", "http"):
                    bad(_("match pattern {u} allows plain http").format(u=show(url)))
                url = "https://" + url[m.end() :]
            elif "://" not in url:
                url = "https://" + url
        try:
            parts = urlsplit(url)
        except ValueError:
            bad(_("address cannot be parsed"))
            return
        scheme = parts.scheme.lower()
        if not scheme:
            bad(_("address {u} has no scheme; only https is allowed").format(u=show(url)))
            return
        if scheme not in ("https", "http"):
            bad(_("scheme {s} is not allowed; only https is allowed").format(s=show(scheme)))
            return
        netloc = parts.netloc
        if "@" in netloc:
            bad(_("address contains a user name or password"))
            return
        if "%" in netloc:
            bad(_("address contains a percent escape in the host"))
            return
        try:
            host = parts.hostname
            parts.port  # noqa: B018  (raises ValueError for a bad port)
        except ValueError:
            bad(_("address has an invalid host or port"))
            return
        if not host:
            bad(_("address has no host"))
            return
        if not host.isascii():
            bad(
                _("host {h} has non-ASCII letters (look-alike risk); use punycode").format(
                    h=show(host)
                )
            )
            return
        host = host.lower()
        if host.endswith("."):
            bad(_("host {h} ends with a dot").format(h=show(host)))
            return
        try:
            ipaddress.ip_address(host)
            is_ip = True
        except ValueError:
            is_ip = False
        if not is_ip and not HOST_RE.match(host):
            bad(_("host {h} is not a valid host name").format(h=show(host)))
            return
        local = host in LOCAL_HOSTS
        if is_ip and not local:
            try:
                addr = ipaddress.ip_address(host)
                if addr.is_loopback:
                    local = True
            except ValueError:
                pass
        if scheme == "http" and not local:
            bad(_("address {u} is plain http; only https is allowed").format(u=show(url)))
            return
        if local:
            return
        if is_ip:
            bad(_("address {h} is an IP address, not an allowed host").format(h=show(host)))
            return
        if not self.host_allowed(host):
            bad(_("host {h} is not on the allowlist").format(h=show(host)))
            return
        query = unquote(parts.query).lower()
        if re.search(r"(https?:)?//", query):
            self.warn(
                line, "url-redirect", f"{where}: " + _("the query string holds another address")
            )


# ------------------------------------------------------------------ files


class _NotUtf8(Exception):
    pass


def read_file(path: Path, label: str) -> str:
    try:
        info = path.lstat()
    except OSError as err:
        raise InputError(f"{label}: {err.strerror}") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{p}: is a symbolic link; not followed").format(p=label))
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("{p}: not a regular file").format(p=label))
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(_("{p}: larger than {n} bytes").format(p=label, n=MAX_FILE_BYTES))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror}") from None
    if len(data) > MAX_FILE_BYTES:
        raise InputError(_("{p}: larger than {n} bytes").format(p=label, n=MAX_FILE_BYTES))
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise _NotUtf8 from None


def check_text(label: str, text: str, allow_hosts: Sequence[str]) -> list[Finding]:
    checker = Checker(label, text, allow_hosts)
    try:
        doc = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except DuplicateKey as err:
        checker.error(
            checker.lines.dup_line(err.key),
            "duplicate-key",
            _("key {k} appears more than once").format(k=show(err.key)),
        )
        return checker.findings
    except RecursionError:
        raise InputError(_("{p}: nested too deeply").format(p=label)) from None
    except ValueError as err:
        if isinstance(err, json.JSONDecodeError):
            checker.error(err.lineno, "json", _("not valid JSON: {m}").format(m=err.msg))
        else:
            checker.error(
                1, "json", _("not valid JSON: {m} is not allowed").format(m=show(str(err)))
            )
        return checker.findings
    if depth_of(doc) > MAX_DEPTH:
        raise InputError(_("{p}: nested deeper than {n} levels").format(p=label, n=MAX_DEPTH))
    checker.check_document(doc)
    return checker.findings


USAGE = """Usage: check_firefox_policies.py [--enable] [--strict] [--allow-host HOST]... [FILE ...]

  --enable           run the check (or set VILNA_CHECK_FIREFOX_POLICIES=1)
  --strict           warnings also make the exit code 1
  --allow-host HOST  allow https addresses on HOST
                     ('.example.org' means the domain and its subdomains)
  FILE               a policies.json file; default:
                     obs/packages/vilna-flatpak-defaults/firefox-policies.json

Exit code: 0 all good, 1 problems found, 2 wrong call, switched off, or input
that cannot be checked."""

HOST_ARG_RE = re.compile(
    r"^\.?[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["-h"], ["--help"]):
        print(__doc__.strip().splitlines()[0] if __doc__ else "")
        print(USAGE)
        return 0
    enable = os.environ.get(ENABLE_ENV) == "1"
    strict = False
    allow: list[str] = []
    files: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--enable":
            enable = True
        elif arg == "--strict":
            strict = True
        elif arg == "--allow-host" or arg.startswith("--allow-host="):
            if arg == "--allow-host":
                i += 1
                if i >= len(args):
                    print(_("--allow-host needs a host name"), file=sys.stderr)
                    return 2
                host = args[i]
            else:
                host = arg.split("=", 1)[1]
            host = host.lower()
            if not HOST_ARG_RE.match(host) or not host.strip("."):
                print(
                    _("--allow-host: {h} is not a host name").format(h=show(host)), file=sys.stderr
                )
                return 2
            allow.append(host)
        elif arg == "--":
            files.extend(args[i + 1 :])
            break
        elif arg.startswith("-") and arg != "-":
            print(_("unknown option {o}").format(o=show(arg)), file=sys.stderr)
            print(USAGE, file=sys.stderr)
            return 2
        else:
            files.append(arg)
        i += 1
    if not enable:
        print(
            _("check_firefox_policies is off: set {env}=1 or pass --enable").format(env=ENABLE_ENV),
            file=sys.stderr,
        )
        return 2
    if any("\0" in given for given in files):
        print(_("a file name cannot hold a NUL byte"), file=sys.stderr)
        return 2
    if len(files) > MAX_FILES:
        print(_("more than {n} files").format(n=MAX_FILES), file=sys.stderr)
        return 2
    labels: list[tuple[Path, str]] = []
    if files:
        for given in files:
            labels.append((Path(given), given))
    else:
        labels.append((ROOT / DEFAULT_FILE, DEFAULT_FILE))
    findings: list[Finding] = []
    checked = 0
    for path, label in labels:
        try:
            text = read_file(path, label)
            findings.extend(check_text(label, text, allow))
        except _NotUtf8:
            findings.append(Finding(label, 0, "encoding", _("not valid UTF-8")))
        except InputError as err:
            print(f"{_('cannot check')}: {err}", file=sys.stderr)
            return 2
        except RecursionError:
            print(f"{_('cannot check')}: {_('input nested too deeply')}", file=sys.stderr)
            return 2
        checked += 1
    findings.sort(key=lambda f: (f.path, f.line, f.warning, f.rule, f.message))
    for finding in findings:
        print(finding, file=sys.stderr)
    errors = sum(not f.warning for f in findings)
    warnings = len(findings) - errors
    print(_("{n} files checked: {e} errors, {w} warnings").format(n=checked, e=errors, w=warnings))
    if errors or (strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
