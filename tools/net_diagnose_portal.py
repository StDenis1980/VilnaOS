#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Captive-portal and protected-DNS conflict analysis for tools/net_diagnose.py (D307).

Vilna sends DNS over TLS only (obs/packages/vilna-branding/50-vilna-dns.conf,
ADR 0027 section 5). Hotel, cafe and airport networks with a sign-in page
(captive portal) often block DNS-over-TLS (TCP/853), and NetworkManager then
reports "limited" instead of "portal". tools/net_diagnose.py explains that as
CONNECTIVITY_LIMITED, which does not tell the person what to do.

This module reads one more recorded, read-only snapshot, ``portal_dns.txt``,
with probes saved earlier: the HTTP answer of the connectivity check, the
DHCP/RA Captive-Portal URI (RFC 8910), the addresses a known connectivity host
resolved to, the TLS result, reachability of TCP/853, UDP/53 and a browser DoH
endpoint, /etc/resolv.conf, DNSSEC results and the VPN state. It turns them
into findings with plain explanations and safe next steps in Ukrainian,
English and Spanish, and merges them into a report of tools/net_diagnose.py.

It never runs commands, never opens sockets, never changes the system and
never needs root. tools/net_diagnose.py uses it only with
``--portal-dns-checks`` or ``VILNA_NET_DIAGNOSE_PORTAL=1`` (off by default).

Snapshot format (one ``key: value`` per line, ``#`` starts a comment; a value
of ``|`` starts an indented block)::

    http_status: 302
    http_location: http://login.hotel.example/
    http_body: |
      <html><meta http-equiv="refresh" content="0;url=http://login.hotel.example/">
    expected_status: 204
    nm_connectivity: limited
    dhcp_captive_portal_uri: https://login.hotel.example/
    resolved_addresses: 192.168.50.1
    expected_addresses: 198.51.100.20
    tls_result: hostname_mismatch
    dot_853: timeout
    udp_53: ok
    dns_over_tls: yes
    resolv_conf: |
      nameserver 127.0.0.53
    doh: blocked
    doh_client: firefox
    local_dns: ok
    dnssec: yes
    dns_rcode: SERVFAIL
    dns_ad: 0
    vpn: active
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

PORTAL_ENV = "VILNA_NET_DIAGNOSE_PORTAL"
PORTAL_FILENAME = "portal_dns.txt"
SUPPORTED_LANGS = ("uk", "en", "es")

MAX_KEYS = 64
MAX_VALUE_CHARS = 2048
MAX_BODY_CHARS = 65536
MAX_EVIDENCE = 8

SCALAR_KEYS = frozenset(
    {
        "http_status",
        "http_location",
        "expected_status",
        "expected_body",
        "nm_connectivity",
        "dhcp_captive_portal_uri",
        "ra_captive_portal_uri",
        "connectivity_host",
        "resolved_addresses",
        "expected_addresses",
        "tls_result",
        "tls_certificate_name",
        "dns_over_tls",
        "dot_853",
        "udp_53",
        "doh",
        "doh_client",
        "local_dns",
        "dnssec",
        "dns_rcode",
        "dns_ad",
        "vpn",
    }
)
BLOCK_KEYS = frozenset({"http_body", "resolv_conf"})

# Causes of net_diagnose.py that mean the link itself is not usable. A portal
# or a DNS conflict cannot be judged then and must not hide such a cause.
LOWER_LAYER_CAUSES = frozenset(
    {
        "NM_NOT_RUNNING",
        "NM_ASLEEP",
        "RFKILL_BLOCKED",
        "WIFI_RADIO_DISABLED",
        "ETHERNET_NO_CARRIER",
        "NO_ACTIVE_INTERFACE",
        "WIFI_AUTH_FAILED",
        "DHCP_FAILED",
        "LINK_LOCAL_ONLY",
        "KILLSWITCH_ROUTE",
        "NO_DEFAULT_ROUTE",
        "GATEWAY_UNREACHABLE",
    }
)

_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s*:\s?(.*)$")
_STATUS_LINE_RE = re.compile(r"^HTTP/\d(?:\.\d)?\s+(\d{3})\b")
_META_REFRESH_RE = re.compile(r"<meta[^>]+http-equiv\s*=\s*[\"']?refresh", re.IGNORECASE)
_LOGIN_FORM_RE = re.compile(
    r"<form\b|type\s*=\s*[\"']?password|\b(?:login|log in|sign in|signin)\b",
    re.IGNORECASE,
)
_JS_REDIRECT_RE = re.compile(r"location(?:\.href)?\s*=\s*[\"']", re.IGNORECASE)

_BIDI = frozenset(
    {
        0x00AD,
        0x034F,
        0x061C,
        0x115F,
        0x1160,
        0x17B4,
        0x17B5,
        0x180E,
        0x200B,
        0x200C,
        0x200D,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2060,
        0x2061,
        0x2062,
        0x2063,
        0x2064,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
        0xFEFF,
    }
)


def clean(value: str, *, max_len: int = 200) -> str:
    """Drop control, invisible and BiDi characters and clamp the length."""
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if code in _BIDI:
            continue
        if ch in ("\r", "\n", "\t"):
            out.append(" ")
            continue
        if code < 0x20 or 0x7F <= code <= 0x9F:
            continue
        out.append(ch)
        if len(out) >= max_len:
            break
    return " ".join("".join(out).split())


@dataclass
class PortalDnsSnapshot:
    values: dict[str, str] = field(default_factory=dict)
    blocks: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    keys_seen: int = 0

    def get(self, key: str) -> str | None:
        val = self.values.get(key)
        return val if val else None

    def low(self, key: str) -> str | None:
        val = self.get(key)
        return val.lower() if val is not None else None


@dataclass(frozen=True)
class Finding:
    code: str
    node_id: str
    status: str  # "fail" | "warn"
    evidence: tuple[str, ...]


def _is_indented(line: str) -> bool:
    return line[:1] in (" ", "\t")


def parse_snapshot(text: str) -> PortalDnsSnapshot:
    """Parse a ``portal_dns.txt`` snapshot; malformed lines become warnings."""
    snap = PortalDnsSnapshot()
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if _is_indented(raw):
            snap.warnings.append("Ignored an indented line outside a block")
            continue
        m = _KEY_RE.match(raw)
        if not m:
            snap.warnings.append(f"Ignored a line without 'key: value': {clean(raw, max_len=60)}")
            continue
        key = m.group(1).lower()
        value = m.group(2)
        if snap.keys_seen >= MAX_KEYS:
            snap.warnings.append(f"Ignored keys after the first {MAX_KEYS}")
            break
        snap.keys_seen += 1
        if key in BLOCK_KEYS and value.strip() == "|":
            block: list[str] = []
            size = 0
            truncated = False
            while i < len(lines) and (_is_indented(lines[i]) or not lines[i].strip()):
                line = lines[i]
                i += 1
                piece = line[2:] if line.startswith("  ") else line.lstrip()
                if size + len(piece) > MAX_BODY_CHARS:
                    truncated = True
                    continue
                block.append(piece)
                size += len(piece) + 1
            if truncated:
                snap.warnings.append(f"Truncated the block of {key}")
            snap.blocks.setdefault(key, "\n".join(block))
            continue
        if key not in SCALAR_KEYS and key not in BLOCK_KEYS:
            snap.warnings.append(f"Ignored unknown key: {clean(key, max_len=40)}")
            continue
        if len(value) > MAX_VALUE_CHARS:
            snap.warnings.append(f"Truncated a long value of {key}")
            value = value[:MAX_VALUE_CHARS]
        if key in snap.values or key in snap.blocks:
            snap.warnings.append(f"Ignored a repeated key: {key}")
            continue
        if key in BLOCK_KEYS:
            snap.blocks[key] = value
        else:
            snap.values[key] = value.strip()
    _split_raw_http(snap)
    return snap


def _split_raw_http(snap: PortalDnsSnapshot) -> None:
    """Accept a whole recorded HTTP response inside the ``http_body`` block."""
    body = snap.blocks.get("http_body")
    if not body:
        return
    lines = body.splitlines()
    if not lines:
        return
    m = _STATUS_LINE_RE.match(lines[0].strip())
    if not m:
        return
    snap.values.setdefault("http_status", m.group(1))
    rest: list[str] = []
    in_headers = True
    for line in lines[1:]:
        if in_headers:
            if not line.strip():
                in_headers = False
                continue
            if line.lower().startswith("location:"):
                snap.values.setdefault("http_location", line.split(":", 1)[1].strip())
            continue
        rest.append(line)
    snap.blocks["http_body"] = "\n".join(rest)


def _int(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip()
    if not re.fullmatch(r"\d{3}", value):
        return None
    return int(value)


def _addresses(value: str | None) -> list[Any]:
    out: list[Any] = []
    if not value:
        return out
    for tok in re.split(r"[\s,;]+", value):
        tok = tok.strip("[]").split("%", 1)[0]
        if not tok:
            continue
        try:
            out.append(ipaddress.ip_address(tok))
        except ValueError:
            continue
    return out


_LOCAL_NETS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "0.0.0.0/8",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "::/128",
    )
)


def _is_local_address(addr: Any) -> bool:
    """True for router, LAN, loopback and link-local addresses (not documentation ranges)."""
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return any(addr.version == net.version and addr in net for net in _LOCAL_NETS)


def _safe_url(url: str | None) -> str:
    """Show scheme and host of a URL only; paths and queries may carry tokens."""
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
        if parts.scheme and parts.hostname:
            return clean(f"{parts.scheme}://{parts.hostname}/", max_len=120)
    except ValueError:
        pass
    return clean(url, max_len=80)


_REDIRECTS = frozenset({301, 302, 303, 307, 308})


def detect_portal(
    snap: PortalDnsSnapshot, *, nm_connectivity: str | None
) -> tuple[list[str], bool]:
    """Return (evidence of a captive portal, whether the connectivity check passed)."""
    portal: list[str] = []
    passed = False
    status = _int(snap.get("http_status"))
    expected = _int(snap.get("expected_status"))
    if expected is None:
        expected = 204
    body = snap.blocks.get("http_body", "")
    location = snap.get("http_location")
    conn = (snap.low("nm_connectivity") or nm_connectivity or "").lower()

    if status in _REDIRECTS:
        where = f" to {_safe_url(location)}" if location else ""
        portal.append(f"connectivity check: HTTP {status} redirect{where}")
    elif status == 511:
        portal.append("connectivity check: HTTP 511 Network Authentication Required")
    elif status == 200 and expected != 200:
        if _META_REFRESH_RE.search(body):
            portal.append(
                f"connectivity check: HTTP 200 with a meta refresh instead of HTTP {expected}"
            )
        elif _LOGIN_FORM_RE.search(body):
            portal.append(
                f"connectivity check: HTTP 200 with a sign-in form instead of HTTP {expected}"
            )
        elif _JS_REDIRECT_RE.search(body):
            portal.append(
                f"connectivity check: HTTP 200 with a script redirect instead of HTTP {expected}"
            )
        else:
            expected_body = snap.get("expected_body")
            if expected_body and body.strip() and body.strip() != expected_body.strip():
                portal.append(
                    "connectivity check: HTTP 200 with an unexpected body instead of "
                    f"HTTP {expected}"
                )
    elif status is not None and status == expected:
        expected_body = snap.get("expected_body")
        if not expected_body or body.strip() == expected_body.strip():
            passed = True

    for key, label in (
        ("dhcp_captive_portal_uri", "DHCP option 114 (RFC 8910)"),
        ("ra_captive_portal_uri", "IPv6 RA option 37 (RFC 8910)"),
    ):
        uri = snap.get(key)
        if uri and conn != "full":
            portal.append(f"{label} Captive-Portal URI: {_safe_url(uri)}")

    resolved = _addresses(snap.get("resolved_addresses"))
    expected_addrs = _addresses(snap.get("expected_addresses"))
    if resolved:
        local = [a for a in resolved if _is_local_address(a)]
        host = clean(snap.get("connectivity_host") or "connectivity host", max_len=80)
        if local and not any(_is_local_address(a) for a in expected_addrs):
            portal.append(
                f"DNS answer for {host} is a local address: " + ", ".join(str(a) for a in local[:3])
            )
        elif (
            expected_addrs
            and not (set(resolved) & set(expected_addrs))
            and (conn in {"portal", "limited"} or status in _REDIRECTS or status in {200, 511})
        ):
            portal.append(
                f"DNS answer for {host} differs from the known addresses: "
                + ", ".join(str(a) for a in resolved[:3])
            )

    tls = snap.low("tls_result")
    if tls in {"hostname_mismatch", "mismatch", "unknown_issuer", "self_signed"} and (
        tls in {"hostname_mismatch", "mismatch"} or conn != "full" or portal
    ):
        name = snap.get("tls_certificate_name")
        suffix = f" (certificate for {clean(name, max_len=80)})" if name else ""
        portal.append(f"HTTPS connectivity check: certificate {tls}{suffix}")

    if conn == "portal":
        portal.append("nmcli CONNECTIVITY=portal")
    return portal[:MAX_EVIDENCE], passed


def _dot_mode(snap: PortalDnsSnapshot, resolvectl_dot: str | None) -> str | None:
    mode = snap.low("dns_over_tls")
    if mode is None and resolvectl_dot:
        mode = resolvectl_dot.lower()
    return mode


def _strict_dot(mode: str | None) -> bool:
    return mode in {"yes", "true", "strict"}


def _resolv_conf_servers(block: str | None) -> list[str]:
    servers: list[str] = []
    for line in (block or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0].lower() == "nameserver":
            servers.append(parts[1])
    return servers


_STUBS = frozenset({"127.0.0.53", "127.0.0.54"})
_BAD = frozenset({"timeout", "refused", "blocked", "reset", "fail", "failed", "unreachable"})


def detect_protected_dns(
    snap: PortalDnsSnapshot,
    *,
    resolvectl_dot: str | None,
    vpn_default_route: bool,
) -> list[Finding]:
    """Findings about DNS-over-TLS, DoH, the stub resolver, DNSSEC and VPN."""
    findings: list[Finding] = []
    mode = _dot_mode(snap, resolvectl_dot)
    dot = snap.low("dot_853")
    udp = snap.low("udp_53")
    vpn = snap.low("vpn") in {"yes", "active", "up", "on"} or vpn_default_route

    if _strict_dot(mode) and dot in _BAD - {"unreachable"}:
        ev = [f"DNSOverTLS={mode}", f"TCP/853 to the encrypted resolver: {dot}"]
        if udp:
            ev.append(f"UDP/53 plain DNS: {udp}")
        if vpn:
            ev.append("VPN tunnel is active")
            findings.append(
                Finding("PROTECTED_DNS_VPN_DOT_CONFLICT", "dns_resolution", "fail", tuple(ev))
            )
        else:
            findings.append(
                Finding("PROTECTED_DNS_DOT_BLOCKED", "dns_resolution", "fail", tuple(ev))
            )

    servers = _resolv_conf_servers(snap.blocks.get("resolv_conf"))
    foreign = [s for s in servers if s not in _STUBS]
    if foreign and _strict_dot(mode):
        ev = [
            "/etc/resolv.conf nameserver: " + ", ".join(clean(s, max_len=60) for s in foreign[:3]),
            "expected the systemd-resolved stub 127.0.0.53",
            f"DNSOverTLS={mode}",
        ]
        if vpn:
            ev.append("VPN tunnel is active")
        findings.append(
            Finding("PROTECTED_DNS_RESOLV_CONFLICT", "dns_resolution", "warn", tuple(ev))
        )

    doh = snap.low("doh")
    local = snap.low("local_dns")
    client = clean(snap.get("doh_client") or "browser", max_len=30)
    if doh in _BAD and local in {"ok", "works"}:
        findings.append(
            Finding(
                "PROTECTED_DNS_DOH_BLOCKED",
                "dns_resolution",
                "warn",
                (f"DoH endpoint of {client}: {doh}", "local DNS (stub resolver): ok"),
            )
        )
    elif doh == "ok" and local in {"fail", "failed", "timeout", "servfail", "down"}:
        findings.append(
            Finding(
                "PROTECTED_DNS_LOCAL_DOWN_DOH_OK",
                "dns_resolution",
                "fail",
                (f"DoH endpoint of {client}: ok", f"local DNS (stub resolver): {local}"),
            )
        )

    dnssec = snap.low("dnssec")
    rcode = (snap.get("dns_rcode") or "").upper()
    ad = (snap.get("dns_ad") or "").lower()
    if dnssec in {"yes", "true"} and rcode == "SERVFAIL" and ad in {"0", "no", "false"}:
        findings.append(
            Finding(
                "PROTECTED_DNS_DNSSEC_FAILURE",
                "dns_resolution",
                "fail",
                ("DNSSEC=yes", "answer: SERVFAIL", "AD=0"),
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Texts for people (uk / en / es)
# ---------------------------------------------------------------------------

FINDING_TITLES: Mapping[str, Mapping[str, str]] = {
    "captive_portal": {
        "uk": "Портал входу (Captive Portal)",
        "en": "Captive portal",
        "es": "Portal cautivo",
    },
    "dns_resolution": {
        "uk": "Розв'язання імен (DNS)",
        "en": "Name resolution (DNS)",
        "es": "Resolución de nombres (DNS)",
    },
}

FINDING_TEXTS: Mapping[str, Mapping[str, Mapping[str, Any]]] = {
    "CAPTIVE_PORTAL": {
        "uk": {
            "summary": (
                "Мережа пускає в інтернет лише після входу на своїй сторінці "
                "(портал входу готелю, кафе чи аеропорту)."
            ),
            "steps": [
                "Відкрийте браузер і зайдіть на будь-який сайт через http:// — мережа "
                "покаже свою сторінку входу.",
                "Пройдіть вхід або прийміть умови, а потім перевірте інтернет ще раз.",
            ],
        },
        "en": {
            "summary": (
                "The network lets you online only after a sign-in on its own page "
                "(a captive portal of a hotel, cafe or airport)."
            ),
            "steps": [
                "Open a browser and visit any site over http:// so the network can show "
                "its sign-in page.",
                "Sign in or accept the terms, then check the internet again.",
            ],
        },
        "es": {
            "summary": (
                "La red solo deja salir a internet tras iniciar sesión en su propia página "
                "(portal cautivo de hotel, cafetería o aeropuerto)."
            ),
            "steps": [
                "Abre el navegador y entra en cualquier sitio por http:// para que la red "
                "muestre su página de inicio de sesión.",
                "Inicia sesión o acepta las condiciones y vuelve a comprobar internet.",
            ],
        },
    },
    "CAPTIVE_PORTAL_PROTECTED_DNS": {
        "uk": {
            "summary": (
                "Мережа вимагає входу на своїй сторінці (портал входу), а суворий "
                "зашифрований DNS (DNS-over-TLS) не дає знайти адресу цієї сторінки, "
                "тому система бачить лише «обмежене» з'єднання."
            ),
            "steps": [
                "Дочекайтеся, поки служба захисту мережі відкриє коротке вікно для входу, "
                "або попросіть про це через Sandro, якщо увімкнено kill switch VPN.",
                "Пройдіть вхід на сторінці порталу; після появи інтернету зашифрований DNS "
                "увімкнеться знову сам.",
                "Не вимикайте зашифрований DNS назавжди: після входу він знову захищає запити.",
            ],
        },
        "en": {
            "summary": (
                "The network requires a sign-in on its own page (captive portal), and strict "
                "encrypted DNS (DNS-over-TLS) cannot look up that page, so the system only "
                "sees a 'limited' connection."
            ),
            "steps": [
                "Wait for the network protection service to open its short sign-in window, "
                "or ask for it through Sandro if the VPN kill switch is on.",
                "Sign in on the portal page; encrypted DNS turns itself back on once the "
                "internet works.",
                "Do not switch encrypted DNS off for good: after the sign-in it protects "
                "your lookups again.",
            ],
        },
        "es": {
            "summary": (
                "La red exige iniciar sesión en su propia página (portal cautivo) y el DNS "
                "cifrado estricto (DNS-over-TLS) no puede encontrar esa página, así que el "
                "sistema solo ve una conexión «limitada»."
            ),
            "steps": [
                "Espera a que el servicio de protección de red abra su breve ventana de "
                "inicio de sesión, o pídelo mediante Sandro si el kill switch de la VPN "
                "está activo.",
                "Inicia sesión en el portal; el DNS cifrado se reactiva solo cuando vuelve "
                "internet.",
                "No desactives el DNS cifrado para siempre: tras iniciar sesión vuelve a "
                "proteger tus consultas.",
            ],
        },
    },
    "PROTECTED_DNS_DOT_BLOCKED": {
        "uk": {
            "summary": (
                "Мережа не пропускає зашифрований DNS (DNS-over-TLS, порт 853), а звичайний "
                "DNS працює. Ознак порталу входу немає, тож це блокування мережі, а не вхід."
            ),
            "steps": [
                "Перевірте, чи відкривається інший сайт, і спитайте адміністратора мережі, "
                "чи дозволено порт 853.",
                "В іншій мережі перевірте ще раз; не вимикайте зашифрований DNS без потреби.",
            ],
        },
        "en": {
            "summary": (
                "The network does not let encrypted DNS (DNS-over-TLS, port 853) through, "
                "while plain DNS works. There is no sign of a captive portal, so this is "
                "network blocking, not a sign-in."
            ),
            "steps": [
                "Check whether another site opens and ask the network administrator "
                "whether port 853 is allowed.",
                "Try again on another network; do not turn encrypted DNS off unless needed.",
            ],
        },
        "es": {
            "summary": (
                "La red no deja pasar el DNS cifrado (DNS-over-TLS, puerto 853), aunque el "
                "DNS normal funciona. No hay señales de portal cautivo, así que es un bloqueo "
                "de la red y no un inicio de sesión."
            ),
            "steps": [
                "Comprueba si se abre otro sitio y pregunta al administrador de la red si "
                "el puerto 853 está permitido.",
                "Prueba en otra red; no desactives el DNS cifrado salvo que sea necesario.",
            ],
        },
    },
    "PROTECTED_DNS_VPN_DOT_CONFLICT": {
        "uk": {
            "summary": (
                "Увімкнено VPN і суворий зашифрований DNS, але з'єднання DNS-over-TLS "
                "(порт 853) не проходить: тунель або мережа його блокує."
            ),
            "steps": [
                "Перевірте стан VPN і чи працює DNS усередині тунелю.",
                "Перепідключіть VPN; якщо не допоможе, спробуйте інший сервер VPN.",
            ],
        },
        "en": {
            "summary": (
                "A VPN and strict encrypted DNS are on, but the DNS-over-TLS connection "
                "(port 853) does not get through: the tunnel or the network blocks it."
            ),
            "steps": [
                "Check the VPN state and whether DNS works inside the tunnel.",
                "Reconnect the VPN; if that does not help, try another VPN server.",
            ],
        },
        "es": {
            "summary": (
                "Hay una VPN y DNS cifrado estricto activos, pero la conexión DNS-over-TLS "
                "(puerto 853) no pasa: el túnel o la red la bloquean."
            ),
            "steps": [
                "Comprueba el estado de la VPN y si el DNS funciona dentro del túnel.",
                "Vuelve a conectar la VPN; si no ayuda, prueba otro servidor VPN.",
            ],
        },
    },
    "PROTECTED_DNS_RESOLV_CONFLICT": {
        "uk": {
            "summary": (
                "Файл /etc/resolv.conf вказує не на локальну службу systemd-resolved "
                "(127.0.0.53), тому частина програм питає DNS напряму й оминає "
                "зашифрований DNS."
            ),
            "steps": [
                "Подивіться, куди веде /etc/resolv.conf (ls -l /etc/resolv.conf); у Vilna "
                "він має вести на stub-resolv.conf.",
                "Якщо його змінив VPN чи інша програма, поверніть типовий файл після "
                "відключення VPN.",
            ],
        },
        "en": {
            "summary": (
                "/etc/resolv.conf does not point at the local systemd-resolved service "
                "(127.0.0.53), so some programs ask DNS directly and bypass encrypted DNS."
            ),
            "steps": [
                "See where /etc/resolv.conf leads (ls -l /etc/resolv.conf); on Vilna it "
                "should lead to stub-resolv.conf.",
                "If a VPN or another program changed it, restore the default file after "
                "the VPN disconnects.",
            ],
        },
        "es": {
            "summary": (
                "/etc/resolv.conf no apunta al servicio local systemd-resolved (127.0.0.53), "
                "así que algunos programas consultan el DNS directamente y evitan el DNS "
                "cifrado."
            ),
            "steps": [
                "Mira adónde lleva /etc/resolv.conf (ls -l /etc/resolv.conf); en Vilna "
                "debería llevar a stub-resolv.conf.",
                "Si lo cambió una VPN u otro programa, restaura el archivo predeterminado "
                "al desconectar la VPN.",
            ],
        },
    },
    "PROTECTED_DNS_DOH_BLOCKED": {
        "uk": {
            "summary": (
                "Браузер не може дістатися свого сервера DNS-over-HTTPS, хоча системний DNS "
                "працює. Сайти в цьому браузері можуть не відкриватися."
            ),
            "steps": [
                "Перевірте налаштування захищеного DNS у браузері та спробуйте інший "
                "постачальник DoH.",
                "Якщо мережа блокує DoH, браузер може тимчасово використовувати системний DNS.",
            ],
        },
        "en": {
            "summary": (
                "The browser cannot reach its DNS-over-HTTPS server, although the system DNS "
                "works. Sites may fail to open in this browser."
            ),
            "steps": [
                "Check the secure DNS settings in the browser and try another DoH provider.",
                "If the network blocks DoH, the browser can temporarily use the system DNS.",
            ],
        },
        "es": {
            "summary": (
                "El navegador no puede llegar a su servidor DNS-over-HTTPS, aunque el DNS del "
                "sistema funciona. Puede que los sitios no se abran en este navegador."
            ),
            "steps": [
                "Revisa los ajustes de DNS seguro del navegador y prueba otro proveedor DoH.",
                "Si la red bloquea DoH, el navegador puede usar temporalmente el DNS del sistema.",
            ],
        },
    },
    "PROTECTED_DNS_LOCAL_DOWN_DOH_OK": {
        "uk": {
            "summary": (
                "Системний DNS не відповідає, хоча DNS-over-HTTPS браузера працює. Тому "
                "сайти відкриваються в браузері, але не в інших програмах."
            ),
            "steps": [
                "Перевірте стан systemd-resolved: resolvectl status.",
                "Перевірте DNS у профілі мережі та перепідключіться до мережі.",
            ],
        },
        "en": {
            "summary": (
                "The system DNS does not answer, although the browser's DNS-over-HTTPS works. "
                "Sites open in the browser but not in other programs."
            ),
            "steps": [
                "Check systemd-resolved: resolvectl status.",
                "Check DNS in the network profile and reconnect to the network.",
            ],
        },
        "es": {
            "summary": (
                "El DNS del sistema no responde, aunque el DNS-over-HTTPS del navegador "
                "funciona. Los sitios se abren en el navegador pero no en otros programas."
            ),
            "steps": [
                "Comprueba systemd-resolved: resolvectl status.",
                "Revisa el DNS del perfil de red y vuelve a conectarte a la red.",
            ],
        },
    },
    "PROTECTED_DNS_DNSSEC_FAILURE": {
        "uk": {
            "summary": (
                "Перевірка DNSSEC не проходить: відповідь SERVFAIL без підтвердження "
                "автентичності. Так буває, коли мережевий пристрій змінює DNS-відповіді."
            ),
            "steps": [
                "Перевірте те саме ім'я в іншій мережі або через зашифрований DNS.",
                "Перевірте системний час: хибний час теж ламає DNSSEC.",
            ],
        },
        "en": {
            "summary": (
                "DNSSEC validation fails: the answer is SERVFAIL without the authenticated "
                "flag. This happens when a network device changes DNS answers."
            ),
            "steps": [
                "Check the same name on another network or through encrypted DNS.",
                "Check the system clock: a wrong clock also breaks DNSSEC.",
            ],
        },
        "es": {
            "summary": (
                "La validación DNSSEC falla: la respuesta es SERVFAIL sin la marca de "
                "autenticidad. Ocurre cuando un dispositivo de red cambia las respuestas DNS."
            ),
            "steps": [
                "Comprueba el mismo nombre en otra red o mediante DNS cifrado.",
                "Comprueba la hora del sistema: una hora incorrecta también rompe DNSSEC.",
            ],
        },
    },
}


def _lang(lang: str) -> str:
    return lang if lang in SUPPORTED_LANGS else "en"


def finding_dict(f: Finding, lang: str) -> dict[str, Any]:
    lang = _lang(lang)
    text = FINDING_TEXTS[f.code][lang]
    titles = FINDING_TITLES.get(f.node_id, FINDING_TITLES["dns_resolution"])
    return {
        "cause_code": f.code,
        "layer": f.node_id,
        "status": f.status,
        "title": titles.get(lang, titles["en"]),
        "summary": str(text["summary"]),
        "evidence": [clean(e, max_len=220) for e in f.evidence[:MAX_EVIDENCE]],
        "next_steps": list(text["steps"]),
    }


_DOT_CODES = frozenset({"PROTECTED_DNS_DOT_BLOCKED", "PROTECTED_DNS_VPN_DOT_CONFLICT"})


def analyse(
    snap: PortalDnsSnapshot,
    *,
    nm_connectivity: str | None,
    resolvectl_dot: str | None,
    vpn_default_route: bool,
    primary_code: str,
) -> list[Finding]:
    """Return ordered findings; the first one may replace the primary cause."""
    if primary_code in LOWER_LAYER_CAUSES:
        return []
    portal_ev, _passed = detect_portal(snap, nm_connectivity=nm_connectivity)
    protected = detect_protected_dns(
        snap, resolvectl_dot=resolvectl_dot, vpn_default_route=vpn_default_route
    )
    if not portal_ev:
        return protected
    dot_conflict = any(p.code in _DOT_CODES for p in protected)
    code = "CAPTIVE_PORTAL_PROTECTED_DNS" if dot_conflict else "CAPTIVE_PORTAL"
    evidence = list(portal_ev)
    for p in protected:
        if p.code in _DOT_CODES:
            evidence.extend(p.evidence)
    findings = [Finding(code, "captive_portal", "fail", tuple(evidence[:MAX_EVIDENCE]))]
    findings.extend(p for p in protected if p.code not in _DOT_CODES)
    return findings


def merge_into_report(
    report: dict[str, Any],
    findings: Sequence[Finding],
    *,
    lang: str,
    warnings: Sequence[str] = (),
) -> dict[str, Any]:
    """Merge findings into a JSON-shaped net_diagnose report (returns a new dict)."""
    out = dict(report)
    out["parse_warnings"] = list(report.get("parse_warnings", [])) + [
        clean(w, max_len=200) for w in warnings
    ]
    out["portal_dns_checks"] = {"enabled": True, "findings": [f.code for f in findings]}
    if not findings:
        return out
    primary = dict(report["primary_cause"])
    secondary = [dict(s) for s in report.get("secondary_causes", [])]
    dicts = [finding_dict(f, lang) for f in findings]
    first = findings[0]
    primary_code = str(primary.get("cause_code"))

    replace = first.status == "fail" and (
        primary_code in {"HEALTHY", "INCONCLUSIVE", "CONNECTIVITY_LIMITED", "DNS_RESOLUTION_FAILED"}
        or (primary_code == "CAPTIVE_PORTAL" and first.code == "CAPTIVE_PORTAL_PROTECTED_DNS")
    )
    if first.status == "warn" and primary_code in {"HEALTHY", "INCONCLUSIVE"}:
        replace = True

    if replace:
        if primary_code not in {"HEALTHY", "INCONCLUSIVE", first.code}:
            secondary.insert(0, primary)
        new_primary = dicts[0]
        rest = dicts[1:]
    else:
        new_primary = primary
        rest = [d for d in dicts if d["cause_code"] != primary_code]
    for d in rest:
        if all(s.get("cause_code") != d["cause_code"] for s in secondary):
            secondary.append(d)

    out["primary_cause"] = new_primary
    out["secondary_causes"] = secondary
    if new_primary.get("status") == "fail" or any(s.get("status") == "fail" for s in secondary):
        out["overall_status"] = "error"
    elif new_primary.get("status") == "warn" or any(s.get("status") == "warn" for s in secondary):
        out["overall_status"] = "warning"
    return out


def exit_code(report: Mapping[str, Any], *, strict: bool) -> int:
    status = report.get("overall_status")
    if status == "error":
        return 1
    if status == "warning" and strict:
        return 1
    return 0


_EXTRA_HEADING = {
    "uk": "Портал входу і захищений DNS",
    "en": "Captive portal and protected DNS",
    "es": "Portal cautivo y DNS protegido",
}
_EXTRA_NONE = {
    "uk": "Ознак порталу входу чи конфлікту захищеного DNS не знайдено.",
    "en": "No sign of a captive portal or a protected DNS conflict was found.",
    "es": "No se encontraron señales de portal cautivo ni de conflicto del DNS protegido.",
}
_EXTRA_STEPS = {
    "uk": "Безпечні наступні кроки",
    "en": "Safe next steps",
    "es": "Próximos pasos seguros",
}


def render_markdown_extra(report: Mapping[str, Any], lang: str) -> str:
    """Extra Markdown section listing the D307 findings and their next steps."""
    info = report.get("portal_dns_checks")
    if not isinstance(info, Mapping):
        return ""
    lang = _lang(lang)
    lines = ["", f"## {_EXTRA_HEADING[lang]}", ""]
    codes = [str(c) for c in info.get("findings", [])]
    if not codes:
        lines.append(f"- {_EXTRA_NONE[lang]}")
    for code in codes:
        text = FINDING_TEXTS.get(code, {}).get(lang)
        if not text:
            continue
        lines.append(f"- **`{code}`**: {text['summary']}")
        lines.append(f"  - {_EXTRA_STEPS[lang]}:")
        for step in text["steps"]:
            lines.append(f"    - {step}")
    lines.append("")
    return "\n".join(lines)


_MD_UI: Mapping[str, Mapping[str, str]] = {
    "uk": {
        "report_title": "Діагностика мережі: чому немає інтернету",
        "overall_status": "Загальний стан",
        "ok": "Мережа працює",
        "warning": "Часткові обмеження або попередження",
        "error": "Виявлено причину відсутності інтернету",
        "primary": "Головна причина",
        "secondary": "Додаткові зауваження",
        "steps": "Безпечні наступні кроки",
        "tree": "Дерево причин",
        "evidence": "Факти зі знімка",
        "warnings": "Попередження парсера",
    },
    "en": {
        "report_title": "Network Diagnostic Report: Why Internet Is Unavailable",
        "overall_status": "Overall status",
        "ok": "Network looks healthy",
        "warning": "Degraded connectivity or warnings",
        "error": "Root cause of internet outage detected",
        "primary": "Primary root cause",
        "secondary": "Additional findings",
        "steps": "Safe next steps",
        "tree": "Cause tree",
        "evidence": "Snapshot evidence",
        "warnings": "Parser warnings",
    },
    "es": {
        "report_title": "Diagnóstico de red: por qué no hay internet",
        "overall_status": "Estado general",
        "ok": "La red parece funcionar bien",
        "warning": "Conectividad degradada o avisos",
        "error": "Se detectó la causa principal sin internet",
        "primary": "Causa principal",
        "secondary": "Hallazgos adicionales",
        "steps": "Próximos pasos seguros",
        "tree": "Árbol de causas",
        "evidence": "Evidencia de la captura",
        "warnings": "Avisos del analizador",
    },
}


def _md(value: Any, max_len: int = 400) -> str:
    text = clean(str(value), max_len=max_len)
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace(chr(96), "'")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _tree_section(base_markdown: str, lang: str) -> list[str]:
    """Copy the cause-tree section of the base Markdown report unchanged."""
    lang = _lang(lang)
    lines = base_markdown.split("\n")
    head = f"## {_MD_UI[lang]['tree']}"
    if head not in lines:
        return []
    start = lines.index(head)
    end = start + 1
    while end < len(lines) and not lines[end].startswith("## "):
        end += 1
    section = lines[start:end]
    while section and section[-1] == "":
        section.pop()
    return section


def render_markdown_merged(report: Mapping[str, Any], base_markdown: str, lang: str) -> str:
    """Markdown report built from a merged report dict (D307 checks enabled)."""
    lang = _lang(lang)
    ui = _MD_UI[lang]
    tick = chr(96)
    status = str(report.get("overall_status"))
    primary = report["primary_cause"]
    lines = [
        f"# {ui['report_title']}",
        "",
        f"**{ui['overall_status']}:** {ui.get(status, ui['warning'])} ({tick}{_md(status)}{tick})",
        "",
        f"## {ui['primary']}",
        "",
        f"- **{tick}{_md(primary['cause_code'])}{tick}** — {_md(primary['summary'])}",
    ]
    if primary.get("evidence"):
        lines.append(f"- **{ui['evidence']}:**")
        for ev in primary["evidence"]:
            lines.append(f"  - {tick}{_md(ev, 220)}{tick}")
    if primary.get("next_steps"):
        lines.extend(["", f"## {ui['steps']}", ""])
        for idx, step in enumerate(primary["next_steps"], start=1):
            lines.append(f"{idx}. {_md(step)}")
    secondary = report.get("secondary_causes", [])
    if secondary:
        lines.extend(["", f"## {ui['secondary']}", ""])
        for sec in secondary:
            lines.append(
                f"- **{tick}{_md(sec['cause_code'])}{tick}** ({_md(sec['title'])}): "
                f"{_md(sec['summary'])}"
            )
    tree = _tree_section(base_markdown, lang)
    if tree:
        lines.append("")
        lines.extend(tree)
    sources_head = {
        "uk": "## Проаналізовані джерела",
        "en": "## Analyzed inputs",
        "es": "## Fuentes analizadas",
    }[lang]
    base_lines = base_markdown.split("\n")
    if sources_head in base_lines:
        start = base_lines.index(sources_head)
        end = start + 1
        while end < len(base_lines) and not base_lines[end].startswith("## "):
            end += 1
        section = base_lines[start:end]
        while section and section[-1] == "":
            section.pop()
        lines.append("")
        lines.extend(section)
    if report.get("parse_warnings"):
        lines.extend(["", f"## {ui['warnings']}", ""])
        for warn in report["parse_warnings"]:
            lines.append(f"- {_md(warn, 300)}")
    lines.append("")
    return "\n".join(lines) + render_markdown_extra(report, lang)
