#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/model_card.py (the Ukrainian and English "AI in Vilna" cards).

The tests write a small repository into a temporary folder and read it the way
``main()`` does: the model pins, the router defaults, the README and ADR
phrases, the Markdown for both languages, and that ``--check`` catches a
committed card that has drifted. A separate group runs the tool against this
checkout of Vilna OS.

Run: python3 tools/test_model_card.py
"""

from __future__ import annotations

import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_card as mc  # noqa: E402  (after sys.path.insert above)

UNCLEAR = mc.UNCLEAR

ENGINE = '''\
# SPDX-License-Identifier: GPL-3.0-or-later
"""The local model engine.

- Nothing is downloaded without an explicit yes. The question names the
  model, the size, where it comes from and where it will be kept.
- The server listens only on 127.0.0.1.
"""

from __future__ import annotations

from dataclasses import dataclass

from gloxi.i18n import N_


@dataclass(frozen=True)
class ModelFile:
    name: str
    filename: str
    url: str
    sha256: str
    size: int
    source: str
    licence: str


DEFAULT_MODEL = ModelFile(
    name="Qwen3 4B (Q4_K_M)",
    filename="Qwen3-4B-Q4_K_M.gguf",
    url="https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf",
    sha256="aa" * 32,
    size=2_497_280_256,
    source=N_("Qwen (Alibaba Cloud) on Hugging Face"),
    licence="Apache-2.0",
)

LARGE_MODEL = ModelFile(
    name="Ministral 3 8B (Q4_K_M)",
    filename="Ministral-3-8B-Instruct-2512-Q4_K_M.gguf",
    url=(
        "https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512-GGUF/resolve/main/"
        "Ministral-3-8B-Instruct-2512-Q4_K_M.gguf"
    ),
    sha256="bb" * 32,
    size=5_198_911_904,
    source=N_("Mistral AI on Hugging Face"),
    licence="Apache-2.0",
)

GPU_MODEL = ModelFile(
    name="Ministral 3 14B (Q4_K_M)",
    filename="Ministral-3-14B-Instruct-2512-Q4_K_M.gguf",
    url="https://example.invalid/14b.gguf",
    sha256="cc" * 32,
    size=8_239_593_024,
    source=N_("Mistral AI on Hugging Face"),
    licence="Apache-2.0",
)

BEST_MODEL = ModelFile(
    name="Gemma 4 26B-A4B (QAT Q4_0)",
    filename="gemma-4-26B_q4_0-it.gguf",
    url="https://example.invalid/gemma.gguf",
    sha256="dd" * 32,
    size=14_439_363_584,
    source=N_("Google on Hugging Face"),
    licence="Apache-2.0",
)

MODELS = (DEFAULT_MODEL, LARGE_MODEL, GPU_MODEL, BEST_MODEL)

LARGE_MODEL_MIN_RAM = 14 * 1024**3

SERVER_ARGS = (
    "--ctx-size",
    "4096",
    "--chat-template-kwargs",
    '{"enable_thinking":false}',
)
'''

CONFIG = '''\
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings for Gloxi.

    [cloud]                      # optional: the user's own provider and key
    url = "https://api.mistral.ai/v1"

    [router]
    mode = "auto"
    cloud_allowed = false
"""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_LOCAL_URL = "http://127.0.0.1:8080/v1"


@dataclass(frozen=True)
class RouterPolicy:
    mode: str = "auto"
    cloud_allowed: bool = False
    long_message_chars: int = 1500
    mask_cloud: bool = True
    mask_strict: bool = False


def load_settings():
    model = _get(env, "GLOXI_LOCAL_MODEL", local, "model", "local")
    return model
'''

README = """\
# Gloxi

Каркас Gloxi 0.1 preview: маршрутизатор «локально / хмара за ключем користувача».

### Налаштування

```toml
[cloud]                      # необов'язково: свій провайдер і свій ключ
url = "https://api.mistral.ai/v1"
model = "mistral-small-latest"

[router]
mode = "auto"                # auto | local | cloud
cloud_allowed = false        # хмара вимкнена, доки користувач її не ввімкне
long_message_chars = 1500    # auto: довші повідомлення йдуть у хмару
mask_cloud = true            # шлюз приватності: маскувати особисті дані перед хмарою
```

### Маршрутизатор

1. Без `cloud_allowed = true` і налаштованого `[cloud]` нічого не залишає комп'ютер.
2. `mode = "auto"`: прості повідомлення — локально, довші за `long_message_chars` — у хмару.

Якщо локальна модель не відповідає, Gloxi **не** переходить у хмару сам, а показує помилку.
"""

ADR_0008 = """\
# 0008. Локальна модель за замовчуванням: Qwen3 4B Q4_K_M без «роздумів»

## Рішення

- Модель за замовчуванням — **Qwen3 4B, GGUF Q4_K_M** (файл ≈2,5 ГБ),
  з **вимкненими «роздумами»**: контекст 4096.

## Доповнення 2026-11-04

- Усі комп'ютери спершу отримують **Qwen3 4B**.
- На комп'ютерах від 16 ГБ (`MemTotal` ≥ 14 ГіБ) Gloxi після першого
  запуску один раз міряє, як швидко відповідає Qwen3 4B.
- Якщо оцінка ≥ 6 ток/с, Gloxi пропонує завантажити Ministral.

## Доповнення 2026-11-13

- **Від ≈32 ГБ ОЗП** (`MemTotal` ≥ 28 ГіБ) Gloxi пропонує **Gemma 4 26B-A4B**.
- **Відеокарта від 12 ГБ** і ОЗП від 16 ГБ: **Ministral 3 14B** Instruct 2512 Q4_K_M.
- Ваги не входять в образ: як і Ministral 3 8B, лише за згодою, з Hugging Face
  від самого видавця, із закріпленими розміром і SHA-256
  (CI звіряє їх, `tools/check_model.py`).
"""

ADR_0033 = """\
# 0033. Gloxi каже, що він ШІ

- Стан: Запропоновано
- Дата: 2026-11-26

## Рішення

1. Перша відповідь Gloxi у розмові починається реченням
   «Я Gloxi, ШІ-помічник: мої відповіді пише мовна модель, і вони можуть бути хибними».
6. **Машинозчитувана позначка.** Відповідь моделі має позначку
   `{"ai_generated": true, "model_location": "local"|"cloud"}`.
"""

CHECK_MODEL = '''\
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that the models pinned in gloxi.engine are the files Hugging Face serves."""

from __future__ import annotations

from gloxi.engine import MODELS


def main() -> int:
    for m in MODELS:
        print(m.filename)
    return 0
'''


def write_sources(
    root: Path,
    *,
    engine: str = ENGINE,
    config: str = CONFIG,
    readme: str = README,
    adr_0008: str = ADR_0008,
    adr_0033: str = ADR_0033,
    check_model: str = CHECK_MODEL,
) -> None:
    files = {
        mc.ENGINE: engine,
        mc.CONFIG: config,
        mc.README: readme,
        mc.ADR_0008: adr_0008,
        mc.ADR_0033: adr_0033,
        mc.CHECK_MODEL: check_model,
    }
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def init_git(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, capture_output=True)


class FixtureRepo:
    """A temporary tree with the six sources, and optionally a git index."""

    def __init__(self, git: bool = False, **sources: str) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        write_sources(self.root, **sources)
        if git:
            init_git(self.root)

    def close(self) -> None:
        self._tmp.cleanup()

    def __enter__(self) -> FixtureRepo:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def run_main(root: Path, *argv: str) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        code = mc.main(["--root", str(root), *argv])
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    return code, stdout.getvalue(), stderr.getvalue()


# --- parsing --------------------------------------------------------------------


class ParseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = FixtureRepo()
        self.addCleanup(self.fx.close)

    def test_pins_are_read_in_models_order_with_sizes_and_licences(self) -> None:
        data = mc.gather(self.fx.root)
        names = tuple(m.name for m in data.models)
        self.assertEqual(
            names,
            (
                "Qwen3 4B (Q4_K_M)",
                "Ministral 3 8B (Q4_K_M)",
                "Ministral 3 14B (Q4_K_M)",
                "Gemma 4 26B-A4B (QAT Q4_0)",
            ),
        )
        qwen = data.models[0]
        self.assertEqual(qwen.size, 2_497_280_256)
        self.assertEqual(qwen.licence, "Apache-2.0")
        self.assertEqual(qwen.sha256, "aa" * 32)
        self.assertTrue(qwen.url.startswith("https://huggingface.co/Qwen/"))
        self.assertEqual(mc.quantization_of(qwen), "Q4_K_M")
        self.assertEqual(mc.quantization_of(data.models[3]), "QAT Q4_0")

    def test_concatenated_url_is_joined(self) -> None:
        data = mc.gather(self.fx.root)
        self.assertIn("Ministral-3-8B-Instruct-2512-Q4_K_M.gguf", data.models[1].url)
        self.assertTrue(data.models[1].url.startswith("https://"))

    def test_router_defaults_and_local_url(self) -> None:
        data = mc.gather(self.fx.root)
        self.assertEqual(data.router.mode, "auto")
        self.assertIs(data.router.cloud_allowed, False)
        self.assertEqual(data.router.long_message_chars, 1500)
        self.assertIs(data.router.mask_cloud, True)
        self.assertEqual(data.router.local_url, "http://127.0.0.1:8080/v1")
        self.assertEqual(data.router.local_model, "local")

    def test_engine_server_args_and_consent(self) -> None:
        data = mc.gather(self.fx.root)
        self.assertEqual(data.engine.context_size, "4096")
        self.assertIs(data.engine.thinking_off, True)
        self.assertIs(data.engine.listen_localhost, True)
        self.assertIs(data.engine.download_needs_yes, True)
        self.assertEqual(data.engine.large_model_min_ram, 14 * 1024**3)
        self.assertTrue(data.engine.check_model_imports_models)

    def test_readme_and_adr_phrases(self) -> None:
        phrases = mc.gather(self.fx.root).phrases
        self.assertTrue(phrases.own_cloud_key)
        self.assertTrue(phrases.cloud_off_until_enabled)
        self.assertTrue(phrases.nothing_leaves_without_allow)
        self.assertTrue(phrases.no_cloud_fallback)
        self.assertTrue(phrases.everyone_gets_qwen3_first)
        self.assertTrue(phrases.offer_gemma_from_32gb)
        self.assertTrue(phrases.offer_14b_gpu_12gb)
        self.assertTrue(phrases.adr_0033_proposed)
        self.assertTrue(phrases.notice_sentence)
        self.assertTrue(phrases.mark_local_or_cloud)

    def test_missing_source_is_a_path_problem(self) -> None:
        (self.fx.root / mc.ADR_0008).unlink()
        with self.assertRaises(mc.CardError) as ctx:
            mc.gather(self.fx.root)
        self.assertIn(mc.ADR_0008.as_posix(), str(ctx.exception))
        self.assertIn("not found", str(ctx.exception))
        self.assertTrue(str(ctx.exception).startswith(mc.ADR_0008.as_posix() + ":"))

    def test_missing_models_is_an_error(self) -> None:
        write_sources(self.fx.root, engine="MODELS = ()\n")
        with self.assertRaises(mc.CardError) as ctx:
            mc.gather(self.fx.root)
        self.assertIn("no ModelFile pins", str(ctx.exception))

    def test_empty_licence_becomes_unclear(self) -> None:
        engine = ENGINE.replace('licence="Apache-2.0"', 'licence=""', 1)
        write_sources(self.fx.root, engine=engine)
        data = mc.gather(self.fx.root)
        self.assertEqual(data.models[0].licence, "")
        uk = mc.render(data, "uk")
        self.assertIn("| Qwen3 4B (Q4_K_M) |", uk)
        self.assertIn(f"| {UNCLEAR} |", uk)

    def test_missing_offer_phrases_leave_condition_unclear(self) -> None:
        write_sources(self.fx.root, adr_0008="# 0008.\n\nNo decisions yet.\n")
        data = mc.gather(self.fx.root)
        self.assertFalse(data.phrases.everyone_gets_qwen3_first)
        uk = mc.render(data, "uk")
        # The 8B/14B/Gemma rows have no offer text from this ADR.
        self.assertIn("| Ministral 3 8B (Q4_K_M) |", uk)
        self.assertIn(UNCLEAR, uk)
        for model in data.models:
            self.assertEqual(
                mc.offer_condition(model, data, "uk"),
                UNCLEAR,
                msg=model.name,
            )


# --- rendering ------------------------------------------------------------------


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = FixtureRepo()
        self.addCleanup(self.fx.close)
        self.data = mc.gather(self.fx.root)
        self.uk = mc.render(self.data, "uk")
        self.en = mc.render(self.data, "en")

    def test_titles_and_required_sections(self) -> None:
        self.assertTrue(self.uk.startswith(f"# {mc.TITLE_UK}\n"))
        self.assertTrue(self.en.startswith(f"# {mc.TITLE_EN}\n"))
        for text in (self.uk, self.en):
            self.assertIn("Qwen3 4B (Q4_K_M)", text)
            self.assertIn("Ministral 3 8B (Q4_K_M)", text)
            self.assertIn("Ministral 3 14B (Q4_K_M)", text)
            self.assertIn("Gemma 4 26B-A4B (QAT Q4_0)", text)
            self.assertIn("Apache-2.0", text)
            self.assertIn("Q4_K_M", text)
            self.assertIn("QAT Q4_0", text)
            self.assertIn("cloud_allowed = false", text)
            self.assertIn("1500", text)
            self.assertIn("127.0.0.1", text)
            self.assertIn("4096", text)
            self.assertIn("Sandro", text)
            self.assertIn(UNCLEAR, text)
            self.assertIn("`gloxi/src/gloxi/engine.py`", text)
            self.assertIn("`docs/adr/0008-default-local-model.md`", text)

    def test_ukrainian_sizes_use_a_comma(self) -> None:
        self.assertIn("2,5 ГБ (2 497 280 256 байт)", self.uk)
        self.assertIn("5,2 ГБ", self.uk)
        self.assertIn("8,2 ГБ", self.uk)
        self.assertIn("14,4 ГБ", self.uk)
        self.assertIn("2.5 GB (2 497 280 256 bytes)", self.en)

    def test_card_does_not_use_herkos_or_invent_a_vilna_cloud(self) -> None:
        for text in (self.uk, self.en):
            self.assertNotIn("Herkos", text)
            self.assertNotIn("herkos", text.lower().replace("herkos/", ""))
            self.assertNotIn("i5-1340P", text)
            self.assertNotIn("RTX 3060", text)
            self.assertNotIn("/home/", text)
            self.assertNotIn("/Users/", text)
        self.assertIn("немає хмари Vilna", self.uk)
        self.assertIn("do not describe a Vilna cloud", self.en)
        self.assertIn("власний провайдер людини", self.uk)
        self.assertIn("own provider", self.en)

    def test_disable_section_is_marked_unclear_and_does_not_invent_steps(self) -> None:
        self.assertIn("Як вимкнути Gloxi", self.uk)
        self.assertIn("How to turn Gloxi off", self.en)
        self.assertIn("самого асистента Gloxi", self.uk)
        self.assertIn(UNCLEAR, self.uk[self.uk.index("Як вимкнути Gloxi") :])
        # No invented uninstall or systemctl commands.
        self.assertNotIn("systemctl", self.uk)
        self.assertNotIn("flatpak uninstall", self.uk)
        self.assertNotIn("flatpak uninstall", self.en)

    def test_cloud_off_by_default_and_no_fallback(self) -> None:
        self.assertIn("За замовчуванням хмару вимкнено", self.uk)
        self.assertIn("The cloud is off by default", self.en)
        self.assertIn("сам у хмару не переходить", self.uk)
        self.assertIn("does not fall back to the cloud", self.en)
        self.assertIn("лише після явної згоди", self.uk)
        self.assertIn("only after an explicit yes", self.en)

    def test_notice_quotes_the_adr_and_leaves_english_wording_unclear(self) -> None:
        self.assertIn(mc.NOTICE_UK, self.uk)
        self.assertIn("Запропоновано", self.uk)
        self.assertIn("Proposed", self.en)
        self.assertIn(mc.NOTICE_UK, self.en)
        en_notice = self.en[self.en.index("The notice that this is AI") :]
        self.assertIn(UNCLEAR, en_notice)

    def test_render_is_deterministic(self) -> None:
        again = mc.render(self.data, "uk")
        self.assertEqual(self.uk, again)
        self.assertEqual(self.uk, mc.render(mc.gather(self.fx.root), "uk"))

    def test_no_changing_timestamp(self) -> None:
        for text in (self.uk, self.en):
            self.assertNotRegex(text, r"20\d{2}-\d{2}-\d{2}T")
            self.assertNotIn("generated at", text.lower())

    def test_unknown_language_is_an_error(self) -> None:
        with self.assertRaises(mc.CardError):
            mc.render(self.data, "de")


# --- command line ---------------------------------------------------------------


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = FixtureRepo(git=True)
        self.addCleanup(self.fx.close)

    def test_help_is_exit_zero_and_bad_flag_is_exit_two(self) -> None:
        code, out, err = run_main(self.fx.root, "--help")
        self.assertEqual(code, 0)
        self.assertIn("model_card", out)
        code, out, err = run_main(self.fx.root, "--no-such-flag")
        self.assertEqual(code, 2)

    def test_default_prints_both_languages(self) -> None:
        code, out, err = run_main(self.fx.root)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn(f"# {mc.TITLE_UK}", out)
        self.assertIn(f"# {mc.TITLE_EN}", out)

    def test_lang_uk_prints_only_ukrainian(self) -> None:
        code, out, err = run_main(self.fx.root, "--lang", "uk")
        self.assertEqual(code, 0)
        self.assertIn(f"# {mc.TITLE_UK}", out)
        self.assertNotIn(f"# {mc.TITLE_EN}", out)

    def test_out_writes_both_files(self) -> None:
        dest = self.fx.root / "out"
        code, out, err = run_main(self.fx.root, "--out", str(dest))
        self.assertEqual(code, 0, err)
        uk = (dest / "ai-in-vilna.uk.md").read_text(encoding="utf-8")
        en = (dest / "ai-in-vilna.en.md").read_text(encoding="utf-8")
        self.assertTrue(uk.startswith(f"# {mc.TITLE_UK}"))
        self.assertTrue(en.startswith(f"# {mc.TITLE_EN}"))

    def test_missing_source_exits_two(self) -> None:
        (self.fx.root / mc.README).unlink()
        code, out, err = run_main(self.fx.root)
        self.assertEqual(code, 2)
        self.assertIn(mc.README.as_posix(), err)
        self.assertTrue(
            any(line.startswith(mc.README.as_posix() + ":") for line in err.splitlines())
        )

    def test_check_with_no_card_is_exit_zero(self) -> None:
        code, out, err = run_main(self.fx.root, "--check")
        self.assertEqual(code, 0)
        self.assertIn("no committed model card in site/ or docs/", out)

    def test_check_accepts_a_matching_card(self) -> None:
        data = mc.gather(self.fx.root)
        path = self.fx.root / "docs" / "ai-in-vilna.uk.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(mc.render(data, "uk"), encoding="utf-8")
        init_git(self.fx.root)
        code, out, err = run_main(self.fx.root, "--check")
        self.assertEqual(code, 0, err)
        self.assertIn("docs/ai-in-vilna.uk.md", out)
        self.assertIn("match", out)

    def test_check_catches_a_drifted_card(self) -> None:
        path = self.fx.root / "docs" / "ai-in-vilna.en.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# AI in Vilna\n\nThis card is stale.\n", encoding="utf-8")
        init_git(self.fx.root)
        code, out, err = run_main(self.fx.root, "--check")
        self.assertEqual(code, 1)
        self.assertIn("docs/ai-in-vilna.en.md: generated en model card differs", err)

    def test_check_compares_the_marked_region_only(self) -> None:
        data = mc.gather(self.fx.root)
        body = mc.render(data, "uk")
        wrapped = "# Wrapper\n\n" + mc.MARKER_START + "\n" + body + mc.MARKER_END + "\n\nfooter\n"
        path = self.fx.root / "site" / "src" / "ai-in-vilna.uk.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(wrapped, encoding="utf-8")
        init_git(self.fx.root)
        code, out, err = run_main(self.fx.root, "--check")
        self.assertEqual(code, 0, err)
        self.assertIn("site/src/ai-in-vilna.uk.md", out)

    def test_check_ignores_site_public_and_files_outside_site_and_docs(self) -> None:
        stale = "# AI in Vilna\n\nstale\n"
        public = self.fx.root / "site" / "public" / "ai-in-vilna.en.md"
        other = self.fx.root / "research" / "ai-in-vilna.en.md"
        public.parent.mkdir(parents=True, exist_ok=True)
        other.parent.mkdir(parents=True, exist_ok=True)
        public.write_text(stale, encoding="utf-8")
        other.write_text(stale, encoding="utf-8")
        init_git(self.fx.root)
        code, out, err = run_main(self.fx.root, "--check")
        self.assertEqual(code, 0, err)
        self.assertIn("no committed model card", out)

    def test_check_reports_each_drifted_language(self) -> None:
        docs = self.fx.root / "docs"
        docs.mkdir(parents=True, exist_ok=True)
        (docs / "ai-in-vilna.uk.md").write_text("# ШІ у Vilna\n\nстаре\n", encoding="utf-8")
        (docs / "ai-in-vilna.en.md").write_text("# AI in Vilna\n\nstale\n", encoding="utf-8")
        init_git(self.fx.root)
        code, out, err = run_main(self.fx.root, "--check")
        self.assertEqual(code, 1)
        self.assertIn("ai-in-vilna.uk.md", err)
        self.assertIn("ai-in-vilna.en.md", err)


# --- this checkout --------------------------------------------------------------


class RepoTests(unittest.TestCase):
    """The tool against the Vilna OS tree next to this test file."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.data = mc.gather(mc.ROOT)
        cls.uk = mc.render(cls.data, "uk")
        cls.en = mc.render(cls.data, "en")

    def test_four_pinned_models_on_main(self) -> None:
        names = [m.name for m in self.data.models]
        self.assertEqual(
            names,
            [
                "Qwen3 4B (Q4_K_M)",
                "Ministral 3 8B (Q4_K_M)",
                "Ministral 3 14B (Q4_K_M)",
                "Gemma 4 26B-A4B (QAT Q4_0)",
            ],
        )
        licences = {m.licence for m in self.data.models}
        self.assertEqual(licences, {"Apache-2.0"})
        sizes = {m.filename: m.size for m in self.data.models}
        self.assertEqual(sizes["Qwen3-4B-Q4_K_M.gguf"], 2_497_280_256)
        self.assertEqual(sizes["Ministral-3-8B-Instruct-2512-Q4_K_M.gguf"], 5_198_911_904)

    def test_repo_card_states_the_documented_policy(self) -> None:
        self.assertIn("2,5 ГБ", self.uk)
        self.assertIn("cloud_allowed = false", self.uk)
        self.assertIn("Sandro", self.uk)
        self.assertIn("Sandro", self.en)
        self.assertNotIn("Herkos", self.uk)
        self.assertNotIn("Herkos", self.en)
        self.assertIn("немає хмари Vilna", self.uk)
        self.assertIn(mc.NOTICE_UK, self.uk)
        self.assertIn(UNCLEAR, self.uk)

    def test_repo_check_exits_zero_while_no_card_is_committed(self) -> None:
        code, out, err = run_main(mc.ROOT, "--check")
        self.assertEqual(code, 0, err)
        # A card may appear later in site/ or docs/; either a match or "none" is fine.
        self.assertTrue("no committed model card" in out or "match the generated card" in out)

    def test_repo_render_is_stable(self) -> None:
        self.assertEqual(self.uk, mc.render(mc.gather(mc.ROOT), "uk"))
        self.assertEqual(self.en, mc.render(mc.gather(mc.ROOT), "en"))


if __name__ == "__main__":
    unittest.main()
