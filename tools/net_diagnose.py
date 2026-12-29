#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only offline network diagnostic tool from recorded command outputs (D236).

Reads recorded outputs of ``nmcli``, ``resolvectl``, ``ip route``, and system
journal logs (``journalctl``) from local fixture files or a directory, builds a
deterministic cause tree explaining why internet access is unavailable or
degraded, and prints a plain-language Markdown or JSON report in Ukrainian
(``uk``), English (``en``), or Spanish (``es``).

Strictly read-only and offline: never executes system commands, never opens
network sockets, never touches live system configuration, and never requires
root privileges.

Stdlib only, Python 3.11+.
Switched off by default unless ``VILNA_NET_DIAGNOSE=1`` or ``--enable``.

Exit codes:
    0 - report generated with no error findings (and no warnings under --strict)
    1 - report generated with actionable findings (errors, or warnings under --strict)
    2 - usage error, feature flag off, no inputs, or unreadable/invalid/oversized input
"""

from __future__ import annotations

import argparse
import errno
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

try:  # D307: captive portal and protected DNS checks (optional module)
    import net_diagnose_portal as portal_dns
except ImportError:  # pragma: no cover - module not installed
    portal_dns = None  # type: ignore[assignment]

DOMAIN = "vilna-net-diagnose"
ENV_FLAG = "VILNA_NET_DIAGNOSE"
SCHEMA_VERSION = 1

SUPPORTED_LANGS = ("uk", "en", "es")
DEFAULT_LANG = "en"

MAX_FILE_BYTES = 1024 * 1024  # 1 MiB per fixture file
MAX_TOTAL_BYTES = 4 * MAX_FILE_BYTES  # 4 MiB across all inputs
MAX_LINES = 50_000
MAX_LINE_CHARS = 4096
MAX_EVIDENCE_ITEMS = 8
MAX_TREE_DEPTH = 16

DEFAULT_DIR_FILENAMES: Mapping[str, str] = {
    "nmcli": "nmcli.txt",
    "resolvectl": "resolvectl.txt",
    "ip_route": "ip_route.txt",
    "journal": "journal.txt",
}

_BIDI_AND_INVISIBLE_CODEPOINTS = frozenset(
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

_VPN_IFACE_PREFIXES = (
    "wg",
    "tun",
    "tap",
    "ppp",
    "tailscale",
    "mullvad",
    "nordlynx",
    "zt",
    "vpn",
)
_VPN_DEVICE_TYPES = frozenset({"vpn", "wireguard", "tun", "ppp"})

_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_LINK_HEADER_RE = re.compile(r"^Link\s+(\d+)\s+\(([^)]+)\)", re.IGNORECASE)
_NM_DEVICE_TYPES = frozenset(
    {
        "ethernet",
        "wifi",
        "wifi-p2p",
        "wwan",
        "bt",
        "bridge",
        "bond",
        "vlan",
        "tun",
        "tap",
        "vpn",
        "wireguard",
        "loopback",
        "dummy",
        "generic",
    }
)

_JOURNAL_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "rfkill_blocked",
        re.compile(
            r"rf-?kill|soft-?blocked|hard-?blocked|radio killswitch|"
            r"operation not possible due to rf-?kill",
            re.IGNORECASE,
        ),
    ),
    (
        "link_down",
        re.compile(
            r"no-carrier|link is down|carrier-changed.*(?:off|false|down)|"
            r"cable unplugged|eth\d+:\s+link down",
            re.IGNORECASE,
        ),
    ),
    (
        "wifi_auth_failed",
        re.compile(
            r"4-way handshake failed|pre-shared key may be incorrect|wrong_key|"
            r"ctrl-event-assoc-reject|secrets were required, but not provided|"
            r"no secrets were provided|reason=wrong_key|eap.*authentication failed",
            re.IGNORECASE,
        ),
    ),
    (
        "dhcp_failed",
        re.compile(
            r"dhcp[46]?.*(?:timed out|timeout|failed)|ip-config-unavailable|"
            r"no dhcpoffers received|dhcp.*lease.*failed|"
            r"activation.*failed.*ip-config",
            re.IGNORECASE,
        ),
    ),
    (
        "gateway_unreachable",
        re.compile(
            r"network is unreachable|no route to host|neighbor.*failed|"
            r"arp.*(?:timeout|failed)|gateway.*unreachable",
            re.IGNORECASE,
        ),
    ),
    (
        "vpn_failed",
        re.compile(
            r"vpn(?:-connection)?.*failed|wireguard.*handshake did not complete|"
            r"openvpn.*(?:tls error|auth_failed|connection refused)|"
            r"kill-?switch.*(?:active|blocking|dropped)",
            re.IGNORECASE,
        ),
    ),
    (
        "firewall_blocked",
        re.compile(
            r"final_reject|nftables.*(?:drop|reject)|firewalld.*(?:reject|drop)|"
            r"\b(?:drop|reject)\b.*\bdpt=(?:53|80|443|853)\b|"
            r"ufw block",
            re.IGNORECASE,
        ),
    ),
    (
        "proxy_failed",
        re.compile(
            r"proxy.*(?:refused|unreachable|timed out|failed)|proxyerror|"
            r"407 proxy authentication required|cannot connect to proxy",
            re.IGNORECASE,
        ),
    ),
    (
        "captive_portal",
        re.compile(
            r"connectivity:.*portal|captive[ -]?portal|hotspot.*login|"
            r"connectivity check.*redirect",
            re.IGNORECASE,
        ),
    ),
    (
        "dns_failed",
        re.compile(
            r"temporary failure in name resolution|dnssec validation failed|"
            r"using degraded feature set|all servers failed|\bservfail\b|"
            r"dns.*(?:timed out|timeout|refused)|"
            r"tls handshake failed.*dns|systemd-resolved.*(?:failed|error)",
            re.IGNORECASE,
        ),
    ),
    (
        "tls_clock_skew",
        re.compile(
            r"certificate is not yet valid|certificate has expired|"
            r"clock skew|system clock wrong|ssl_error_expired_cert|"
            r"x509:.*certificate.*(?:expired|not yet valid)",
            re.IGNORECASE,
        ),
    ),
)

_ = gettext.translation(DOMAIN, fallback=True).gettext


class InputError(ValueError):
    """Raised when a fixture file or directory cannot be safely read."""


@dataclass(frozen=True)
class NmDevice:
    device: str
    dev_type: str
    state: str
    connection: str


@dataclass
class NmcliData:
    nm_running: bool = True
    general_state: str | None = None
    connectivity: str | None = None
    wifi_hw: str | None = None
    wifi: str | None = None
    wwan_hw: str | None = None
    wwan: str | None = None
    devices: list[NmDevice] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RouteEntry:
    family: str  # "ipv4" | "ipv6"
    destination: str
    gateway: str | None
    device: str | None
    route_type: str  # "unicast" | "blackhole" | "unreachable" | "prohibit"
    src: str | None = None
    metric: int | None = None


@dataclass
class IpRouteData:
    routes: list[RouteEntry] = field(default_factory=list)
    default_v4: list[RouteEntry] = field(default_factory=list)
    default_v6: list[RouteEntry] = field(default_factory=list)
    blocked_defaults: list[RouteEntry] = field(default_factory=list)
    has_apipa_only: bool = False
    has_vpn_default: bool = False
    parse_warnings: list[str] = field(default_factory=list)


@dataclass
class ResolvectlLink:
    index: str
    name: str
    scopes: list[str] = field(default_factory=list)
    current_dns: str | None = None
    dns_servers: list[str] = field(default_factory=list)
    dns_domains: list[str] = field(default_factory=list)
    dns_over_tls: str | None = None
    dnssec: str | None = None


@dataclass
class ResolvectlData:
    resolved_running: bool = True
    global_dns_servers: list[str] = field(default_factory=list)
    fallback_dns_servers: list[str] = field(default_factory=list)
    global_dns_over_tls: str | None = None
    global_dnssec: str | None = None
    links: list[ResolvectlLink] = field(default_factory=list)
    query_errors: list[str] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)


@dataclass
class JournalData:
    signals: dict[str, list[str]] = field(default_factory=dict)
    total_lines: int = 0
    non_empty_lines: int = 0
    parse_warnings: list[str] = field(default_factory=list)


@dataclass
class CauseNode:
    node_id: str
    status: str  # "ok" | "warn" | "fail" | "skipped" | "unknown"
    cause_code: str
    title: str
    summary: str
    evidence: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    children: list[CauseNode] = field(default_factory=list)

    def to_dict(self, *, depth: int = 0) -> dict[str, Any]:
        if depth > MAX_TREE_DEPTH:
            raise InputError(_("Cause tree exceeded maximum nesting depth"))
        return {
            "id": self.node_id,
            "status": self.status,
            "cause_code": self.cause_code,
            "title": self.title,
            "summary": self.summary,
            "evidence": list(self.evidence),
            "next_steps": list(self.next_steps),
            "children": [c.to_dict(depth=depth + 1) for c in self.children],
        }


@dataclass
class NetDiagnoseReport:
    schema_version: int
    lang: str
    sources: dict[str, bool]
    overall_status: str  # "ok" | "warning" | "error"
    primary_cause: dict[str, Any]
    secondary_causes: list[dict[str, Any]]
    cause_tree: CauseNode
    parse_warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "lang": self.lang,
            "sources": dict(self.sources),
            "overall_status": self.overall_status,
            "primary_cause": dict(self.primary_cause),
            "secondary_causes": [dict(item) for item in self.secondary_causes],
            "cause_tree": self.cause_tree.to_dict(),
            "parse_warnings": list(self.parse_warnings),
        }


# ---------------------------------------------------------------------------
# Built-in localized text catalog (uk / en / es)
# ---------------------------------------------------------------------------

_UI_STRINGS: Mapping[str, Mapping[str, str]] = {
    "uk": {
        "report_title": "Діагностика мережі: чому немає інтернету",
        "overall_status": "Загальний стан",
        "status_ok": "Мережа працює",
        "status_warning": "Часткові обмеження або попередження",
        "status_error": "Виявлено причину відсутності інтернету",
        "sources_heading": "Проаналізовані джерела",
        "primary_heading": "Головна причина",
        "secondary_heading": "Додаткові зауваження",
        "steps_heading": "Безпечні наступні кроки",
        "tree_heading": "Дерево причин",
        "evidence_label": "Факти зі знімка",
        "warnings_heading": "Попередження парсера",
        "yes": "так",
        "no": "ні",
        "source_nmcli": "nmcli",
        "source_resolvectl": "resolvectl",
        "source_ip_route": "ip route",
        "source_journal": "журнал (journalctl)",
    },
    "en": {
        "report_title": "Network Diagnostic Report: Why Internet Is Unavailable",
        "overall_status": "Overall status",
        "status_ok": "Network looks healthy",
        "status_warning": "Degraded connectivity or warnings",
        "status_error": "Root cause of internet outage detected",
        "sources_heading": "Analyzed inputs",
        "primary_heading": "Primary root cause",
        "secondary_heading": "Additional findings",
        "steps_heading": "Safe next steps",
        "tree_heading": "Cause tree",
        "evidence_label": "Snapshot evidence",
        "warnings_heading": "Parser warnings",
        "yes": "yes",
        "no": "no",
        "source_nmcli": "nmcli",
        "source_resolvectl": "resolvectl",
        "source_ip_route": "ip route",
        "source_journal": "journal (journalctl)",
    },
    "es": {
        "report_title": "Diagnóstico de red: por qué no hay internet",
        "overall_status": "Estado general",
        "status_ok": "La red parece funcionar bien",
        "status_warning": "Conectividad degradada o avisos",
        "status_error": "Se detectó la causa principal sin internet",
        "sources_heading": "Fuentes analizadas",
        "primary_heading": "Causa principal",
        "secondary_heading": "Hallazgos adicionales",
        "steps_heading": "Próximos pasos seguros",
        "tree_heading": "Árbol de causas",
        "evidence_label": "Evidencia de la captura",
        "warnings_heading": "Avisos del analizador",
        "yes": "sí",
        "no": "no",
        "source_nmcli": "nmcli",
        "source_resolvectl": "resolvectl",
        "source_ip_route": "ip route",
        "source_journal": "registro (journalctl)",
    },
}

_NODE_TITLES: Mapping[str, Mapping[str, str]] = {
    "root": {
        "uk": "Доступ до інтернету",
        "en": "Internet connectivity",
        "es": "Conectividad a internet",
    },
    "network_manager": {
        "uk": "Служба керування мережею (NetworkManager)",
        "en": "Network service (NetworkManager)",
        "es": "Servicio de red (NetworkManager)",
    },
    "physical_link": {
        "uk": "Фізичний рівень і радіомодуль (Wi-Fi / Ethernet)",
        "en": "Physical link and radio (Wi-Fi / Ethernet)",
        "es": "Enlace físico y radio (Wi-Fi / Ethernet)",
    },
    "wifi_auth": {
        "uk": "Автентифікація Wi-Fi",
        "en": "Wi-Fi authentication",
        "es": "Autenticación Wi-Fi",
    },
    "ip_dhcp": {
        "uk": "Отримання IP-адреси (DHCP)",
        "en": "IP address assignment (DHCP)",
        "es": "Asignación de dirección IP (DHCP)",
    },
    "routing_gateway": {
        "uk": "Маршрутизація і шлюз за замовчуванням",
        "en": "Routing and default gateway",
        "es": "Enrutamiento y puerta de enlace",
    },
    "vpn_firewall_proxy": {
        "uk": "VPN, брандмауер і проксі",
        "en": "VPN, firewall, and proxy",
        "es": "VPN, cortafuegos y proxy",
    },
    "captive_portal": {
        "uk": "Портал входу (Captive Portal)",
        "en": "Captive portal",
        "es": "Portal cautivo",
    },
    "dns_resolution": {
        "uk": "Розв’язання імен (DNS)",
        "en": "Name resolution (DNS)",
        "es": "Resolución de nombres (DNS)",
    },
    "tls_clock": {
        "uk": "Системний годинник і сертифікати TLS",
        "en": "System clock and TLS certificates",
        "es": "Reloj del sistema y certificados TLS",
    },
}

_CAUSE_CATALOG: Mapping[str, Mapping[str, dict[str, Any]]] = {
    "HEALTHY": {
        "uk": {
            "summary": "У наданих знімках не виявлено збоїв мережі, маршрутизації чи DNS.",
            "steps": [
                "Якщо не відкривається лише один сайт, перевірте, чи працює інший сайт.",
                "Перевірте налаштування проксі або розширень у самому браузері.",
            ],
        },
        "en": {
            "summary": "No network, routing, or DNS failures were found in the provided snapshots.",
            "steps": [
                "If only one website fails to load, test whether another site opens normally.",
                "Check browser-specific proxy settings or extensions.",
            ],
        },
        "es": {
            "summary": "No se encontraron fallos de red, rutas ni DNS en las capturas.",
            "steps": [
                "Si solo falla un sitio web, prueba abrir otro sitio diferente.",
                "Revisa la configuración de proxy o las extensiones del navegador.",
            ],
        },
    },
    "INCONCLUSIVE": {
        "uk": {
            "summary": "У наданих файлах недостатньо даних, щоб однозначно визначити причину.",
            "steps": [
                "Збережіть вивід команд: nmcli general status, nmcli device status, "
                "ip route, resolvectl status і останні рядки journalctl -u NetworkManager.",
                "Повторіть діагностику з повнішим набором знімків.",
            ],
        },
        "en": {
            "summary": "The provided snapshots do not contain enough signals to pinpoint a cause.",
            "steps": [
                "Capture outputs of: nmcli general status, nmcli device status, ip route, "
                "resolvectl status, and recent journalctl -u NetworkManager logs.",
                "Re-run the diagnostic with the fuller snapshot set.",
            ],
        },
        "es": {
            "summary": "Las capturas no contienen datos suficientes para determinar una causa.",
            "steps": [
                "Guarda la salida de: nmcli general status, nmcli device status, ip route, "
                "resolvectl status y registros recientes de journalctl -u NetworkManager.",
                "Vuelve a ejecutar el diagnóstico con esas capturas.",
            ],
        },
    },
    "NM_NOT_RUNNING": {
        "uk": {
            "summary": "Служба NetworkManager не запущена, тому система не керує підключеннями.",
            "steps": [
                "Перевірте стан служби: systemctl status NetworkManager.",
                (
                    "Запустіть службу в налаштуваннях або командою sudo "
                    "systemctl start NetworkManager."
                ),
            ],
        },
        "en": {
            "summary": "NetworkManager is not running, so network connections are not managed.",
            "steps": [
                "Check service status: systemctl status NetworkManager.",
                "Start the service via system settings or sudo systemctl start NetworkManager.",
            ],
        },
        "es": {
            "summary": "El servicio NetworkManager no está en ejecución y no gestiona la red.",
            "steps": [
                "Comprueba el estado: systemctl status NetworkManager.",
                "Inicia el servicio desde ajustes o con sudo systemctl start NetworkManager.",
            ],
        },
    },
    "NM_ASLEEP": {
        "uk": {
            "summary": "Мережу глобально вимкнено (стан NetworkManager: asleep).",
            "steps": [
                "Увімкніть мережу в меню системи або командою: nmcli networking on.",
                "Перевірте, чи не ввімкнено режим польоту (Airplane Mode).",
            ],
        },
        "en": {
            "summary": "Networking is globally turned off (NetworkManager state: asleep).",
            "steps": [
                "Turn networking back on in system settings or run: nmcli networking on.",
                "Verify that Airplane Mode is disabled.",
            ],
        },
        "es": {
            "summary": "La red está desactivada globalmente (estado de NetworkManager: asleep).",
            "steps": [
                "Activa la red en el menú del sistema o ejecuta: nmcli networking on.",
                "Comprueba que el Modo avión esté desactivado.",
            ],
        },
    },
    "RFKILL_BLOCKED": {
        "uk": {
            "summary": (
                "Бездротовий модуль заблоковано апаратним або програмним перемикачем (rfkill)."
            ),
            "steps": [
                "Перевірте фізичний перемикач Wi-Fi або клавішу режиму польоту на ноутбуці.",
                (
                    "Перевірте стан блокування командою rfkill list і за "
                    "потреби вимкніть режим польоту."
                ),
            ],
        },
        "en": {
            "summary": "Wireless radio is blocked by a hardware or software kill switch (rfkill).",
            "steps": [
                "Check the physical Wi-Fi switch or airplane-mode key on the laptop.",
                "Inspect block state with rfkill list and disable Airplane Mode if active.",
            ],
        },
        "es": {
            "summary": (
                "La radio inalámbrica está bloqueada por interruptor físico o lógico (rfkill)."
            ),
            "steps": [
                "Revisa el interruptor físico de Wi-Fi o la tecla de Modo avión del portátil.",
                "Consulta rfkill list y desactiva el Modo avión si está activo.",
            ],
        },
    },
    "WIFI_RADIO_DISABLED": {
        "uk": {
            "summary": "Wi-Fi вимкнено в налаштуваннях або апаратно недоступний.",
            "steps": [
                "Увімкніть Wi-Fi в налаштуваннях системи або командою: nmcli radio wifi on.",
                "Якщо Wi-Fi-HW має стан disabled/missing, перевірте апаратний перемикач чи BIOS.",
            ],
        },
        "en": {
            "summary": "Wi-Fi radio is turned off in settings or disabled in hardware.",
            "steps": [
                "Turn Wi-Fi on in system settings or run: nmcli radio wifi on.",
                "If WIFI-HW is disabled or missing, check the hardware switch or firmware/BIOS.",
            ],
        },
        "es": {
            "summary": "El Wi-Fi está apagado en los ajustes o deshabilitado por hardware.",
            "steps": [
                "Activa el Wi-Fi en los ajustes del sistema o ejecuta: nmcli radio wifi on.",
                (
                    "Si WIFI-HW figura como disabled o missing, revisa el "
                    "interruptor físico o la BIOS."
                ),
            ],
        },
    },
    "ETHERNET_NO_CARRIER": {
        "uk": {
            "summary": "Немає фізичного сигналу на мережевому кабелі (Ethernet відключено).",
            "steps": [
                "Перевірте, чи щільно вставлено кабель Ethernet у комп’ютер і роутер.",
                "Спробуйте інший порт на роутері або інший кабель; перевірте живлення роутера.",
            ],
        },
        "en": {
            "summary": "No physical carrier detected on Ethernet (cable unplugged or link down).",
            "steps": [
                "Check that the Ethernet cable is firmly plugged into both the PC and router.",
                "Try another router port or cable and verify the router is powered on.",
            ],
        },
        "es": {
            "summary": (
                "No hay señal física en el cable Ethernet (cable desconectado o enlace caído)."
            ),
            "steps": [
                "Comprueba que el cable Ethernet esté bien conectado al equipo y al router.",
                (
                    "Prueba otro puerto del router u otro cable y verifica "
                    "que el router tenga corriente."
                ),
            ],
        },
    },
    "NO_ACTIVE_INTERFACE": {
        "uk": {
            "summary": "Жоден мережевий інтерфейс (Wi-Fi чи Ethernet) не підключений до мережі.",
            "steps": [
                "Виберіть мережу Wi-Fi у меню системи або підключіть кабель Ethernet.",
                "Перевірте доступні пристрої командою: nmcli device status.",
            ],
        },
        "en": {
            "summary": "No network interface (Wi-Fi or Ethernet) is currently connected.",
            "steps": [
                "Select a Wi-Fi network in system settings or plug in an Ethernet cable.",
                "Inspect available interfaces with: nmcli device status.",
            ],
        },
        "es": {
            "summary": "Ninguna interfaz de red (Wi-Fi o Ethernet) está conectada actualmente.",
            "steps": [
                "Elige una red Wi-Fi en los ajustes del sistema o conecta un cable Ethernet.",
                "Revisa las interfaces disponibles con: nmcli device status.",
            ],
        },
    },
    "WIFI_AUTH_FAILED": {
        "uk": {
            "summary": (
                "Не вдалося пройти автентифікацію Wi-Fi (імовірно неправильний пароль або ключ)."
            ),
            "steps": [
                (
                    "Забудьте мережу Wi-Fi у налаштуваннях і підключіться "
                    "повторно, уважно ввівши пароль."
                ),
                "Перевірте тип захисту роутера (WPA2/WPA3) і чи не змінювався пароль мережі.",
            ],
        },
        "en": {
            "summary": "Wi-Fi authentication failed (likely wrong password or rejected handshake).",
            "steps": [
                "Forget the Wi-Fi network in settings and reconnect, re-entering the password.",
                "Check the router security mode (WPA2/WPA3) and verify the network password.",
            ],
        },
        "es": {
            "summary": "Falló la autenticación Wi-Fi (contraseña incorrecta o clave rechazada).",
            "steps": [
                (
                    "Olvida la red Wi-Fi en ajustes y vuelve a conectarte "
                    "escribiendo bien la contraseña."
                ),
                "Comprueba el tipo de seguridad del router (WPA2/WPA3) y confirma la contraseña.",
            ],
        },
    },
    "DHCP_FAILED": {
        "uk": {
            "summary": (
                "Комп’ютер підключився до мережі, але роутер не видав IP-адресу (збій DHCP)."
            ),
            "steps": [
                "Перезавантажте роутер або точку доступу та повторіть підключення.",
                "Перевірте, чи увімкнено DHCP-сервер на роутері і чи не вичерпано пул адрес.",
            ],
        },
        "en": {
            "summary": "Link is up, but the router did not assign an IP address (DHCP failure).",
            "steps": [
                "Restart the router or access point and reconnect.",
                "Check that the router DHCP server is enabled and has free addresses.",
            ],
        },
        "es": {
            "summary": "Hay enlace, pero el router no asignó una dirección IP (fallo de DHCP).",
            "steps": [
                "Reinicia el router o punto de acceso y vuelve a conectarte.",
                "Comprueba que el servidor DHCP del router esté activo y tenga direcciones libres.",
            ],
        },
    },
    "LINK_LOCAL_ONLY": {
        "uk": {
            "summary": "Отримано лише локальну адресу 169.254.x.x (APIPA) без маршруту в інтернет.",
            "steps": [
                "Відключіть і знову підключіть мережу, щоб повторно запросити IP через DHCP.",
                "Перевірте роутер: зазвичай 169.254.x.x означає, що DHCP-сервер не відповів.",
            ],
        },
        "en": {
            "summary": (
                "Only a link-local 169.254.x.x (APIPA) address is present, with no internet route."
            ),
            "steps": [
                "Disconnect and reconnect to request a fresh DHCP lease.",
                "Check the router: 169.254.x.x usually means the DHCP server did not respond.",
            ],
        },
        "es": {
            "summary": "Solo hay una dirección local 169.254.x.x (APIPA) sin salida a internet.",
            "steps": [
                "Desconecta y vuelve a conectar la red para solicitar una nueva IP por DHCP.",
                "Revisa el router: 169.254.x.x suele indicar que el servidor DHCP no respondió.",
            ],
        },
    },
    "KILLSWITCH_ROUTE": {
        "uk": {
            "summary": (
                "Маршрут за замовчуванням заблоковано (blackhole/unreachable/prohibit), "
                "часто через VPN kill-switch."
            ),
            "steps": [
                "Перевірте клієнт VPN: вимкніть режим kill-switch або відновіть підключення VPN.",
                "Огляньте таблицю маршрутів командою: ip route show.",
            ],
        },
        "en": {
            "summary": (
                "Default route is blocked (blackhole/unreachable/prohibit), "
                "often by a VPN kill-switch."
            ),
            "steps": [
                "Check your VPN client: reconnect the VPN or temporarily disable its kill-switch.",
                "Inspect the routing table with: ip route show.",
            ],
        },
        "es": {
            "summary": (
                "La ruta predeterminada está bloqueada (blackhole/unreachable/prohibit), "
                "a menudo por un kill-switch de VPN."
            ),
            "steps": [
                "Revisa tu cliente VPN: reconecta la VPN o desactiva temporalmente su kill-switch.",
                "Inspecciona la tabla de rutas con: ip route show.",
            ],
        },
    },
    "NO_DEFAULT_ROUTE": {
        "uk": {
            "summary": (
                "У таблиці маршрутизації немає маршруту за замовчуванням "
                "(default gateway) в інтернет."
            ),
            "steps": [
                (
                    "Перевірте налаштування профілю мережі: чи не ввімкнено "
                    "«Лише для локальної мережі»."
                ),
                (
                    "Перепідключіться до мережі або перезавантажте роутер, "
                    "щоб отримати шлюз через DHCP."
                ),
            ],
        },
        "en": {
            "summary": "No default route (default gateway) exists in the routing table.",
            "steps": [
                "Check the connection profile: ensure local-network-only routing is off.",
                "Reconnect to the network or restart the router so DHCP provides a gateway.",
            ],
        },
        "es": {
            "summary": "No existe una ruta predeterminada (puerta de enlace) en la tabla de rutas.",
            "steps": [
                (
                    "Revisa el perfil de red: asegúrate de que no esté "
                    "limitado solo a recursos locales."
                ),
                "Reconecta la red o reinicia el router para que DHCP entregue la puerta de enlace.",
            ],
        },
    },
    "GATEWAY_UNREACHABLE": {
        "uk": {
            "summary": "Шлюз (роутер) недосяжний із цього комп’ютера.",
            "steps": [
                "Перевірте, чи увімкнений роутер і чи працюють інші пристрої в цій самій мережі.",
                "Перепідключіться до мережі або перевірте статичну IP/маску підмережі.",
            ],
        },
        "en": {
            "summary": "The default gateway (router) is unreachable from this computer.",
            "steps": [
                (
                    "Check whether the router is powered on and whether other "
                    "devices work on this network."
                ),
                "Reconnect or verify manual static IP / subnet mask settings if configured.",
            ],
        },
        "es": {
            "summary": "La puerta de enlace (router) no es accesible desde este equipo.",
            "steps": [
                "Comprueba si el router está encendido y si otros dispositivos tienen conexión.",
                "Reconecta o revisa la IP estática y máscara de subred si se configuraron a mano.",
            ],
        },
    },
    "VPN_TUNNEL_FAILED": {
        "uk": {
            "summary": (
                "Тунель VPN не встановив з’єднання або обірвався, блокуючи вихід в інтернет."
            ),
            "steps": [
                "Тимчасово вимкніть VPN і перевірте, чи з’явився звичайний доступ до інтернету.",
                (
                    "Якщо без VPN інтернет працює, перевірте ключі, облікові "
                    "дані або інший сервер VPN."
                ),
            ],
        },
        "en": {
            "summary": "The VPN tunnel failed to connect or stalled, blocking internet traffic.",
            "steps": [
                "Temporarily disconnect the VPN and check whether direct internet access works.",
                (
                    "If internet works without VPN, verify VPN keys, "
                    "credentials, or try another server."
                ),
            ],
        },
        "es": {
            "summary": (
                "El túnel VPN falló al conectar o se bloqueó, impidiendo el tráfico a internet."
            ),
            "steps": [
                "Desconecta temporalmente la VPN y comprueba si hay acceso directo a internet.",
                "Si funciona sin VPN, revisa las credenciales, claves o prueba otro servidor VPN.",
            ],
        },
    },
    "FIREWALL_BLOCKING": {
        "uk": {
            "summary": "Локальний брандмауер відхиляє вихідний мережевий трафік (DNS/HTTP/HTTPS).",
            "steps": [
                (
                    "Перевірте активну зону та правила брандмауера "
                    "(наприклад, firewall-cmd --list-all)."
                ),
                "Переконайтеся, що не додано обмежувальне правило для портів 53, 80 або 443.",
            ],
        },
        "en": {
            "summary": (
                "The local firewall is rejecting or dropping outbound traffic (DNS/HTTP/HTTPS)."
            ),
            "steps": [
                (
                    "Inspect the active firewall zone and rules (for "
                    "example, firewall-cmd --list-all)."
                ),
                "Verify no outbound rule is blocking ports 53, 80, or 443.",
            ],
        },
        "es": {
            "summary": "El cortafuegos local está bloqueando tráfico saliente (DNS/HTTP/HTTPS).",
            "steps": [
                (
                    "Revisa la zona activa y reglas del cortafuegos (por "
                    "ejemplo, firewall-cmd --list-all)."
                ),
                "Confirma que ninguna regla bloquee los puertos salientes 53, 80 o 443.",
            ],
        },
    },
    "PROXY_ERROR": {
        "uk": {
            "summary": "Налаштований проксі-сервер недоступний або вимагає автентифікацію.",
            "steps": [
                "Перевірте налаштування проксі в системі (Налаштування -> Мережа -> Проксі).",
                "Якщо проксі більше не потрібен, вимкніть його або оновіть логін/пароль.",
            ],
        },
        "en": {
            "summary": "The configured proxy server is unreachable or requires authentication.",
            "steps": [
                (
                    "Check system proxy settings (Settings -> Network -> "
                    "Proxy) and environment variables."
                ),
                "Disable the proxy if it is no longer needed, or update its credentials.",
            ],
        },
        "es": {
            "summary": "El servidor proxy configurado no responde o requiere autenticación.",
            "steps": [
                "Revisa el proxy del sistema (Ajustes -> Red -> Proxy) y las variables de entorno.",
                "Desactiva el proxy si ya no hace falta o actualiza sus credenciales.",
            ],
        },
    },
    "CAPTIVE_PORTAL": {
        "uk": {
            "summary": (
                "Мережа перехоплює трафік на сторінку входу (Captive "
                "Portal — готель, кафе, аеропорт)."
            ),
            "steps": [
                "Відкрийте браузер і завершіть вхід на сторінці порталу мережі.",
                (
                    "Якщо сторінка входу не відкривається, тимчасово вимкніть "
                    "VPN або суворий DNS-over-TLS."
                ),
            ],
        },
        "en": {
            "summary": "The network is redirecting traffic to a sign-in page (Captive Portal).",
            "steps": [
                "Open a web browser and complete the network sign-in / terms page.",
                "If the sign-in page fails to load, temporarily pause VPN or strict DNS-over-TLS.",
            ],
        },
        "es": {
            "summary": (
                "La red redirige el tráfico a una página de inicio de sesión (Portal cautivo)."
            ),
            "steps": [
                "Abre el navegador y completa el inicio de sesión o aceptación de condiciones.",
                (
                    "Si la página no carga, pausa temporalmente la VPN o el "
                    "modo estricto DNS-over-TLS."
                ),
            ],
        },
    },
    "RESOLVED_NOT_RUNNING": {
        "uk": {
            "summary": (
                "Служба розв’язання імен systemd-resolved не працює, тому "
                "імена сайтів не відкриваються."
            ),
            "steps": [
                "Перевірте стан служби: systemctl status systemd-resolved.",
                "Перезапустіть службу або перевірте /etc/resolv.conf.",
            ],
        },
        "en": {
            "summary": (
                "systemd-resolved is not running, so domain names cannot "
                "be resolved to IP addresses."
            ),
            "steps": [
                "Check service status: systemctl status systemd-resolved.",
                "Restart the service or inspect /etc/resolv.conf.",
            ],
        },
        "es": {
            "summary": "systemd-resolved no está activo y los nombres de dominio no se resuelven.",
            "steps": [
                "Comprueba el estado del servicio: systemctl status systemd-resolved.",
                "Reinicia el servicio o revisa /etc/resolv.conf.",
            ],
        },
    },
    "NO_DNS_SERVERS": {
        "uk": {
            "summary": (
                "У системі не налаштовано жодного DNS-сервера: маршрут є, "
                "але імена сайтів не розв’язуються."
            ),
            "steps": [
                (
                    "Перевірте, чи отримує з’єднання DNS автоматично від "
                    "роутера, або задайте DNS вручну."
                ),
                "Перепідключіться до мережі й перевірте resolvectl status.",
            ],
        },
        "en": {
            "summary": (
                "No DNS servers are configured: IP routing exists, but domain names cannot resolve."
            ),
            "steps": [
                (
                    "Check that automatic DNS is enabled in the connection "
                    "profile, or set a DNS server."
                ),
                "Reconnect to the network and verify with resolvectl status.",
            ],
        },
        "es": {
            "summary": (
                "No hay servidores DNS configurados: hay ruta IP, pero no se resuelven dominios."
            ),
            "steps": [
                (
                    "Comprueba que el DNS automático esté activado en el perfil "
                    "de red o configura uno manual."
                ),
                "Vuelve a conectar la red y verifica con resolvectl status.",
            ],
        },
    },
    "DNS_RESOLUTION_FAILED": {
        "uk": {
            "summary": (
                "DNS-сервери не відповідають або відхиляють запити "
                "(таймаут, SERVFAIL, DNSSEC чи DoT)."
            ),
            "steps": [
                (
                    "Перевірте налаштування DNS у профілі мережі; за потреби "
                    "спробуйте інший DNS-сервер."
                ),
                (
                    "Якщо увімкнено суворий DNS-over-TLS або DNSSEC, перевірте, "
                    "чи мережа не блокує порт 853."
                ),
            ],
        },
        "en": {
            "summary": (
                "DNS servers are failing or timing out (timeout, SERVFAIL, DNSSEC, or DoT error)."
            ),
            "steps": [
                (
                    "Check DNS settings in your network profile and try a "
                    "different DNS server if needed."
                ),
                (
                    "If strict DNS-over-TLS or DNSSEC is enabled, check "
                    "whether the network blocks port 853."
                ),
            ],
        },
        "es": {
            "summary": (
                "Los servidores DNS fallan o agotan el tiempo (timeout, SERVFAIL, DNSSEC o DoT)."
            ),
            "steps": [
                (
                    "Revisa los servidores DNS en el perfil de red y prueba "
                    "otro servidor si es necesario."
                ),
                (
                    "Si usas DNS-over-TLS estricto o DNSSEC, comprueba si la "
                    "red bloquea el puerto 853."
                ),
            ],
        },
    },
    "TLS_CLOCK_SKEW": {
        "uk": {
            "summary": (
                "Системний годинник збитий, через що сайти HTTPS не "
                "проходять перевірку сертифікатів TLS."
            ),
            "steps": [
                (
                    "Перевірте дату й час у налаштуваннях системи та "
                    "увімкніть синхронізацію часу (NTP)."
                ),
                "Після виправлення дати оновіть сторінку в браузері.",
            ],
        },
        "en": {
            "summary": "System clock skew is causing HTTPS/TLS certificate validation to fail.",
            "steps": [
                (
                    "Check date and time in system settings and enable "
                    "automatic time synchronization (NTP)."
                ),
                "Reload the page in the browser once the clock is corrected.",
            ],
        },
        "es": {
            "summary": (
                "El reloj del sistema está desajustado y hace fallar los certificados HTTPS/TLS."
            ),
            "steps": [
                (
                    "Revisa la fecha y hora en los ajustes del sistema y "
                    "activa la sincronización (NTP)."
                ),
                "Recarga la página en el navegador tras corregir la hora.",
            ],
        },
    },
    "CONNECTIVITY_LIMITED": {
        "uk": {
            "summary": (
                "Локальна мережа працює, але NetworkManager повідомляє "
                "про обмежений вихід в інтернет "
                "(роутер без доступу до WAN або збій у провайдера)."
            ),
            "steps": [
                "Перевірте індикатор WAN/Internet на роутері та чи є інтернет на інших пристроях.",
                (
                    "Якщо інтернету немає на всіх пристроях, перезавантажте "
                    "роутер або зверніться до провайдера."
                ),
            ],
        },
        "en": {
            "summary": (
                "Local network is connected, but NetworkManager reports "
                "limited/no upstream internet "
                "(router WAN or ISP outage)."
            ),
            "steps": [
                (
                    "Check the WAN/Internet light on the router and test "
                    "whether other devices have internet."
                ),
                "If all devices are affected, restart the router or contact your ISP.",
            ],
        },
        "es": {
            "summary": (
                "La red local está conectada, pero NetworkManager indica "
                "acceso limitado o sin salida "
                "a internet (WAN del router o proveedor)."
            ),
            "steps": [
                (
                    "Revisa la luz WAN/Internet del router y comprueba si otros "
                    "dispositivos tienen internet."
                ),
                "Si afecta a todos los equipos, reinicia el router o contacta con tu proveedor.",
            ],
        },
    },
    "OK_LAYER": {
        "uk": {"summary": "Ознак несправності на цьому рівні не виявлено.", "steps": []},
        "en": {"summary": "No issues detected at this layer.", "steps": []},
        "es": {"summary": "No se detectaron problemas en esta capa.", "steps": []},
    },
    "SKIPPED_DOWNSTREAM": {
        "uk": {
            "summary": "Перевірку пропущено, оскільки збій виявлено на нижчому рівні мережі.",
            "steps": [],
        },
        "en": {
            "summary": "Skipped because a lower network layer already failed.",
            "steps": [],
        },
        "es": {
            "summary": "Omitido porque ya falló una capa inferior de la red.",
            "steps": [],
        },
    },
    "UNKNOWN_LAYER": {
        "uk": {
            "summary": "У наданих знімках немає даних для перевірки цього рівня.",
            "steps": [],
        },
        "en": {
            "summary": "No snapshot data was provided to evaluate this layer.",
            "steps": [],
        },
        "es": {
            "summary": "No se proporcionaron datos en las capturas para evaluar esta capa.",
            "steps": [],
        },
    },
}


# ---------------------------------------------------------------------------
# Sanitization and safe file reading
# ---------------------------------------------------------------------------


def sanitize_text(value: str, *, max_len: int = 256) -> str:
    """Remove control, invisible, and BiDi override characters and clamp length."""
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if code in _BIDI_AND_INVISIBLE_CODEPOINTS:
            continue
        if ch in ("\r", "\n", "\t"):
            out.append(" ")
            continue
        if unicodedata.category(ch).startswith("C"):
            continue
        out.append(ch)
        if len(out) >= max_len:
            break
    return " ".join("".join(out).split())


def md_escape(value: str, *, max_len: int = 256) -> str:
    """Escape characters that could break Markdown tables or inline formatting."""
    clean = sanitize_text(value, max_len=max_len)
    return (
        clean.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("`", "'")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _check_directory_nofollow(path: Path) -> None:
    """Ensure a fixture directory exists, is a real directory, and is not a symlink."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        is_symlink = exc.errno == errno.ELOOP
        if not is_symlink and exc.errno == errno.ENOTDIR:
            try:
                is_symlink = stat.S_ISLNK(os.lstat(path).st_mode)
            except OSError:
                is_symlink = False
        if is_symlink:
            raise InputError(
                _("Refusing to follow symlink directory: %s") % sanitize_text(str(path))
            ) from exc
        raise InputError(
            _("Cannot open directory %s: %s") % (sanitize_text(str(path)), exc.strerror or exc)
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise InputError(_("Not a directory: %s") % sanitize_text(str(path)))
    finally:
        os.close(fd)


def _open_regular_nofollow(path: Path) -> int:
    """Open a regular file without following symlinks or blocking on FIFOs."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(
                _("Refusing to follow symlink: %s") % sanitize_text(str(path))
            ) from exc
        raise InputError(
            _("Cannot open %s: %s") % (sanitize_text(str(path)), exc.strerror or exc)
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(_("Not a regular file: %s") % sanitize_text(str(path)))
        if st.st_size > MAX_FILE_BYTES:
            raise InputError(
                _("File exceeds maximum size (%d bytes): %s")
                % (MAX_FILE_BYTES, sanitize_text(str(path)))
            )
    except Exception:
        os.close(fd)
        raise
    return fd


def read_fixture_text(path: Path, *, budget: list[int]) -> tuple[str, list[str]]:
    """Safely read a UTF-8 fixture file with size, line, and binary checks."""
    fd = _open_regular_nofollow(path)
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE_BYTES:
                raise InputError(
                    _("File exceeds maximum size (%d bytes): %s")
                    % (MAX_FILE_BYTES, sanitize_text(str(path)))
                )
            if budget[0] + total > MAX_TOTAL_BYTES:
                raise InputError(_("Total input size exceeds maximum (%d bytes)") % MAX_TOTAL_BYTES)
            chunks.append(chunk)
    finally:
        os.close(fd)

    budget[0] += total
    raw = b"".join(chunks)
    if b"\x00" in raw:
        raise InputError(
            _("Binary NUL byte detected in text fixture: %s") % sanitize_text(str(path))
        )

    warnings: list[str] = []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        warnings.append(
            _("Replaced invalid UTF-8 bytes in %s") % sanitize_text(path.name, max_len=80)
        )

    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise InputError(
            _("File exceeds maximum line count (%d): %s") % (MAX_LINES, sanitize_text(str(path)))
        )
    clamped_lines: list[str] = []
    truncated_count = 0
    for line in lines:
        if len(line) > MAX_LINE_CHARS:
            clamped_lines.append(line[:MAX_LINE_CHARS])
            truncated_count += 1
        else:
            clamped_lines.append(line)
    if truncated_count:
        warnings.append(
            _("Truncated %d overly long line(s) in %s")
            % (truncated_count, sanitize_text(path.name, max_len=80))
        )
    return "\n".join(clamped_lines), warnings


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------


def parse_nmcli(text: str) -> NmcliData:
    """Parse outputs of nmcli general status / radio / device status."""
    data = NmcliData()
    section: str | None = None

    for raw_line in text.splitlines():
        line = sanitize_text(raw_line, max_len=512)
        if not line or line.startswith("#"):
            continue
        low = line.lower()

        if "networkmanager is not running" in low or "could not contact networkmanager" in low:
            data.nm_running = False
            continue

        # Detect table headers
        if low.startswith("state ") and "connectivity" in low:
            section = "general"
            continue
        if low.startswith("wifi-hw ") and "wifi" in low:
            section = "radio"
            continue
        if low.startswith("device ") and "type" in low and "state" in low:
            section = "device"
            continue

        # Key-value form (e.g. "STATE: ...") or terse nmcli -t device status
        if ":" in line and not line.startswith(" "):
            parts_colon = line.split(":")
            if len(parts_colon) == 2 and parts_colon[0].strip().upper() in {
                "STATE",
                "CONNECTIVITY",
                "WIFI-HW",
                "WIFI",
                "WWAN-HW",
                "WWAN",
            }:
                key = parts_colon[0].strip().upper()
                val = parts_colon[1].strip().lower()
                if key == "STATE":
                    data.general_state = val
                elif key == "CONNECTIVITY":
                    data.connectivity = val
                elif key == "WIFI-HW":
                    data.wifi_hw = val
                elif key == "WIFI":
                    data.wifi = val
                elif key == "WWAN-HW":
                    data.wwan_hw = val
                elif key == "WWAN":
                    data.wwan = val
                continue

            if len(parts_colon) >= 4 and parts_colon[1].strip().lower() in _NM_DEVICE_TYPES:
                dev = parts_colon[0].strip()
                dev_type = parts_colon[1].strip().lower()
                dev_state = parts_colon[2].strip().lower()
                conn = ":".join(parts_colon[3:]).strip()
                data.devices.append(NmDevice(dev, dev_type, dev_state, conn))
                continue

        if section == "general":
            m = re.match(
                r"^(connected \([^)]+\)|connected|connecting|disconnected|asleep|unknown)\s+"
                r"(full|limited|portal|none|unknown)"
                r"(?:\s+(enabled|disabled|missing)\s+(enabled|disabled)"
                r"(?:\s+(enabled|disabled|missing)\s+(enabled|disabled))?)?",
                line,
                re.IGNORECASE,
            )
            if m:
                data.general_state = m.group(1).lower()
                data.connectivity = m.group(2).lower()
                if m.group(3):
                    data.wifi_hw = m.group(3).lower()
                if m.group(4):
                    data.wifi = m.group(4).lower()
                if m.group(5):
                    data.wwan_hw = m.group(5).lower()
                if m.group(6):
                    data.wwan = m.group(6).lower()
                section = None
                continue

        if section == "radio":
            tokens = low.split()
            if len(tokens) >= 2 and tokens[0] in {"enabled", "disabled", "missing"}:
                data.wifi_hw = tokens[0]
                data.wifi = tokens[1]
                if len(tokens) >= 4:
                    data.wwan_hw = tokens[2]
                    data.wwan = tokens[3]
                section = None
                continue

        if section == "device":
            m_dev = re.match(
                r"^(\S+)\s+(\S+)\s+"
                r"(connected \([^)]+\)|connected|disconnected|unavailable|unmanaged|"
                r"connecting(?: \([^)]+\))?|deactivating|unknown)"
                r"(?:\s+(.*))?$",
                line,
                re.IGNORECASE,
            )
            if m_dev and m_dev.group(2).lower() in _NM_DEVICE_TYPES:
                data.devices.append(
                    NmDevice(
                        device=m_dev.group(1),
                        dev_type=m_dev.group(2).lower(),
                        state=m_dev.group(3).lower(),
                        connection=(m_dev.group(4) or "--").strip(),
                    )
                )
                continue

    return data


def _is_vpn_interface(name: str | None) -> bool:
    if not name:
        return False
    low = name.lower()
    return any(low.startswith(prefix) for prefix in _VPN_IFACE_PREFIXES)


def parse_ip_route(text: str) -> IpRouteData:
    """Parse outputs of ``ip route`` and/or ``ip -6 route``."""
    data = IpRouteData()
    has_non_apipa_v4 = False
    has_apipa_v4 = False

    for raw_line in text.splitlines():
        line = sanitize_text(raw_line, max_len=512)
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        if not tokens:
            continue

        route_type = "unicast"
        idx = 0
        if tokens[0] in {
            "unicast",
            "local",
            "broadcast",
            "multicast",
            "blackhole",
            "unreachable",
            "prohibit",
        }:
            route_type = tokens[0]
            idx = 1
        if idx >= len(tokens):
            continue

        dest = tokens[idx]
        if dest != "default" and "/" not in dest and not _IPV4_RE.match(dest) and ":" not in dest:
            continue

        gateway: str | None = None
        device: str | None = None
        src: str | None = None
        metric: int | None = None

        i = idx + 1
        while i < len(tokens):
            tok = tokens[i]
            if tok == "via" and i + 1 < len(tokens):
                gateway = tokens[i + 1]
                i += 2
            elif tok == "dev" and i + 1 < len(tokens):
                device = tokens[i + 1]
                i += 2
            elif tok == "src" and i + 1 < len(tokens):
                src = tokens[i + 1]
                i += 2
            elif tok == "metric" and i + 1 < len(tokens):
                try:
                    metric = int(tokens[i + 1])
                except ValueError:
                    metric = None
                i += 2
            else:
                i += 1

        family = (
            "ipv6"
            if (":" in dest or (gateway and ":" in gateway) or (src and ":" in src))
            else "ipv4"
        )
        entry = RouteEntry(
            family=family,
            destination=dest,
            gateway=gateway,
            device=device,
            route_type=route_type,
            src=src,
            metric=metric,
        )
        data.routes.append(entry)

        is_default = dest in {"default", "0.0.0.0/0", "::/0", "0.0.0.0/1", "128" ".0.0.0/1"}
        if is_default:
            if route_type in {"blackhole", "unreachable", "prohibit"}:
                data.blocked_defaults.append(entry)
            elif family == "ipv4":
                data.default_v4.append(entry)
            else:
                data.default_v6.append(entry)
            if _is_vpn_interface(device):
                data.has_vpn_default = True

        if family == "ipv4":
            if dest.startswith("169.254.") or (src and src.startswith("169.254.")):
                has_apipa_v4 = True
            elif dest != "127.0.0.0/8" and route_type == "unicast":
                has_non_apipa_v4 = True

    if has_apipa_v4 and not has_non_apipa_v4 and not data.default_v4 and not data.default_v6:
        data.has_apipa_only = True

    return data


def _extract_dns_tokens(value: str) -> list[str]:
    servers: list[str] = []
    for tok in value.split():
        clean = tok.strip(",;")
        if not clean:
            continue
        host_part = clean.split("#", 1)[0].split("%", 1)[0]
        if _IPV4_RE.fullmatch(host_part) or ":" in host_part:
            servers.append(clean)
    return servers


def parse_resolvectl(text: str) -> ResolvectlData:
    """Parse output of ``resolvectl status`` (and optional query error snippets)."""
    data = ResolvectlData()
    current_section: str | None = None
    current_link: ResolvectlLink | None = None
    last_field: str | None = None

    for raw_line in text.splitlines():
        line = sanitize_text(raw_line, max_len=512)
        if not line or line.startswith("#"):
            continue
        low = line.lower()

        if (
            "failed to get global data" in low
            or "systemd-resolved.service is not active" in low
            or "unit systemd-resolved.service not found" in low
            or "could not activate remote peer" in low
        ):
            data.resolved_running = False
            continue

        if any(
            err in low
            for err in (
                "resolve call failed",
                "temporary failure in name resolution",
                "dnssec validation failed",
                "query timed out",
                "servfail",
            )
        ):
            if len(data.query_errors) < MAX_EVIDENCE_ITEMS:
                data.query_errors.append(line)
            continue

        if low == "global":
            current_section = "global"
            current_link = None
            last_field = None
            continue

        m_link = _LINK_HEADER_RE.match(line)
        if m_link:
            current_section = "link"
            current_link = ResolvectlLink(index=m_link.group(1), name=m_link.group(2).strip())
            data.links.append(current_link)
            last_field = None
            continue

        if ":" in line:
            key, val = line.split(":", 1)
            key_norm = key.strip().lower()
            val_clean = val.strip()
            last_field = key_norm

            if current_section == "global":
                if key_norm in {"dns servers", "current dns server"}:
                    data.global_dns_servers.extend(_extract_dns_tokens(val_clean))
                elif key_norm == "fallback dns servers":
                    data.fallback_dns_servers.extend(_extract_dns_tokens(val_clean))
                elif key_norm == "protocols":
                    if (
                        "+dnsovertls" in val_clean.lower()
                        and "opportunistic" not in val_clean.lower()
                    ):
                        data.global_dns_over_tls = "yes"
                    if "+dnssec" in val_clean.lower():
                        data.global_dnssec = "yes"
                elif key_norm in {"dns over tls", "dnsovertls"}:
                    data.global_dns_over_tls = val_clean.lower()
                elif key_norm == "dnssec":
                    data.global_dnssec = val_clean.lower()
            elif current_section == "link" and current_link is not None:
                if key_norm == "current scopes":
                    current_link.scopes = [s.strip() for s in val_clean.split() if s.strip()]
                elif key_norm == "current dns server":
                    servers = _extract_dns_tokens(val_clean)
                    if servers:
                        current_link.current_dns = servers[0]
                        if servers[0] not in current_link.dns_servers:
                            current_link.dns_servers.append(servers[0])
                elif key_norm == "dns servers":
                    for srv in _extract_dns_tokens(val_clean):
                        if srv not in current_link.dns_servers:
                            current_link.dns_servers.append(srv)
                elif key_norm == "dns domain":
                    current_link.dns_domains.extend(val_clean.split())
                elif key_norm == "protocols":
                    if (
                        "+dnsovertls" in val_clean.lower()
                        and "opportunistic" not in val_clean.lower()
                    ):
                        current_link.dns_over_tls = "yes"
                    if "+dnssec" in val_clean.lower():
                        current_link.dnssec = "yes"
        elif last_field in {"dns servers", "fallback dns servers"}:
            servers = _extract_dns_tokens(line)
            if current_section == "global":
                if last_field == "dns servers":
                    data.global_dns_servers.extend(servers)
                else:
                    data.fallback_dns_servers.extend(servers)
            elif current_section == "link" and current_link is not None:
                for srv in servers:
                    if srv not in current_link.dns_servers:
                        current_link.dns_servers.append(srv)

    return data


def parse_journal(text: str) -> JournalData:
    """Scan journalctl lines for structured network failure signals."""
    data = JournalData()
    lines = text.splitlines()
    data.total_lines = len(lines)

    for raw_line in lines:
        line = sanitize_text(raw_line, max_len=240)
        if not line or line.startswith("#"):
            continue
        data.non_empty_lines += 1
        for signal_name, pattern in _JOURNAL_RULES:
            if pattern.search(line):
                bucket = data.signals.setdefault(signal_name, [])
                if len(bucket) < MAX_EVIDENCE_ITEMS:
                    bucket.append(line)

    return data


# ---------------------------------------------------------------------------
# Cause-tree builder
# ---------------------------------------------------------------------------


def _cause_text(cause_code: str, lang: str) -> tuple[str, list[str]]:
    entry = _CAUSE_CATALOG.get(cause_code, _CAUSE_CATALOG["INCONCLUSIVE"])
    localized = entry.get(lang, entry["en"])
    return str(localized["summary"]), list(localized["steps"])


def _node_title(node_id: str, lang: str) -> str:
    titles = _NODE_TITLES.get(node_id, _NODE_TITLES["root"])
    return titles.get(lang, titles["en"])


def _make_node(
    node_id: str,
    status: str,
    cause_code: str,
    lang: str,
    *,
    evidence: Sequence[str] = (),
    children: Sequence[CauseNode] = (),
) -> CauseNode:
    summary, steps = _cause_text(cause_code, lang)
    return CauseNode(
        node_id=node_id,
        status=status,
        cause_code=cause_code,
        title=_node_title(node_id, lang),
        summary=summary,
        evidence=[sanitize_text(e, max_len=220) for e in evidence[:MAX_EVIDENCE_ITEMS]],
        next_steps=steps,
        children=list(children),
    )


def _has_real_dns(resolv: ResolvectlData) -> tuple[bool, list[str]]:
    """Return whether at least one non-loopback DNS server is configured."""
    servers: list[str] = []
    for srv in resolv.global_dns_servers:
        if srv not in servers:
            servers.append(srv)
    for link in resolv.links:
        if link.name == "lo":
            continue
        for srv in link.dns_servers:
            if srv not in servers:
                servers.append(srv)
    non_loopback = [s for s in servers if not s.startswith("127.") and not s.startswith("::1")]
    return bool(non_loopback), non_loopback


def build_report(
    *,
    nmcli: NmcliData | None,
    resolvectl: ResolvectlData | None,
    ip_route: IpRouteData | None,
    journal: JournalData | None,
    lang: str = DEFAULT_LANG,
    parse_warnings: Sequence[str] = (),
) -> NetDiagnoseReport:
    """Build a deterministic cause tree and report from parsed snapshot data."""
    if lang not in SUPPORTED_LANGS:
        raise InputError(_("Unsupported language: %s") % sanitize_text(lang))

    sources = {
        "nmcli": nmcli is not None,
        "resolvectl": resolvectl is not None,
        "ip_route": ip_route is not None,
        "journal": journal is not None,
    }
    all_warnings = list(parse_warnings)
    for parsed in (nmcli, resolvectl, ip_route, journal):
        if parsed is not None:
            all_warnings.extend(parsed.parse_warnings)

    jsig = journal.signals if journal is not None else {}
    lower_layer_failed = False
    failures: list[CauseNode] = []
    warnings_nodes: list[CauseNode] = []

    nmcli_has_data = nmcli is not None and (
        not nmcli.nm_running
        or nmcli.general_state is not None
        or nmcli.connectivity is not None
        or bool(nmcli.devices)
        or nmcli.wifi is not None
        or nmcli.wifi_hw is not None
    )

    # 1. NetworkManager layer
    if not nmcli_has_data or nmcli is None:
        nm_node = _make_node("network_manager", "unknown", "UNKNOWN_LAYER", lang)
    elif not nmcli.nm_running:
        nm_node = _make_node(
            "network_manager",
            "fail",
            "NM_NOT_RUNNING",
            lang,
            evidence=["nmcli: NetworkManager is not running"],
        )
        lower_layer_failed = True
        failures.append(nm_node)
    elif nmcli.general_state == "asleep":
        nm_node = _make_node(
            "network_manager",
            "fail",
            "NM_ASLEEP",
            lang,
            evidence=["nmcli general status: STATE=asleep"],
        )
        lower_layer_failed = True
        failures.append(nm_node)
    else:
        ev = []
        if nmcli.general_state:
            ev.append(f"STATE={nmcli.general_state}")
        if nmcli.connectivity:
            ev.append(f"CONNECTIVITY={nmcli.connectivity}")
        nm_node = _make_node("network_manager", "ok", "OK_LAYER", lang, evidence=ev)

    # 2. Physical link / radio layer
    non_lo_devices = [
        d for d in (nmcli.devices if nmcli else []) if d.dev_type != "loopback" and d.device != "lo"
    ]
    connected_devices = [d for d in non_lo_devices if d.state.startswith("connected")]
    connecting_devices = [d for d in non_lo_devices if d.state.startswith("connecting")]
    wifi_devices = [d for d in non_lo_devices if d.dev_type == "wifi"]
    eth_devices = [d for d in non_lo_devices if d.dev_type == "ethernet"]

    if lower_layer_failed:
        phys_node = _make_node("physical_link", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif "rfkill_blocked" in jsig and not connected_devices:
        phys_node = _make_node(
            "physical_link",
            "fail",
            "RFKILL_BLOCKED",
            lang,
            evidence=jsig["rfkill_blocked"],
        )
        lower_layer_failed = True
        failures.append(phys_node)
    elif (
        nmcli is not None
        and not connected_devices
        and (
            (nmcli.wifi == "disabled" and nmcli.wifi_hw != "missing")
            or nmcli.wifi_hw == "disabled"
            or (nmcli.wifi_hw == "missing" and not eth_devices)
        )
        and (bool(wifi_devices) or not eth_devices)
    ):
        ev = [f"WIFI-HW={nmcli.wifi_hw or 'unknown'}", f"WIFI={nmcli.wifi or 'unknown'}"]
        if "rfkill_blocked" in jsig:
            ev.extend(jsig["rfkill_blocked"][:2])
        phys_node = _make_node("physical_link", "fail", "WIFI_RADIO_DISABLED", lang, evidence=ev)
        lower_layer_failed = True
        failures.append(phys_node)
    elif (
        not connected_devices
        and not connecting_devices
        and (
            (
                eth_devices
                and all(d.state == "unavailable" for d in eth_devices)
                and not wifi_devices
            )
            or ("link_down" in jsig and not wifi_devices)
        )
    ):
        ev = [f"{d.device} ({d.dev_type}): {d.state}" for d in eth_devices]
        ev.extend(jsig.get("link_down", [])[:3])
        phys_node = _make_node("physical_link", "fail", "ETHERNET_NO_CARRIER", lang, evidence=ev)
        lower_layer_failed = True
        failures.append(phys_node)
    elif (
        nmcli is not None
        and not connected_devices
        and not connecting_devices
        and "wifi_auth_failed" not in jsig
        and "dhcp_failed" not in jsig
        and (nmcli.general_state == "disconnected" or bool(non_lo_devices))
    ):
        ev = [f"{d.device} ({d.dev_type}): {d.state}" for d in non_lo_devices]
        if nmcli.general_state:
            ev.insert(0, f"STATE={nmcli.general_state}")
        phys_node = _make_node("physical_link", "fail", "NO_ACTIVE_INTERFACE", lang, evidence=ev)
        lower_layer_failed = True
        failures.append(phys_node)
    elif connected_devices or connecting_devices:
        ev = [
            f"{d.device} ({d.dev_type}): {d.state}"
            for d in (connected_devices or connecting_devices)
        ]
        phys_node = _make_node("physical_link", "ok", "OK_LAYER", lang, evidence=ev)
    elif ip_route is not None and (ip_route.default_v4 or ip_route.default_v6):
        phys_node = _make_node("physical_link", "ok", "OK_LAYER", lang)
    else:
        phys_node = _make_node("physical_link", "unknown", "UNKNOWN_LAYER", lang)

    # 3. Wi-Fi authentication layer
    if lower_layer_failed:
        wifi_auth_node = _make_node("wifi_auth", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif "wifi_auth_failed" in jsig and not connected_devices:
        wifi_auth_node = _make_node(
            "wifi_auth",
            "fail",
            "WIFI_AUTH_FAILED",
            lang,
            evidence=jsig["wifi_auth_failed"],
        )
        lower_layer_failed = True
        failures.append(wifi_auth_node)
    elif connected_devices:
        wifi_auth_node = _make_node("wifi_auth", "ok", "OK_LAYER", lang)
    else:
        wifi_auth_node = _make_node("wifi_auth", "unknown", "UNKNOWN_LAYER", lang)

    # 4. IP / DHCP layer
    if lower_layer_failed:
        ip_dhcp_node = _make_node("ip_dhcp", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif "dhcp_failed" in jsig and (
        not ip_route or (not ip_route.default_v4 and not ip_route.default_v6)
    ):
        ip_dhcp_node = _make_node(
            "ip_dhcp",
            "fail",
            "DHCP_FAILED",
            lang,
            evidence=jsig["dhcp_failed"],
        )
        lower_layer_failed = True
        failures.append(ip_dhcp_node)
    elif ip_route is not None and ip_route.has_apipa_only:
        apipa_ev = [
            f"{r.destination} dev {r.device or '?'} src {r.src or '?'}"
            for r in ip_route.routes
            if r.destination.startswith("169.254.") or (r.src and r.src.startswith("169.254."))
        ]
        ip_dhcp_node = _make_node(
            "ip_dhcp",
            "fail",
            "LINK_LOCAL_ONLY",
            lang,
            evidence=apipa_ev or ["169.254.0.0/16"],
        )
        lower_layer_failed = True
        failures.append(ip_dhcp_node)
    elif ip_route is not None and (ip_route.routes or ip_route.default_v4 or ip_route.default_v6):
        ip_dhcp_node = _make_node("ip_dhcp", "ok", "OK_LAYER", lang)
    else:
        ip_dhcp_node = _make_node("ip_dhcp", "unknown", "UNKNOWN_LAYER", lang)

    # 5. Routing / default gateway layer
    if lower_layer_failed:
        route_node = _make_node("routing_gateway", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif (
        ip_route is not None
        and ip_route.blocked_defaults
        and not (ip_route.default_v4 or ip_route.default_v6)
    ):
        ev = [f"{r.route_type} {r.destination}" for r in ip_route.blocked_defaults]
        route_node = _make_node("routing_gateway", "fail", "KILLSWITCH_ROUTE", lang, evidence=ev)
        lower_layer_failed = True
        failures.append(route_node)
    elif ip_route is not None and not ip_route.default_v4 and not ip_route.default_v6:
        ev = [f"routes parsed: {len(ip_route.routes)} (0 default routes)"]
        route_node = _make_node("routing_gateway", "fail", "NO_DEFAULT_ROUTE", lang, evidence=ev)
        lower_layer_failed = True
        failures.append(route_node)
    elif "gateway_unreachable" in jsig:
        route_node = _make_node(
            "routing_gateway",
            "fail",
            "GATEWAY_UNREACHABLE",
            lang,
            evidence=jsig["gateway_unreachable"],
        )
        lower_layer_failed = True
        failures.append(route_node)
    elif ip_route is not None and (ip_route.default_v4 or ip_route.default_v6):
        ev = [
            f"default via {r.gateway or 'direct'} dev {r.device or '?'}"
            for r in (ip_route.default_v4 + ip_route.default_v6)[:4]
        ]
        route_node = _make_node("routing_gateway", "ok", "OK_LAYER", lang, evidence=ev)
    else:
        route_node = _make_node("routing_gateway", "unknown", "UNKNOWN_LAYER", lang)

    # 6. VPN / Firewall / Proxy layer
    vpn_devices = [
        d for d in non_lo_devices if d.dev_type in _VPN_DEVICE_TYPES or _is_vpn_interface(d.device)
    ]
    if lower_layer_failed:
        vfp_node = _make_node("vpn_firewall_proxy", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif "vpn_failed" in jsig:
        ev = list(jsig["vpn_failed"])
        if vpn_devices:
            ev.append(f"VPN device(s): {', '.join(d.device for d in vpn_devices)}")
        vfp_node = _make_node("vpn_firewall_proxy", "fail", "VPN_TUNNEL_FAILED", lang, evidence=ev)
        failures.append(vfp_node)
    elif "firewall_blocked" in jsig:
        vfp_node = _make_node(
            "vpn_firewall_proxy",
            "fail",
            "FIREWALL_BLOCKING",
            lang,
            evidence=jsig["firewall_blocked"],
        )
        failures.append(vfp_node)
    elif "proxy_failed" in jsig:
        vfp_node = _make_node(
            "vpn_firewall_proxy",
            "fail",
            "PROXY_ERROR",
            lang,
            evidence=jsig["proxy_failed"],
        )
        failures.append(vfp_node)
    elif (
        (journal is not None and journal.non_empty_lines > 0)
        or (ip_route is not None and bool(ip_route.routes))
        or bool(connected_devices)
    ):
        ev = (
            [f"VPN route active: {ip_route.has_vpn_default}"]
            if (ip_route and ip_route.has_vpn_default)
            else []
        )
        vfp_node = _make_node("vpn_firewall_proxy", "ok", "OK_LAYER", lang, evidence=ev)
    else:
        vfp_node = _make_node("vpn_firewall_proxy", "unknown", "UNKNOWN_LAYER", lang)

    # 7. Captive portal layer
    if lower_layer_failed:
        portal_node = _make_node("captive_portal", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif (nmcli is not None and nmcli.connectivity == "portal") or "captive_portal" in jsig:
        ev = []
        if nmcli is not None and nmcli.connectivity == "portal":
            ev.append("nmcli CONNECTIVITY=portal")
        ev.extend(jsig.get("captive_portal", [])[:3])
        portal_node = _make_node("captive_portal", "fail", "CAPTIVE_PORTAL", lang, evidence=ev)
        failures.append(portal_node)
    elif nmcli is not None and nmcli.connectivity is not None:
        portal_node = _make_node(
            "captive_portal",
            "ok",
            "OK_LAYER",
            lang,
            evidence=[f"CONNECTIVITY={nmcli.connectivity}"],
        )
    else:
        portal_node = _make_node("captive_portal", "unknown", "UNKNOWN_LAYER", lang)

    # 8. DNS resolution layer
    if lower_layer_failed:
        dns_node = _make_node("dns_resolution", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif resolvectl is not None and not resolvectl.resolved_running:
        dns_node = _make_node(
            "dns_resolution",
            "fail",
            "RESOLVED_NOT_RUNNING",
            lang,
            evidence=["resolvectl: systemd-resolved is not active"],
        )
        failures.append(dns_node)
    elif resolvectl is not None:
        has_dns, dns_servers = _has_real_dns(resolvectl)
        if not has_dns:
            ev = ["No non-loopback DNS servers in resolvectl status"]
            if resolvectl.query_errors:
                ev.extend(resolvectl.query_errors[:2])
            dns_node = _make_node("dns_resolution", "fail", "NO_DNS_SERVERS", lang, evidence=ev)
            failures.append(dns_node)
        elif "dns_failed" in jsig or resolvectl.query_errors:
            ev = list(resolvectl.query_errors[:3]) + list(jsig.get("dns_failed", [])[:3])
            ev.append(f"Configured DNS: {', '.join(dns_servers[:4])}")
            dns_node = _make_node(
                "dns_resolution", "fail", "DNS_RESOLUTION_FAILED", lang, evidence=ev
            )
            failures.append(dns_node)
        else:
            dns_node = _make_node(
                "dns_resolution",
                "ok",
                "OK_LAYER",
                lang,
                evidence=[f"DNS servers: {', '.join(dns_servers[:4])}"],
            )
    elif "dns_failed" in jsig:
        dns_node = _make_node(
            "dns_resolution",
            "fail",
            "DNS_RESOLUTION_FAILED",
            lang,
            evidence=jsig["dns_failed"],
        )
        failures.append(dns_node)
    else:
        dns_node = _make_node("dns_resolution", "unknown", "UNKNOWN_LAYER", lang)

    # 9. TLS / Clock skew layer
    if lower_layer_failed:
        tls_node = _make_node("tls_clock", "skipped", "SKIPPED_DOWNSTREAM", lang)
    elif "tls_clock_skew" in jsig:
        tls_node = _make_node(
            "tls_clock",
            "fail",
            "TLS_CLOCK_SKEW",
            lang,
            evidence=jsig["tls_clock_skew"],
        )
        failures.append(tls_node)
    elif journal is not None and journal.non_empty_lines > 0:
        tls_node = _make_node("tls_clock", "ok", "OK_LAYER", lang)
    else:
        tls_node = _make_node("tls_clock", "unknown", "UNKNOWN_LAYER", lang)

    # Limited upstream connectivity check (when lower layers & DNS did not explain it)
    if (
        not failures
        and nmcli is not None
        and nmcli.connectivity in {"limited", "none"}
        and nmcli.general_state not in {"disconnected", "asleep"}
    ):
        limited_node = _make_node(
            "routing_gateway",
            "fail",
            "CONNECTIVITY_LIMITED",
            lang,
            evidence=[
                f"STATE={nmcli.general_state or 'unknown'}",
                f"CONNECTIVITY={nmcli.connectivity}",
            ],
        )
        route_node = limited_node
        failures.append(limited_node)

    # Assemble hierarchical cause tree
    app_children = [vfp_node, portal_node, dns_node, tls_node]
    route_node.children = app_children
    ip_dhcp_node.children = [route_node]
    wifi_auth_node.children = [ip_dhcp_node]
    phys_node.children = [wifi_auth_node]
    nm_node.children = [phys_node]

    has_any_signal = any(
        node.status in {"ok", "fail", "warn"}
        for node in (
            nm_node,
            phys_node,
            wifi_auth_node,
            ip_dhcp_node,
            route_node,
            vfp_node,
            portal_node,
            dns_node,
            tls_node,
        )
    )

    if failures:
        primary = failures[0]
        secondary = failures[1:] + warnings_nodes
        overall_status = "error"
        root_status = "fail"
        root_code = primary.cause_code
    elif not has_any_signal:
        primary = _make_node("root", "warn", "INCONCLUSIVE", lang)
        secondary = warnings_nodes
        overall_status = "warning"
        root_status = "warn"
        root_code = "INCONCLUSIVE"
    else:
        primary = _make_node("root", "ok", "HEALTHY", lang)
        secondary = warnings_nodes
        overall_status = "ok"
        root_status = "ok"
        root_code = "HEALTHY"

    root_node = _make_node(
        "root",
        root_status,
        root_code,
        lang,
        evidence=primary.evidence,
        children=[nm_node],
    )

    primary_dict = {
        "cause_code": primary.cause_code,
        "layer": primary.node_id,
        "status": primary.status,
        "title": primary.title,
        "summary": primary.summary,
        "evidence": list(primary.evidence),
        "next_steps": list(primary.next_steps),
    }
    secondary_dicts = [
        {
            "cause_code": node.cause_code,
            "layer": node.node_id,
            "status": node.status,
            "title": node.title,
            "summary": node.summary,
            "evidence": list(node.evidence),
            "next_steps": list(node.next_steps),
        }
        for node in secondary
    ]

    return NetDiagnoseReport(
        schema_version=SCHEMA_VERSION,
        lang=lang,
        sources=sources,
        overall_status=overall_status,
        primary_cause=primary_dict,
        secondary_causes=secondary_dicts,
        cause_tree=root_node,
        parse_warnings=all_warnings,
    )


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

_STATUS_BADGE: Mapping[str, str] = {
    "ok": "[OK]",
    "warn": "[WARN]",
    "fail": "[FAIL]",
    "skipped": "[SKIP]",
    "unknown": "[?]",
}


def _render_tree_lines(node: CauseNode, lines: list[str], *, depth: int = 0) -> None:
    if depth > MAX_TREE_DEPTH:
        raise InputError(_("Cause tree exceeded maximum nesting depth"))
    indent = "  " * depth
    badge = _STATUS_BADGE.get(node.status, "[?]")
    lines.append(
        f"{indent}- {badge} **{md_escape(node.title)}** (`{md_escape(node.cause_code)}`): "
        f"{md_escape(node.summary, max_len=400)}"
    )
    for item in node.evidence[:4]:
        lines.append(f"{indent}  - `{md_escape(item, max_len=200)}`")
    for child in node.children:
        _render_tree_lines(child, lines, depth=depth + 1)


def render_markdown(report: NetDiagnoseReport) -> str:
    """Render a NetDiagnoseReport as sanitized Markdown."""
    ui = _UI_STRINGS.get(report.lang, _UI_STRINGS["en"])
    status_key = {
        "ok": "status_ok",
        "warning": "status_warning",
        "error": "status_error",
    }.get(report.overall_status, "status_warning")

    lines: list[str] = [
        f"# {md_escape(ui['report_title'])}",
        "",
        f"**{md_escape(ui['overall_status'])}:** {md_escape(ui[status_key])} "
        f"(`{md_escape(report.overall_status)}`)",
        "",
        f"## {md_escape(ui['primary_heading'])}",
        "",
        f"- **`{md_escape(report.primary_cause['cause_code'])}`** — "
        f"{md_escape(report.primary_cause['summary'], max_len=400)}",
    ]

    if report.primary_cause["evidence"]:
        lines.append(f"- **{md_escape(ui['evidence_label'])}:**")
        for ev in report.primary_cause["evidence"]:
            lines.append(f"  - `{md_escape(ev, max_len=220)}`")

    if report.primary_cause["next_steps"]:
        lines.extend(["", f"## {md_escape(ui['steps_heading'])}", ""])
        for idx, step in enumerate(report.primary_cause["next_steps"], start=1):
            lines.append(f"{idx}. {md_escape(step, max_len=400)}")

    if report.secondary_causes:
        lines.extend(["", f"## {md_escape(ui['secondary_heading'])}", ""])
        for sec in report.secondary_causes:
            lines.append(
                f"- **`{md_escape(sec['cause_code'])}`** ({md_escape(sec['title'])}): "
                f"{md_escape(sec['summary'], max_len=400)}"
            )

    lines.extend(["", f"## {md_escape(ui['tree_heading'])}", ""])
    _render_tree_lines(report.cause_tree, lines)

    lines.extend(["", f"## {md_escape(ui['sources_heading'])}", ""])
    for key in ("nmcli", "resolvectl", "ip_route", "journal"):
        label = ui[f"source_{key}"]
        present = ui["yes"] if report.sources.get(key) else ui["no"]
        lines.append(f"- {md_escape(label)}: {md_escape(present)}")

    if report.parse_warnings:
        lines.extend(["", f"## {md_escape(ui['warnings_heading'])}", ""])
        for warn in report.parse_warnings:
            lines.append(f"- {md_escape(warn, max_len=300)}")

    lines.append("")
    return "\n".join(lines)


def render_json(report: NetDiagnoseReport) -> str:
    """Render a NetDiagnoseReport as formatted UTF-8 JSON."""
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="net_diagnose.py",
        description=_(
            "Read-only offline network diagnostic tool from nmcli, resolvectl, "
            "ip route, and journal fixtures (D236)."
        ),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("Enable execution without setting %s=1.") % ENV_FLAG,
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help=_(
            "Directory containing standard fixture files "
            "(nmcli.txt, resolvectl.txt, ip_route.txt, journal.txt)."
        ),
    )
    parser.add_argument("--nmcli", type=Path, default=None, help=_("Path to nmcli output file."))
    parser.add_argument(
        "--resolvectl", type=Path, default=None, help=_("Path to resolvectl output file.")
    )
    parser.add_argument(
        "--ip-route", type=Path, default=None, help=_("Path to ip route output file.")
    )
    parser.add_argument(
        "--journal", type=Path, default=None, help=_("Path to journalctl output file.")
    )
    parser.add_argument(
        "--lang",
        choices=SUPPORTED_LANGS,
        default=DEFAULT_LANG,
        help=_("Output language for human-readable cause tree (uk, en, es)."),
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        dest="output_format",
        help=_("Report format (default: markdown)."),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=_("Shortcut for --format json."),
    )
    parser.add_argument(
        "--portal-dns-checks",
        action="store_true",
        help=_(
            "D307: also recognise captive portals and protected DNS conflicts "
            "from portal_dns.txt (or set VILNA_NET_DIAGNOSE_PORTAL=1)."
        ),
    )
    parser.add_argument(
        "--portal-dns",
        type=Path,
        default=None,
        help=_("D307: path to a recorded portal_dns.txt snapshot."),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=_(
            "Return exit code 1 on warnings (such as inconclusive snapshots) as well as errors."
        ),
    )
    return parser


def _is_enabled(args: argparse.Namespace) -> bool:
    return bool(args.enable) or os.environ.get(ENV_FLAG) == "1"


def _resolve_input_paths(args: argparse.Namespace) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    if args.dir is not None:
        _check_directory_nofollow(args.dir)
        for key, filename in DEFAULT_DIR_FILENAMES.items():
            candidate = args.dir / filename
            try:
                os.lstat(candidate)
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise InputError(
                    _("Cannot inspect %s: %s")
                    % (sanitize_text(str(candidate)), exc.strerror or exc)
                ) from exc
            paths[key] = candidate

    explicit: dict[str, Path | None] = {
        "nmcli": args.nmcli,
        "resolvectl": args.resolvectl,
        "ip_route": args.ip_route,
        "journal": args.journal,
    }
    for key, val in explicit.items():
        if val is not None:
            paths[key] = val

    if not paths:
        raise InputError(
            _(
                "No input fixture files found. Provide --dir or at least one of "
                "--nmcli, --resolvectl, --ip-route, --journal."
            )
        )
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if not _is_enabled(args):
        print(
            _("net_diagnose is disabled by default. Set %s=1 or pass --enable.") % ENV_FLAG,
            file=sys.stderr,
        )
        return 2

    try:
        paths = _resolve_input_paths(args)
        budget = [0]
        warnings: list[str] = []

        nmcli_data: NmcliData | None = None
        resolv_data: ResolvectlData | None = None
        route_data: IpRouteData | None = None
        journal_data: JournalData | None = None

        if "nmcli" in paths:
            txt, w = read_fixture_text(paths["nmcli"], budget=budget)
            warnings.extend(w)
            nmcli_data = parse_nmcli(txt)
        if "resolvectl" in paths:
            txt, w = read_fixture_text(paths["resolvectl"], budget=budget)
            warnings.extend(w)
            resolv_data = parse_resolvectl(txt)
        if "ip_route" in paths:
            txt, w = read_fixture_text(paths["ip_route"], budget=budget)
            warnings.extend(w)
            route_data = parse_ip_route(txt)
        if "journal" in paths:
            txt, w = read_fixture_text(paths["journal"], budget=budget)
            warnings.extend(w)
            journal_data = parse_journal(txt)

        report = build_report(
            nmcli=nmcli_data,
            resolvectl=resolv_data,
            ip_route=route_data,
            journal=journal_data,
            lang=args.lang,
            parse_warnings=warnings,
        )
        merged: dict[str, Any] | None = None
        if _portal_checks_enabled(args):
            if portal_dns is None:
                raise InputError(_("The portal and protected DNS checks are not installed"))
            snap_path = args.portal_dns
            if snap_path is None and args.dir is not None:
                candidate = args.dir / portal_dns.PORTAL_FILENAME
                try:
                    os.lstat(candidate)
                    snap_path = candidate
                except FileNotFoundError:
                    snap_path = None
                except OSError as exc:
                    raise InputError(
                        _("Cannot inspect %s: %s")
                        % (sanitize_text(str(candidate)), exc.strerror or exc)
                    ) from exc
            snap_warnings: list[str] = []
            if snap_path is not None:
                txt, w = read_fixture_text(snap_path, budget=budget)
                snap_warnings.extend(w)
                snap = portal_dns.parse_snapshot(txt)
            else:
                snap = portal_dns.parse_snapshot("")
            snap_warnings.extend(snap.warnings)
            dot_mode = None
            if resolv_data is not None:
                modes = [resolv_data.global_dns_over_tls] + [
                    link.dns_over_tls for link in resolv_data.links
                ]
                if any(m in {"yes", "true", "strict"} for m in modes):
                    dot_mode = "yes"
            findings = portal_dns.analyse(
                snap,
                nm_connectivity=nmcli_data.connectivity if nmcli_data is not None else None,
                resolvectl_dot=dot_mode,
                vpn_default_route=bool(route_data is not None and route_data.has_vpn_default),
                primary_code=str(report.primary_cause["cause_code"]),
            )
            merged = portal_dns.merge_into_report(
                report.to_dict(), findings, lang=args.lang, warnings=snap_warnings
            )
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    fmt = "json" if args.json else args.output_format
    if merged is not None and portal_dns is not None:
        if fmt == "json":
            output = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"
        else:
            output = portal_dns.render_markdown_merged(merged, render_markdown(report), args.lang)
        sys.stdout.write(output)
        return portal_dns.exit_code(merged, strict=args.strict)
    output = render_json(report) if fmt == "json" else render_markdown(report)
    sys.stdout.write(output)

    if report.overall_status == "error":
        return 1
    if report.overall_status == "warning" and args.strict:
        return 1
    return 0


def _portal_checks_enabled(args: argparse.Namespace) -> bool:
    """D307 checks are off unless --portal-dns-checks or VILNA_NET_DIAGNOSE_PORTAL=1."""
    if args.portal_dns_checks:
        return True
    if portal_dns is None:
        return False
    return os.environ.get(portal_dns.PORTAL_ENV) == "1"


if __name__ == "__main__":
    raise SystemExit(main())
