#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the Ukrainian and English Markdown model cards for the "AI in Vilna" page.

The card is assembled only from pinned sources in this repository: Gloxi's
config and README, the model pins that ``gloxi/tools/check_model.py`` verifies
(in ``gloxi/src/gloxi/engine.py``), and ADR 0008 and 0033. Facts those sources
do not state are written as ``[уточнити]``. Nothing is invented.

    python3 tools/model_card.py                 # print both languages to stdout
    python3 tools/model_card.py --lang uk
    python3 tools/model_card.py --out DIR       # write ai-in-vilna.uk.md and .en.md
    python3 tools/model_card.py --check         # compare with a file in site/ or docs/, if any

Stdlib only. No network. The only subprocess is ``git ls-files`` (to find a
committed card). Exit codes: 0 success (or --check with a match, or no file
to compare), 1 --check mismatch, 2 usage or a required source cannot be read.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent

UNCLEAR = "[уточнити]"

ENGINE = Path("gloxi/src/gloxi/engine.py")
CONFIG = Path("gloxi/src/gloxi/config.py")
README = Path("gloxi/README.md")
CHECK_MODEL = Path("gloxi/tools/check_model.py")
ADR_0008 = Path("docs/adr/0008-default-local-model.md")
ADR_0033 = Path("docs/adr/0033-gloxi-ai-act-transparency.md")

SOURCE_PATHS = (ENGINE, CONFIG, README, CHECK_MODEL, ADR_0008, ADR_0033)

TITLE_UK = "ШІ у Vilna"
TITLE_EN = "AI in Vilna"

CARD_STEM = "ai-in-vilna"
MARKER_START = "<!-- model-card:start -->"
MARKER_END = "<!-- model-card:end -->"

# Filenames in site/ or docs/ that --check treats as a committed card.
CARD_NAME_RE = re.compile(r"(ai-in-vilna|model.card|model_card|shi-u-vilna)", re.IGNORECASE)

# The English notice wording is not in ADR 0033 (the ADR quotes Ukrainian only).
NOTICE_UK = "Я Gloxi, ШІ-помічник: мої відповіді пише мовна модель, і вони можуть бути хибними"


class CardError(Exception):
    """A required source cannot be used. The message is already ``path: problem``."""


@dataclass(frozen=True)
class ModelPin:
    """One model pin from gloxi.engine, in MODELS order."""

    ident: str  # assignment name, e.g. DEFAULT_MODEL
    name: str
    filename: str
    url: str
    sha256: str
    size: int
    source: str
    licence: str


@dataclass(frozen=True)
class RouterDefaults:
    mode: str | None = None
    cloud_allowed: bool | None = None
    long_message_chars: int | None = None
    mask_cloud: bool | None = None
    local_url: str | None = None
    local_model: str | None = None


@dataclass(frozen=True)
class EngineExtras:
    context_size: str | None = None
    thinking_off: bool | None = None
    listen_localhost: bool | None = None
    download_needs_yes: bool | None = None
    large_model_min_ram: int | None = None
    check_model_imports_models: bool = False


@dataclass(frozen=True)
class PhraseFacts:
    """Facts taken only when the source text still contains the expected phrase."""

    own_cloud_key: bool = False
    cloud_off_until_enabled: bool = False
    nothing_leaves_without_allow: bool = False
    no_cloud_fallback: bool = False
    auto_long_to_cloud: bool = False
    mask_before_cloud: bool = False
    default_is_qwen3_4b: bool = False
    thinking_disabled: bool = False
    context_4096: bool = False
    everyone_gets_qwen3_first: bool = False
    offer_8b_from_16gb_after_speed: bool = False
    offer_8b_if_6_tok_s: bool = False
    offer_14b_gpu_12gb: bool = False
    offer_gemma_from_32gb: bool = False
    download_with_consent: bool = False
    pins_checked_in_ci: bool = False
    adr_0033_proposed: bool = False
    notice_sentence: bool = False
    machine_readable_mark: bool = False
    mark_local_or_cloud: bool = False


@dataclass(frozen=True)
class CardData:
    models: tuple[ModelPin, ...]
    router: RouterDefaults
    engine: EngineExtras
    phrases: PhraseFacts
    sources_ok: tuple[str, ...]


# --- AST helpers ----------------------------------------------------------------


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _literal(node: ast.AST) -> object:
    """A constant expression (numbers, strings, names of N_/_ calls), or None."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _literal(node.operand)
        if isinstance(value, (int, float)):
            return -value
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult, ast.Pow)):
        left, right = _literal(node.left), _literal(node.right)
        if isinstance(node.op, ast.Add):
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                return left + right
            if isinstance(left, str) and isinstance(right, str):
                return left + right
            return None
        if isinstance(node.op, ast.Mult):
            if isinstance(left, str) and isinstance(right, int) and 0 <= right <= 4096:
                return left * right
            if isinstance(left, int) and isinstance(right, str) and 0 <= left <= 4096:
                return left * right
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                return left * right
            return None
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return left**right
        return None
    if isinstance(node, ast.Call) and _name(node.func) in {"N_", "_"} and node.args:
        return _literal(node.args[0])
    return None


def _kwarg_map(call: ast.Call) -> dict[str, object]:
    values: dict[str, object] = {}
    for kw in call.keywords:
        if not kw.arg:
            continue
        values[kw.arg] = _literal(kw.value)
    return values


def _plain(text: str) -> str:
    """Markdown emphasis and ticks removed, for phrase search."""
    return re.sub(r"[`*]+", "", text)


def _has(text: str, *needles: str) -> bool:
    plain = _plain(text)
    return all(needle in text or needle in plain for needle in needles)


# --- readers --------------------------------------------------------------------


def read_text(root: Path, rel: Path) -> str:
    path = root / rel
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise CardError(f"{rel.as_posix()}: not found") from exc
    except OSError as exc:
        raise CardError(f"{rel.as_posix()}: cannot read: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise CardError(f"{rel.as_posix()}: not UTF-8: {exc}") from exc


def parse_python(root: Path, rel: Path) -> ast.Module:
    text = read_text(root, rel)
    try:
        return ast.parse(text)
    except SyntaxError as exc:
        raise CardError(f"{rel.as_posix()}: cannot parse: {exc}") from exc


def _assignments(tree: ast.AST) -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}
    for node in getattr(tree, "body", ()):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                found[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.value is not None:
                found[node.target.id] = node.value
        elif isinstance(node, ast.ClassDef):
            for child, value in _assignments(node).items():
                found[f"{node.name}.{child}"] = value
    return found


def parse_engine(root: Path) -> tuple[tuple[ModelPin, ...], EngineExtras]:
    tree = parse_python(root, ENGINE)
    assigns = _assignments(tree)
    pins_by_name: dict[str, ModelPin] = {}
    for ident, value in assigns.items():
        if not isinstance(value, ast.Call) or _name(value.func) != "ModelFile":
            continue
        fields = _kwarg_map(value)
        name = fields.get("name")
        filename = fields.get("filename")
        size = fields.get("size")
        if not isinstance(name, str) or not isinstance(filename, str):
            continue
        if not isinstance(size, int):
            size = -1
        pins_by_name[ident] = ModelPin(
            ident=ident,
            name=name,
            filename=filename,
            url=fields.get("url") if isinstance(fields.get("url"), str) else "",
            sha256=fields.get("sha256") if isinstance(fields.get("sha256"), str) else "",
            size=size,
            source=fields.get("source") if isinstance(fields.get("source"), str) else "",
            licence=fields.get("licence") if isinstance(fields.get("licence"), str) else "",
        )

    models: list[ModelPin] = []
    models_node = assigns.get("MODELS")
    if isinstance(models_node, ast.Tuple):
        for elt in models_node.elts:
            ident = _name(elt)
            if ident in pins_by_name:
                models.append(pins_by_name[ident])
    if not models:
        # Fall back to assignment order when MODELS is missing or unreadable.
        models = list(pins_by_name.values())
    if not models:
        raise CardError(f"{ENGINE.as_posix()}: no ModelFile pins found")

    context = None
    thinking_off = None
    args_node = assigns.get("SERVER_ARGS")
    if isinstance(args_node, ast.Tuple):
        args = [_literal(elt) for elt in args_node.elts]
        for i, item in enumerate(args):
            if item == "--ctx-size" and i + 1 < len(args) and isinstance(args[i + 1], str):
                context = args[i + 1]
            if item == "--chat-template-kwargs" and i + 1 < len(args):
                raw = args[i + 1]
                if isinstance(raw, str):
                    thinking_off = "enable_thinking" in raw and "false" in raw.lower()

    min_ram = _literal(assigns["LARGE_MODEL_MIN_RAM"]) if "LARGE_MODEL_MIN_RAM" in assigns else None
    if not isinstance(min_ram, int):
        min_ram = None

    text = read_text(root, ENGINE)
    extras = EngineExtras(
        context_size=context,
        thinking_off=thinking_off,
        listen_localhost=_has(text, "listens only on 127.0.0.1"),
        download_needs_yes=_has(text, "Nothing is downloaded without an explicit yes"),
        large_model_min_ram=min_ram,
        check_model_imports_models=False,
    )
    return tuple(models), extras


def parse_config(root: Path) -> RouterDefaults:
    tree = parse_python(root, CONFIG)
    assigns = _assignments(tree)
    local_url = _literal(assigns["DEFAULT_LOCAL_URL"]) if "DEFAULT_LOCAL_URL" in assigns else None
    if not isinstance(local_url, str):
        local_url = None

    mode = cloud_allowed = long_chars = mask_cloud = local_model = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        if node.name == "RouterPolicy":
            fields = _assignments(node)
            mode_v = _literal(fields["mode"]) if "mode" in fields else None
            allow_v = _literal(fields["cloud_allowed"]) if "cloud_allowed" in fields else None
            chars_v = (
                _literal(fields["long_message_chars"]) if "long_message_chars" in fields else None
            )
            mask_v = _literal(fields["mask_cloud"]) if "mask_cloud" in fields else None
            mode = mode_v if isinstance(mode_v, str) else None
            cloud_allowed = allow_v if isinstance(allow_v, bool) else None
            long_chars = chars_v if isinstance(chars_v, int) else None
            mask_cloud = mask_v if isinstance(mask_v, bool) else None
        if node.name == "Settings":
            # load_settings default for [local] model is the string "local".
            pass

    # The built-in local model id lives in load_settings as the default of
    # _get(..., "model", "local").
    src = read_text(root, CONFIG)
    match = re.search(
        r'_get\(\s*env,\s*"GLOXI_LOCAL_MODEL",\s*local,\s*"model",\s*"([^"]+)"\s*\)',
        src,
    )
    if match:
        local_model = match.group(1)

    return RouterDefaults(
        mode=mode,
        cloud_allowed=cloud_allowed,
        long_message_chars=long_chars,
        mask_cloud=mask_cloud,
        local_url=local_url,
        local_model=local_model,
    )


def parse_check_model(root: Path) -> bool:
    text = read_text(root, CHECK_MODEL)
    return _has(text, "from gloxi.engine import MODELS")


def parse_phrases(root: Path) -> PhraseFacts:
    readme = read_text(root, README)
    adr8 = read_text(root, ADR_0008)
    adr33 = read_text(root, ADR_0033)
    return PhraseFacts(
        own_cloud_key=_has(readme, "свій провайдер і свій ключ")
        or _has(readme, "хмара за ключем користувача"),
        cloud_off_until_enabled=_has(readme, "хмара вимкнена, доки користувач її не ввімкне"),
        nothing_leaves_without_allow=_has(readme, "нічого не залишає комп'ютер"),
        no_cloud_fallback=_has(readme, "не переходить у хмару сам"),
        auto_long_to_cloud=_has(readme, "довші") and _has(readme, "у хмару"),
        mask_before_cloud=_has(readme, "маскувати особисті дані перед хмарою")
        or _has(readme, "шлюз приватності"),
        default_is_qwen3_4b=_has(adr8, "Модель за замовчуванням") and _has(adr8, "Qwen3 4B"),
        thinking_disabled=_has(adr8, "вимкненими «роздумами»")
        or _has(adr8, 'вимкненими "роздумами"'),
        context_4096=_has(adr8, "контекст 4096"),
        everyone_gets_qwen3_first=_has(adr8, "Усі комп'ютери спершу отримують")
        and _has(adr8, "Qwen3 4B"),
        offer_8b_from_16gb_after_speed=_has(adr8, "від 16 ГБ") and _has(adr8, "міряє, як швидко"),
        offer_8b_if_6_tok_s=_has(adr8, "≥ 6 ток/с") or _has(adr8, ">= 6 ток/с"),
        offer_14b_gpu_12gb=_has(adr8, "Відеокарта від 12 ГБ") and _has(adr8, "Ministral 3 14B"),
        offer_gemma_from_32gb=_has(adr8, "Від ≈32 ГБ") and _has(adr8, "Gemma 4"),
        download_with_consent=_has(adr8, "лише за згодою"),
        pins_checked_in_ci=_has(adr8, "check_model.py"),
        adr_0033_proposed=_has(adr33, "Стан: Запропоновано"),
        notice_sentence=_has(adr33, NOTICE_UK),
        machine_readable_mark=_has(adr33, "ai_generated")
        or _has(adr33, "машинозчитувана позначка")
        or _has(adr33, "Машинозчитувана позначка"),
        mark_local_or_cloud=_has(adr33, '"local"|"cloud"') or _has(adr33, "local | cloud"),
    )


def gather(root: Path) -> CardData:
    models, extras = parse_engine(root)
    extras = EngineExtras(
        context_size=extras.context_size,
        thinking_off=extras.thinking_off,
        listen_localhost=extras.listen_localhost,
        download_needs_yes=extras.download_needs_yes,
        large_model_min_ram=extras.large_model_min_ram,
        check_model_imports_models=parse_check_model(root),
    )
    # Touch every required source so a missing ADR or README is an error, not a guess.
    for rel in SOURCE_PATHS:
        read_text(root, rel)
    return CardData(
        models=models,
        router=parse_config(root),
        engine=extras,
        phrases=parse_phrases(root),
        sources_ok=tuple(p.as_posix() for p in SOURCE_PATHS),
    )


# --- rendering ------------------------------------------------------------------


def human_size(size: int, lang: str) -> str:
    if size < 0:
        return UNCLEAR
    if size >= 1_000_000_000:
        value = f"{size / 1e9:.1f}"
        if lang == "uk":
            return value.replace(".", ",") + " ГБ"
        return value + " GB"
    value = f"{size / 1e6:.0f}"
    return f"{value} МБ" if lang == "uk" else f"{value} MB"


def format_bytes(size: int) -> str:
    if size < 0:
        return UNCLEAR
    return f"{size:,}".replace(",", " ")


def quantization_of(model: ModelPin) -> str:
    match = re.search(r"\(([^)]+)\)\s*$", model.name)
    if match:
        return match.group(1).strip()
    match = re.search(r"(QAT\s+)?Q[0-9][A-Z0-9_]*", model.filename, re.IGNORECASE)
    if match:
        return match.group(0).replace("_", "_")
    return UNCLEAR


def _or_unclear(value: str | None) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else UNCLEAR


def offer_condition(model: ModelPin, data: CardData, lang: str) -> str:
    """When this model is offered, but only facts the ADR still states."""
    phrases = data.phrases
    name = model.name
    ident = model.ident
    is_default = ident == "DEFAULT_MODEL" or "Qwen3 4B" in name
    is_8b = ident == "LARGE_MODEL" or "Ministral 3 8B" in name
    is_14b = ident == "GPU_MODEL" or "Ministral 3 14B" in name
    is_gemma = ident == "BEST_MODEL" or "Gemma 4" in name

    if is_default:
        if phrases.everyone_gets_qwen3_first or phrases.default_is_qwen3_4b:
            return (
                "Усім комп'ютерам; ставиться першою"
                if lang == "uk"
                else "Every computer; installed first"
            )
        return UNCLEAR
    if is_8b:
        parts_uk: list[str] = []
        parts_en: list[str] = []
        if phrases.offer_8b_from_16gb_after_speed:
            parts_uk.append("Від ≈16 ГБ ОЗП (MemTotal ≥ 14 ГіБ), після тесту швидкості")
            parts_en.append("from about 16 GB of RAM (MemTotal ≥ 14 GiB), after a speed test")
        if phrases.offer_8b_if_6_tok_s:
            parts_uk.append("якщо оцінка ≥ 6 ток/с")
            parts_en.append("if the estimate is ≥ 6 tokens/s")
        if phrases.download_with_consent:
            parts_uk.append("лише за згодою")
            parts_en.append("only with consent")
        parts = parts_uk if lang == "uk" else parts_en
        return "; ".join(parts) if parts else UNCLEAR
    if is_14b:
        parts_uk = []
        parts_en = []
        if phrases.offer_14b_gpu_12gb:
            parts_uk.append("Відеокарта від 12 ГБ і ОЗП від 16 ГБ")
            parts_en.append("a graphics card of 12 GB or more, and at least 16 GB of RAM")
        if phrases.download_with_consent:
            parts_uk.append("лише за згодою")
            parts_en.append("only with consent")
        parts = parts_uk if lang == "uk" else parts_en
        return "; ".join(parts) if parts else UNCLEAR
    if is_gemma:
        parts_uk = []
        parts_en = []
        if phrases.offer_gemma_from_32gb:
            parts_uk.append("Від ≈32 ГБ ОЗП (MemTotal ≥ 28 ГіБ)")
            parts_en.append("from about 32 GB of RAM (MemTotal ≥ 28 GiB)")
        if phrases.download_with_consent:
            parts_uk.append("лише за згодою")
            parts_en.append("only with consent")
        parts = parts_uk if lang == "uk" else parts_en
        return "; ".join(parts) if parts else UNCLEAR
    return UNCLEAR


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_models_table(data: CardData, lang: str) -> list[str]:
    if lang == "uk":
        header = (
            "| Назва | Розмір | Квантування | Ліцензія | Коли пропонується |",
            "| --- | --- | --- | --- | --- |",
        )
    else:
        header = (
            "| Name | Size | Quantization | Licence | When it is offered |",
            "| --- | --- | --- | --- | --- |",
        )
    rows = list(header)
    for model in data.models:
        size = f"{human_size(model.size, lang)} ({format_bytes(model.size)} " + (
            "байт)" if lang == "uk" else "bytes)"
        )
        rows.append(
            "| "
            + " | ".join(
                _md_cell(part)
                for part in (
                    _or_unclear(model.name),
                    size,
                    quantization_of(model),
                    _or_unclear(model.licence),
                    offer_condition(model, data, lang),
                )
            )
            + " |"
        )
    return rows


def render(data: CardData, lang: str) -> str:
    if lang not in ("uk", "en"):
        raise CardError(f"--lang: unknown language {lang!r}")
    phrases = data.phrases
    router = data.router
    engine = data.engine
    lines: list[str] = []

    if lang == "uk":
        lines += [
            f"# {TITLE_UK}",
            "",
            "Цю сторінку збирає `tools/model_card.py` лише з джерел у репозиторії"
            " Vilna OS: налаштувань і README Gloxi, закріплених моделей, які"
            " перевіряє `gloxi/tools/check_model.py`, та ADR 0008 і 0033."
            f" Чого в цих джерелах немає, позначено `{UNCLEAR}`. Нічого не вигадано.",
            "",
            "## Моделі за замовчуванням",
            "",
        ]
    else:
        lines += [
            f"# {TITLE_EN}",
            "",
            "This page is assembled by `tools/model_card.py` only from sources in"
            " the Vilna OS repository: Gloxi's settings and README, the model pins"
            " that `gloxi/tools/check_model.py` verifies, and ADR 0008 and 0033."
            f" Anything those sources do not state is marked `{UNCLEAR}`. Nothing"
            " is invented.",
            "",
            "## Default models",
            "",
        ]
    lines += render_models_table(data, lang)
    lines.append("")

    # Extra pin details that a model card usually carries, still from the pins.
    if lang == "uk":
        lines += ["### Закріплені файли", ""]
    else:
        lines += ["### Pinned files", ""]
    for model in data.models:
        sha = _or_unclear(model.sha256)
        url = _or_unclear(model.url)
        source = _or_unclear(model.source)
        if lang == "uk":
            lines += [
                f"- **{_or_unclear(model.name)}** (`{_or_unclear(model.filename)}`).",
                f"  Джерело: {source}. SHA-256: `{sha}`. Файл: {url}.",
            ]
        else:
            lines += [
                f"- **{_or_unclear(model.name)}** (`{_or_unclear(model.filename)}`).",
                f"  Source: {source}. SHA-256: `{sha}`. File: {url}.",
            ]
    if engine.check_model_imports_models or phrases.pins_checked_in_ci:
        if lang == "uk":
            lines += [
                "",
                "Розмір і SHA-256 закріплено в `gloxi/src/gloxi/engine.py`."
                " CI звіряє їх із тим, що публікує Hugging Face"
                " (`gloxi/tools/check_model.py`).",
            ]
        else:
            lines += [
                "",
                "The size and SHA-256 are pinned in `gloxi/src/gloxi/engine.py`."
                " CI checks them against what Hugging Face publishes"
                " (`gloxi/tools/check_model.py`).",
            ]
    lines.append("")

    # What runs locally.
    if lang == "uk":
        lines += ["## Що працює локально", ""]
        local_bits: list[str] = []
        if engine.listen_localhost or router.local_url:
            url = router.local_url or "http://127.0.0.1:8080/v1"
            if engine.listen_localhost:
                local_bits.append(
                    "Локальна модель відповідає через OpenAI-сумісний сервер"
                    f" (`{url}`); процес моделі слухає лише 127.0.0.1."
                )
            else:
                local_bits.append(f"Локальна модель за замовчуванням очікується на `{url}`.")
        if phrases.everyone_gets_qwen3_first or phrases.default_is_qwen3_4b:
            local_bits.append(
                "Усі комп'ютери спершу отримують Qwen3 4B (Q4_K_M)."
                if phrases.everyone_gets_qwen3_first
                else "Модель за замовчуванням — Qwen3 4B (Q4_K_M)."
            )
        thinking = None
        if engine.thinking_off is True or phrases.thinking_disabled:
            thinking = "«Роздуми» моделі за замовчуванням вимкнено."
        elif engine.thinking_off is False:
            thinking = UNCLEAR
        if thinking:
            if engine.context_size or phrases.context_4096:
                ctx = engine.context_size or "4096"
                thinking = thinking[:-1] + f", контекст {ctx}."
            local_bits.append(thinking)
        if phrases.own_cloud_key or router.cloud_allowed is False:
            local_bits.append("Поки хмару не ввімкнено, розмова лишається на комп'ютері.")
        local_bits.append(
            "Дії Gloxi в системі проходять через шар безпеки Sandro,"
            f" а не безпосередньо: {UNCLEAR} щодо повного переліку локальних"
            " можливостей поза чатом і маршрутизатором, бо ця картка збирається"
            " лише з названих джерел."
        )
        for item in local_bits:
            lines.append(f"- {item}")
    else:
        lines += ["## What runs locally", ""]
        local_bits = []
        if engine.listen_localhost or router.local_url:
            url = router.local_url or "http://127.0.0.1:8080/v1"
            if engine.listen_localhost:
                local_bits.append(
                    "The local model answers through an OpenAI-compatible server"
                    f" (`{url}`); the model process listens only on 127.0.0.1."
                )
            else:
                local_bits.append(f"The local model is expected at `{url}` by default.")
        if phrases.everyone_gets_qwen3_first or phrases.default_is_qwen3_4b:
            local_bits.append(
                "Every computer first receives Qwen3 4B (Q4_K_M)."
                if phrases.everyone_gets_qwen3_first
                else "The default model is Qwen3 4B (Q4_K_M)."
            )
        thinking = None
        if engine.thinking_off is True or phrases.thinking_disabled:
            thinking = "The model's “thinking” mode is off by default."
        elif engine.thinking_off is False:
            thinking = UNCLEAR
        if thinking:
            if engine.context_size or phrases.context_4096:
                ctx = engine.context_size or "4096"
                thinking = thinking[:-1] + f", with a context of {ctx}."
            local_bits.append(thinking)
        if phrases.own_cloud_key or router.cloud_allowed is False:
            local_bits.append(
                "Until the cloud is turned on, the conversation stays on the computer."
            )
        local_bits.append(
            "Gloxi's actions on the system go through the Sandro security layer,"
            f" not directly: {UNCLEAR} for a full list of local capabilities beyond"
            " chat and routing, because this card is assembled only from the named"
            " sources."
        )
        for item in local_bits:
            lines.append(f"- {item}")
    lines.append("")

    # Cloud + consent.
    if lang == "uk":
        lines += ["## Коли запит іде в хмару і за чиєю згодою", ""]
        # There is no Vilna-hosted inference cloud in the named sources.
        lines.append(
            "У названих джерелах немає хмари Vilna (окремого сервісу висновку,"
            f" який надає проєкт). {UNCLEAR}, чи така хмара з'явиться пізніше."
            " Те, що в джерелах названо «хмарою», — це власний провайдер людини"
            " і її ключ, якщо вона їх налаштувала."
            if phrases.own_cloud_key
            else "У названих джерелах немає хмари Vilna (окремого сервісу висновку,"
            f" який надає проєкт). {UNCLEAR}, чи така хмара з'явиться пізніше,"
            f" і {UNCLEAR}, який саме хмарний сервіс мається на увазі, крім"
            " необов'язкового власного провайдера в налаштуваннях."
        )
        lines.append("")
        bullets: list[str] = []
        if router.cloud_allowed is False:
            bullets.append("За замовчуванням хмару вимкнено (`cloud_allowed = false`).")
        elif router.cloud_allowed is True:
            bullets.append(
                f"За замовчуванням хмару ввімкнено — це розходиться з README, тому тут {UNCLEAR}."
            )
        else:
            bullets.append(f"Типове значення `cloud_allowed` — {UNCLEAR}.")
        if phrases.cloud_off_until_enabled:
            bullets.append("Хмара лишається вимкненою, доки людина її не ввімкне.")
        if phrases.nothing_leaves_without_allow:
            bullets.append(
                "Без `cloud_allowed = true` і налаштованого `[cloud]` нічого не залишає комп'ютер."
            )
        if router.mode:
            if phrases.auto_long_to_cloud and router.mode == "auto":
                chars = (
                    str(router.long_message_chars)
                    if router.long_message_chars is not None
                    else UNCLEAR
                )
                bullets.append(
                    f"Режим за замовчуванням — `{router.mode}`: коротші повідомлення"
                    f" йдуть локально, довші за {chars} символів — у хмару, і лише"
                    " коли хмару ввімкнено."
                )
            else:
                bullets.append(f"Режим маршрутизатора за замовчуванням — `{router.mode}`.")
        if phrases.no_cloud_fallback:
            bullets.append(
                "Якщо локальна модель не відповідає, Gloxi сам у хмару не переходить,"
                " а показує помилку."
            )
        if router.mask_cloud is True or phrases.mask_before_cloud:
            bullets.append(
                "Перед хмарою особисті дані маскуються на комп'ютері"
                " (шлюз приватності; `mask_cloud = true` за замовчуванням)."
                if router.mask_cloud is True
                else "Перед хмарою особисті дані маскуються на комп'ютері (шлюз приватності)."
            )
        elif router.mask_cloud is False:
            bullets.append(f"Маскування перед хмарою за замовчуванням вимкнено: {UNCLEAR}.")
        if engine.download_needs_yes or phrases.download_with_consent:
            bullets.append(
                "Файл моделі завантажується лише після явної згоди. Запит називає"
                " модель, розмір, джерело і місце збереження."
                if engine.download_needs_yes
                else "Більші моделі пропонуються лише за згодою."
            )
        for item in bullets:
            lines.append(f"- {item}")
    else:
        lines += ["## When a request goes to the cloud, and whose consent is required", ""]
        lines.append(
            "The named sources do not describe a Vilna cloud (an inference service"
            f" run by the project). {UNCLEAR} whether such a cloud will come later."
            " What the sources call “the cloud” is the person's own provider and"
            " their own key, if they have configured them."
            if phrases.own_cloud_key
            else "The named sources do not describe a Vilna cloud (an inference"
            f" service run by the project). {UNCLEAR} whether such a cloud will"
            f" come later, and {UNCLEAR} which cloud service is meant, beyond an"
            " optional provider in the settings."
        )
        lines.append("")
        bullets = []
        if router.cloud_allowed is False:
            bullets.append("The cloud is off by default (`cloud_allowed = false`).")
        elif router.cloud_allowed is True:
            bullets.append(
                "The cloud is on by default — that conflicts with the README,"
                f" so this is {UNCLEAR}."
            )
        else:
            bullets.append(f"The default of `cloud_allowed` is {UNCLEAR}.")
        if phrases.cloud_off_until_enabled:
            bullets.append("The cloud stays off until the person turns it on.")
        if phrases.nothing_leaves_without_allow:
            bullets.append(
                "Without `cloud_allowed = true` and a configured `[cloud]` block,"
                " nothing leaves the computer."
            )
        if router.mode:
            if phrases.auto_long_to_cloud and router.mode == "auto":
                chars = (
                    str(router.long_message_chars)
                    if router.long_message_chars is not None
                    else UNCLEAR
                )
                bullets.append(
                    f"The default router mode is `{router.mode}`: shorter messages"
                    f" stay local; messages longer than {chars} characters go to"
                    " the cloud, and only once the cloud is turned on."
                )
            else:
                bullets.append(f"The default router mode is `{router.mode}`.")
        if phrases.no_cloud_fallback:
            bullets.append(
                "If the local model does not answer, Gloxi does not fall back to"
                " the cloud on its own; it shows an error."
            )
        if router.mask_cloud is True or phrases.mask_before_cloud:
            bullets.append(
                "Personal data is masked on the computer before it is sent to the"
                " cloud (privacy gateway; `mask_cloud = true` by default)."
                if router.mask_cloud is True
                else "Personal data is masked on the computer before it is sent"
                " to the cloud (privacy gateway)."
            )
        elif router.mask_cloud is False:
            bullets.append(f"Masking before the cloud is off by default: {UNCLEAR}.")
        if engine.download_needs_yes or phrases.download_with_consent:
            bullets.append(
                "A model file is downloaded only after an explicit yes. The"
                " question names the model, the size, where it comes from and"
                " where it will be kept."
                if engine.download_needs_yes
                else "Larger models are offered only with consent."
            )
        for item in bullets:
            lines.append(f"- {item}")
    lines.append("")

    # How to disable Gloxi — the named sources do not describe turning the
    # assistant itself off, only how to leave the cloud off.
    if lang == "uk":
        lines += ["## Як вимкнути Gloxi", ""]
        if router.cloud_allowed is False or phrases.cloud_off_until_enabled:
            lines.append(
                "Хмару за замовчуванням вимкнено. Щоб вона лишалася вимкненою, не"
                " вмикайте її в налаштуваннях і не ставте `cloud_allowed = true`."
            )
            if router.mode:
                lines.append(
                    'Режим `mode = "local"` тримає всі повідомлення на комп\'ютері'
                    " (навіть якщо хмару вже налаштовано)."
                )
            lines.append("")
        lines.append(
            "Як вимкнути самого асистента Gloxi (службу, вікно чи автозапуск)"
            f" у системі Vilna — {UNCLEAR}: у названих джерелах цієї інструкції немає."
        )
    else:
        lines += ["## How to turn Gloxi off", ""]
        if router.cloud_allowed is False or phrases.cloud_off_until_enabled:
            lines.append(
                "The cloud is off by default. To keep it off, do not turn it on"
                " in the settings and do not set `cloud_allowed = true`."
            )
            if router.mode:
                lines.append(
                    'The mode `mode = "local"` keeps every message on the computer'
                    " (even if the cloud has already been configured)."
                )
            lines.append("")
        lines.append(
            "How to turn the Gloxi assistant itself off (the service, the window"
            f" or autostart) in Vilna OS is {UNCLEAR}: the named sources do not"
            " give that instruction."
        )
    lines.append("")

    # Transparency (ADR 0033).
    if lang == "uk":
        lines += ["## Позначка, що це ШІ", ""]
        status = (
            "ADR 0033 має стан «Запропоновано» (26 листопада 2026)."
            if phrases.adr_0033_proposed
            else f"Стан ADR 0033 — {UNCLEAR}."
        )
        lines.append(status)
        lines.append("")
        if phrases.notice_sentence:
            lines.append(
                "За цим рішенням перша відповідь кожної розмови починається реченням:"
                f" «{NOTICE_UK}»."
            )
        else:
            lines.append(f"Текст повідомлення, що Gloxi — ШІ, у ADR 0033: {UNCLEAR}.")
        if phrases.machine_readable_mark:
            where = (
                " з полем `model_location`: `local` або `cloud`"
                if phrases.mark_local_or_cloud
                else ""
            )
            lines.append(f"Відповідь моделі має машинозчитувану позначку (`ai_generated`){where}.")
    else:
        lines += ["## The notice that this is AI", ""]
        status = (
            "ADR 0033 is in the “Proposed” state (26 November 2026)."
            if phrases.adr_0033_proposed
            else f"The status of ADR 0033 is {UNCLEAR}."
        )
        lines.append(status)
        lines.append("")
        if phrases.notice_sentence:
            lines.append(
                "Under that decision, the first reply in each conversation begins"
                f" with a fixed sentence. The ADR states it in Ukrainian: “{NOTICE_UK}”."
                f" The exact English wording is {UNCLEAR}."
            )
        else:
            lines.append(f"The wording of the notice that Gloxi is AI, in ADR 0033, is {UNCLEAR}.")
        if phrases.machine_readable_mark:
            where = (
                " with `model_location` set to `local` or `cloud`"
                if phrases.mark_local_or_cloud
                else ""
            )
            lines.append(
                f"The model's reply carries a machine-readable mark (`ai_generated`){where}."
            )
    lines.append("")

    if lang == "uk":
        lines += ["## Джерела", ""]
    else:
        lines += ["## Sources", ""]
    for path in data.sources_ok:
        lines.append(f"- `{path}`")
    lines.append("")
    return "\n".join(lines)


# --- --check --------------------------------------------------------------------


def normalize(text: str) -> str:
    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(lines).strip() + "\n"


def language_of(path: Path, text: str) -> str | None:
    name = path.name.lower()
    if ".uk." in name or name.endswith(".uk.md") or name.endswith(".uk.html"):
        return "uk"
    if ".en." in name or name.endswith(".en.md") or name.endswith(".en.html"):
        return "en"
    plain = _plain(text)
    has_uk = f"# {TITLE_UK}" in text or f"# {TITLE_UK}" in plain
    has_en = f"# {TITLE_EN}" in text or f"# {TITLE_EN}" in plain
    if has_uk and not has_en:
        return "uk"
    if has_en and not has_uk:
        return "en"
    return None


def excerpt(text: str) -> str:
    """The region between markers, or the whole file."""
    start, end = text.find(MARKER_START), text.find(MARKER_END)
    if start != -1 and end != -1 and end > start:
        return text[start + len(MARKER_START) : end]
    return text


def looks_like_card(path: Path, text: str) -> bool:
    if CARD_NAME_RE.search(path.as_posix()):
        return True
    body = excerpt(text)
    return f"# {TITLE_UK}" in body or f"# {TITLE_EN}" in body


def tracked_site_docs(root: Path) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--", "site/", "docs/"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise CardError(f"git ls-files: cannot list site/ and docs/: {exc}") from exc
    return sorted(p for p in out.split("\0") if p)


def find_committed_cards(root: Path, files: Iterable[str] | None = None) -> list[Path]:
    names = list(files) if files is not None else tracked_site_docs(root)
    found: list[Path] = []
    for rel in names:
        path = Path(rel)
        # Generated site output is not the source to compare with.
        parts = path.parts
        if "public" in parts:
            continue
        if path.suffix.lower() not in {".md", ".html", ".markdown"}:
            continue
        full = root / path
        try:
            text = full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if looks_like_card(path, text):
            found.append(path)
    return found


def compare_cards(root: Path, data: CardData, files: Iterable[str] | None = None) -> list[str]:
    """Problems in ``path: problem`` form. Empty means nothing to report."""
    problems: list[str] = []
    cards = find_committed_cards(root, files)
    expected = {"uk": normalize(render(data, "uk")), "en": normalize(render(data, "en"))}
    for rel in cards:
        full = root / rel
        try:
            raw = full.read_text(encoding="utf-8")
        except OSError as exc:
            problems.append(f"{rel.as_posix()}: cannot read: {exc}")
            continue
        body = normalize(excerpt(raw))
        lang = language_of(rel, raw)
        if lang is None:
            if body == expected["uk"]:
                lang = "uk"
            elif body == expected["en"]:
                lang = "en"
            else:
                problems.append(
                    f"{rel.as_posix()}: cannot tell whether this is the Ukrainian"
                    " or the English model card"
                )
                continue
        if body != expected[lang]:
            problems.append(f"{rel.as_posix()}: generated {lang} model card differs")
    return problems


# --- CLI ------------------------------------------------------------------------


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="model_card.py",
        description=(
            "Build the Ukrainian and English Markdown model cards for the "
            '"AI in Vilna" page from pinned repository sources.'
        ),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="repository root (default: the parent of tools/)",
    )
    parser.add_argument(
        "--lang",
        choices=("uk", "en", "all"),
        default="all",
        help="which language to write (default: both)",
    )
    parser.add_argument(
        "--out",
        metavar="DIR",
        help="directory for ai-in-vilna.uk.md and ai-in-vilna.en.md (default: stdout)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare with a committed card in site/ or docs/, if one is there",
    )
    return parser.parse_args(argv)


def languages_of(arg: str) -> tuple[str, ...]:
    return ("uk", "en") if arg == "all" else (arg,)


def write_cards(data: CardData, langs: Sequence[str], out: Path | None) -> int:
    texts = {lang: render(data, lang) for lang in langs}
    if out is None:
        parts = [texts[lang] for lang in langs]
        sys.stdout.write("\n".join(parts) if len(parts) == 1 else "\n".join(parts))
        return 0
    dest = Path(out)
    try:
        if dest.exists() and dest.is_file() and len(langs) == 1:
            dest.write_text(texts[langs[0]], encoding="utf-8")
            return 0
        dest.mkdir(parents=True, exist_ok=True)
        for lang in langs:
            (dest / f"{CARD_STEM}.{lang}.md").write_text(texts[lang], encoding="utf-8")
    except OSError as exc:
        print(f"{dest}: cannot write: {exc}", file=sys.stderr)
        return 2
    return 0


def run(root: Path, args: argparse.Namespace) -> int:
    try:
        data = gather(root)
    except CardError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.check:
        try:
            problems = compare_cards(root, data)
        except CardError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            print(f"{len(problems)} model card difference(s)", file=sys.stderr)
            return 1
        cards = find_committed_cards(root)
        if not cards:
            print("no committed model card in site/ or docs/")
        else:
            print(
                "ok: " + ", ".join(path.as_posix() for path in cards) + " match the generated card"
            )
        return 0
    langs = languages_of(args.lang)
    out = Path(args.out) if args.out else None
    return write_cards(data, langs, out)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as exit_:
        return 0 if exit_.code == 0 else 2
    root = ROOT if args.root is None else args.root
    return run(root, args)


if __name__ == "__main__":
    sys.exit(main())
