# SPDX-License-Identifier: GPL-3.0-or-later
"""Consistency of the SearXNG templates (D139). No network, no containers."""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / "core-config" / "settings.yml"
LIMITER = ROOT / "core-config" / "limiter.toml"
COMPOSE = ROOT / "compose.yaml"
ENV_EXAMPLE = ROOT / "env.example"
NGINX_HTTP = ROOT / "nginx" / "http-rate-limit.conf"
NGINX_SITE = ROOT / "nginx" / "searxng-site.conf"
UNIT = ROOT / "systemd" / "vilna-searxng.service"
README = ROOT / "README.md"
RUNBOOK = ROOT / "RUNBOOK.md"
COLLECTED = ROOT / "WHAT-IS-COLLECTED.md"
ENV_GITIGNORE = ROOT / ".gitignore"

PLACEHOLDER_HOST = "search.example.invalid"
SECRET_PLACEHOLDER = "replace-on-the-host"
SPDX = "SPDX-License-Identifier: GPL-3.0-or-later"

# Exact names from SearXNG's default settings.yml (master, 2026-12-05).
EXPECTED_ENGINES = (
    "qwant",
    "qwant news",
    "qwant images",
    "qwant videos",
    "mojeek",
    "mojeek images",
    "mojeek news",
    "seznam",
    "swisscows",
    "swisscows images",
    "swisscows videos",
    "swisscows news",
    "marginalia",
    "mwmbl",
    "wikipedia",
    "wikidata",
    "wiktionary",
    "wikinews",
    "wikibooks",
    "wikisource",
    "wikiquote",
    "wikiversity",
    "wikivoyage",
    "wikispecies",
    "wikicommons.images",
    "wikicommons.videos",
    "wikicommons.audio",
    "wikicommons.files",
    "openstreetmap",
    "photon",
    "arxiv",
    "core.ac.uk",
    "europepmc",
    "mdn",
)

FORBIDDEN_ENGINE_FRAGMENTS = (
    "google",
    "bing",
    "duckduckgo",
    "brave",
    "yandex",
    "yahoo",
    "baidu",
    "naver",
    "sogou",
    "startpage",
    "youtube",
    "cloudflareai",
    "exaapi",
    "braveapi",
)

# Public IPv4 that is not loopback, private, link-local, multicast, or
# documentation (TEST-NET, 0.0.0.0/8, 240.0.0.0/4, broadcast).
_PRIVATE_V4 = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "255.255.255.255/32",
    )
)
IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,2}))?\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
ALLOWED_EMAIL_SUFFIXES = (".invalid", ".example", ".test", ".localhost")
ALLOWED_EMAIL_DOMAINS = ("example.org", "example.com", "example.net", "vilnaos.com")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _yaml_scalars(text: str, key: str) -> list[str]:
    """Values of a simple `key: value` line (comments stripped)."""
    found: list[str] = []
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*:\s*(.*?)\s*$")
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        match = pattern.match(line)
        if not match:
            continue
        value = match.group(1).strip().strip("\"'")
        found.append(value)
    return found


def _yaml_block_list(text: str, heading: str) -> list[str]:
    """Items of a dashed list immediately under a heading line."""
    lines = text.splitlines()
    items: list[str] = []
    collecting = False
    heading_indent = 0
    for raw in lines:
        stripped = raw.split("#", 1)[0].rstrip()
        if not stripped:
            if collecting and items:
                # blank line inside a list is tolerated
                continue
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if stripped.endswith(":") and stripped[:-1].strip() == heading:
            collecting = True
            heading_indent = indent
            items = []
            continue
        if collecting:
            if indent <= heading_indent:
                break
            if stripped.lstrip().startswith("- "):
                items.append(stripped.lstrip()[2:].strip().strip("\"'"))
            elif items:
                break
    return items


def _all_template_files() -> list[Path]:
    files = [
        SETTINGS,
        LIMITER,
        COMPOSE,
        ENV_EXAMPLE,
        NGINX_HTTP,
        NGINX_SITE,
        UNIT,
        README,
        RUNBOOK,
        COLLECTED,
        ENV_GITIGNORE,
        Path(__file__),
    ]
    return files


def test_required_files_exist() -> None:
    missing = [str(path) for path in _all_template_files() if not path.is_file()]
    assert missing == []


def test_every_file_has_spdx_header() -> None:
    for path in _all_template_files():
        head = path.read_text(encoding="utf-8")[:4096]
        assert SPDX in head, f"{path.name} is missing {SPDX}"


def test_settings_privacy_and_safety_flags() -> None:
    text = _read(SETTINGS)
    assert _yaml_scalars(text, "debug") == ["false"]
    assert _yaml_scalars(text, "enable_metrics") == ["false"]
    assert _yaml_scalars(text, "open_metrics") == [""]
    assert _yaml_scalars(text, "safe_search") == ["1"]
    assert _yaml_scalars(text, "autocomplete") == [""]
    assert _yaml_scalars(text, "favicon_resolver") == [""]
    assert _yaml_scalars(text, "limiter") == ["true"]
    assert _yaml_scalars(text, "public_instance") == ["false"]
    assert _yaml_scalars(text, "image_proxy") == ["false"]
    assert _yaml_scalars(text, "query_in_title") == ["false"]
    assert _yaml_scalars(text, "secret_key") == [SECRET_PLACEHOLDER]
    assert _yaml_scalars(text, "bind_address") == ["127.0.0.1"]
    assert _yaml_scalars(text, "port") == ["8080"]
    assert _yaml_scalars(text, "method") == ["GET"]
    assert "replace-on-the-host" in text
    assert _yaml_scalars(text, "base_url") == ["false"]
    assert _yaml_scalars(text, "donation_url") == ["false"]
    assert _yaml_scalars(text, "useragent_suffix") == [""]


def test_settings_formats_html_and_json_only() -> None:
    formats = _yaml_block_list(_read(SETTINGS), "formats")
    assert formats == ["html", "json"]


def test_json_not_left_open_in_settings_alone() -> None:
    """JSON is enabled in SearXNG; nginx must still restrict it."""
    site = _read(NGINX_SITE)
    assert "vilna_searxng_block_format" in site
    assert "$arg_format" in site
    assert "json" in site
    assert "return 403" in site


def test_engine_list_matches_and_is_enabled() -> None:
    text = _read(SETTINGS)
    kept = _yaml_block_list(text, "keep_only")
    assert kept == list(EXPECTED_ENGINES)
    # Each kept engine is explicitly enabled.
    enabled: list[str] = []
    current: str | None = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        name = re.match(r"\s*-\s*name:\s*(.+)$", line)
        if name:
            current = name.group(1).strip().strip("\"'")
            continue
        disabled = re.match(r"\s*disabled:\s*(.+)$", line)
        if disabled and current is not None:
            if disabled.group(1).strip() == "false":
                enabled.append(current)
            current = None
    assert enabled == list(EXPECTED_ENGINES)


def test_forbidden_engines_are_not_kept() -> None:
    kept = [name.lower() for name in _yaml_block_list(_read(SETTINGS), "keep_only")]
    for fragment in FORBIDDEN_ENGINE_FRAGMENTS:
        for name in kept:
            assert fragment not in name, f"{name} looks like a forbidden engine"


def test_self_info_plugin_is_off() -> None:
    text = _read(SETTINGS)
    assert "searx.plugins.self_info.SXNGPlugin:" in text
    # The first "active:" after that heading must be false.
    after = text.split("searx.plugins.self_info.SXNGPlugin:", 1)[1]
    match = re.search(r"active:\s*(\w+)", after)
    assert match is not None
    assert match.group(1) == "false"
    assert "searx.plugins.tracker_url_remover.SXNGPlugin:" in text


def test_limiter_trusted_proxy_and_pass_lists() -> None:
    text = _read(LIMITER)
    assert "pass_searxng_org = false" in text
    assert "'127.0.0.0/8'" in text
    assert "'::1'" in text
    assert "link_token = false" in text
    # Documentation ranges may appear only in comments.
    for line in text.splitlines():
        stripped = line.strip()
        if "192.0.2.0/24" in stripped or "2001:db8::/32" in stripped:
            assert stripped.startswith("#"), f"placeholder net is active: {stripped}"
    # Upstream sample comments used a public address of example.org; we do not.
    sample_ip = ".".join(("93", "184", "216", "34"))
    assert sample_ip not in text


def test_compose_binds_locally_and_hides_valkey() -> None:
    text = _read(COMPOSE)
    assert "127.0.0.1:8080:8080" in text
    ports = "\n".join(
        line
        for line in text.splitlines()
        if not line.lstrip().startswith("#")
        and "ports:" not in line
        and "8080" in line
        and "SEARXNG_PORT" not in line
        and "SEARXNG_BIND" not in line
        and "proxy_pass" not in line
    )
    assert "127.0.0.1:8080:8080" in text
    assert "0.0.0.0" not in ports
    assert 'SEARXNG_BIND_ADDRESS: "0.0.0.0"' in text
    assert 'SEARXNG_DEBUG: "false"' in text
    assert 'SEARXNG_LIMITER: "true"' in text
    assert 'GRANIAN_LOG_ACCESS_ENABLED: "false"' in text
    assert "valkey://valkey:6379/0" in text
    assert '--save ""' in text
    assert "--appendonly no" in text
    # The valkey service must not publish a host port.
    valkey = text.split("valkey:", 1)[1]
    # Stop at volumes: top-level if present after the service.
    assert not re.search(r"(?m)^\s+ports:", valkey), "valkey must not publish ports"
    assert "required: false" in text  # .env is optional in the repo tree


def test_nginx_rate_limit_and_no_access_log() -> None:
    http = _read(NGINX_HTTP)
    site = _read(NGINX_SITE)
    assert "limit_req_zone" in http
    assert "zone=vilna_searxng" in http
    assert "limit_req zone=vilna_searxng" in site
    assert "limit_conn vilna_searxng_conn" in site
    # access_log off in every server block, never a path that would log.
    assert site.count("access_log off;") >= 2
    assert not re.search(r"access_log\s+/", site)
    assert "server_tokens off;" in site
    assert "proxy_pass http://127.0.0.1:8080" in site
    assert PLACEHOLDER_HOST in site
    # Do not append client-supplied X-Forwarded-For.
    assert "proxy_set_header X-Forwarded-For   $remote_addr;" in site
    assert "$proxy_add_x_forwarded_for" not in site
    assert "location = /metrics" in site
    assert "location = /stats" in site


def test_nginx_default_denies_untrusted() -> None:
    site = _read(NGINX_SITE)
    assert "default 0;" in site
    assert "if ($vilna_searxng_trusted = 0)" in site
    assert "127.0.0.0/8 1;" in site
    assert "::1" in site


def test_unit_has_hardening_and_placeholder_paths() -> None:
    text = _read(UNIT)
    assert "Description=Vilna SearXNG (compose)" in text
    assert "NoNewPrivileges=yes" in text
    assert "ProtectSystem=strict" in text
    assert "ProtectHome=yes" in text
    assert "PrivateTmp=yes" in text
    assert "WorkingDirectory=/opt/vilna/searxng" in text
    assert "ExecStart=/usr/bin/docker compose up -d --remove-orphans" in text
    assert "ExecStop=/usr/bin/docker compose down" in text
    assert "WantedBy=multi-user.target" in text


def test_runbook_has_update_check_rollback() -> None:
    text = _read(RUNBOOK)
    for heading in ("## Оновлення", "## Перевірка", "## Відкат"):
        assert heading in text
    assert "docker compose" in text
    assert "openssl rand" in text
    # Must not claim a live instance was checked.
    lowered = text.lower()
    assert "перевірено наживо" not in lowered
    assert "verified live" not in lowered


def test_collection_doc_is_honest() -> None:
    text = _read(COLLECTED)
    assert "наживо нічого не підтверджувалось" in text
    assert "перевірити на живому екземплярі" in text.lower() or "перевірити на живому" in text
    # It must not pretend the service was observed running.
    assert "я перевірив живий" not in text.lower()
    assert "live instance was verified" not in text.lower()
    # Queries still go to engines — the honest part.
    assert "рушіїв" in text or "рушії" in text
    assert "Valkey" in text or "valkey" in text
    assert "access_log" in text


def test_gitignore_covers_dotenv_and_keys() -> None:
    text = _read(ENV_GITIGNORE)
    assert ".env" in text
    assert "*.key" in text
    assert "*.pem" in text


def test_env_example_has_no_secret_value() -> None:
    text = _read(ENV_EXAMPLE)
    assert "SEARXNG_SECRET=" in text
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("SEARXNG_SECRET="):
            value = stripped.split("=", 1)[1].strip().strip("\"'")
            assert value == "", f"env.example must not contain a secret, got {value!r}"
    assert PLACEHOLDER_HOST in text


def test_no_public_ip_literals() -> None:
    for path in _all_template_files():
        for lineno, line in enumerate(_read(path).splitlines(), 1):
            for match in IPV4_RE.finditer(line):
                raw = match.group(1)
                suffix = match.group(2)
                try:
                    if suffix is not None:
                        net = ipaddress.ip_network(f"{raw}/{suffix}", strict=False)
                        # A network is ok only if it is entirely inside an allowed range.
                        addr_ok = any(net.subnet_of(allowed) for allowed in _PRIVATE_V4)
                    else:
                        addr = ipaddress.ip_address(raw)
                        addr_ok = any(addr in allowed for allowed in _PRIVATE_V4)
                except ValueError:
                    continue  # not a real IPv4 (e.g. 8080.1.1.1 from a version)
                assert addr_ok, f"{path.name}:{lineno} has a non-documentation public IPv4 {raw}"


def test_emails_are_placeholders() -> None:
    for path in _all_template_files():
        for lineno, line in enumerate(_read(path).splitlines(), 1):
            for match in EMAIL_RE.finditer(line):
                domain = match.group(1).lower()
                ok = domain.endswith(ALLOWED_EMAIL_SUFFIXES) or domain in ALLOWED_EMAIL_DOMAINS
                assert ok, f"{path.name}:{lineno} has a non-placeholder e-mail domain {domain}"


def test_no_committed_dotenv() -> None:
    assert not (ROOT / ".env").exists()


def test_placeholder_host_not_a_real_domain() -> None:
    assert PLACEHOLDER_HOST.endswith(".invalid")
    for path in (NGINX_SITE, RUNBOOK, ENV_EXAMPLE, README):
        assert PLACEHOLDER_HOST in _read(path)


def test_yaml_and_toml_are_well_formed_enough() -> None:
    """A stdlib structural check: no tabs, balanced quotes, UTF-8, no aliases."""
    for path in (SETTINGS, COMPOSE):
        data = path.read_bytes()
        text = data.decode("utf-8")
        assert "\t" not in text, f"{path.name} contains a tab"
        assert "<<" not in text, f"{path.name} uses a YAML merge key"
        for lineno, line in enumerate(text.splitlines(), 1):
            code = line.split("#", 1)[0]
            # Odd number of unescaped quotes is a typo, not a multiline string
            # (these templates do not use YAML multiline scalars).
            if ":" in code or code.strip().startswith("-"):
                stripped = code.strip()
                if stripped.count('"""') or stripped.count("'''"):
                    continue
                # Ignore empty values and lists.
                singles = len(re.findall(r"(?<!\\)'", code.replace("\\'", "")))
                doubles = len(re.findall(r'(?<!\\)"', code.replace('\\"', "")))
                assert singles % 2 == 0, f"{path.name}:{lineno} has unbalanced single quotes"
                assert doubles % 2 == 0, f"{path.name}:{lineno} has unbalanced double quotes"
    limiter = _read(LIMITER)
    assert "\t" not in limiter
    # limiter.toml must load as TOML
    import tomllib

    tomllib.loads(limiter)


def test_compose_and_nginx_agree_on_port() -> None:
    assert "127.0.0.1:8080:8080" in _read(COMPOSE)
    assert "proxy_pass http://127.0.0.1:8080" in _read(NGINX_SITE)
    assert _yaml_scalars(_read(SETTINGS), "port") == ["8080"]


def test_templates_do_not_claim_live_verification() -> None:
    forbidden = (
        "перевірено на живому екземплярі",
        "live instance was verified",
        "я розгорнув",
        "deployed to the vps",
    )
    for path in (README, RUNBOOK, COLLECTED):
        text = _read(path).lower()
        for phrase in forbidden:
            assert phrase not in text, f"{path.name} claims live verification ({phrase})"


def test_testers_site_needs_a_password_and_keeps_queries_out_of_logs() -> None:
    site = _read(ROOT / "vps" / "searxng-testers.caddy")
    assert "search.vilnaos.com {" in site and "respond 401" in site
    assert "import /etc/caddy/searxng-testers" in site
    assert "basicauth" not in site  # bcrypt would let a flood load the only core
    assert "grep -q '^header Authorization" in _read(ROOT / "vps" / "install.sh")
    assert not re.search(r"(?m)^\s*log\b", site)
    assert "header_up -Authorization" in site
    assert "header_up X-Forwarded-For 127.0.0.1" in site
    unit = _read(ROOT / "vps" / "vilna-searxng-testers.service")
    assert "-p 127.0.0.1:8095:8080" in unit and "--memory" in unit
    assert "@sha256:" in unit
    caddyfile = _read(ROOT.parents[1] / "reports" / "deploy" / "Caddyfile")
    assert "delete q" in caddyfile
