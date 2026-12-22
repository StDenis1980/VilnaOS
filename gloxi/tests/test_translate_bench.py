# SPDX-License-Identifier: GPL-3.0-or-later
from gloxi import translate as translate_mod
from gloxi.bench import translate_scenario as ts
from gloxi.translate import LANGUAGES


class Echo:
    """A stand-in model that answers with a fixed text and records the prompt."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.systems: list[str] = []

    def complete(self, messages):
        self.systems.append(messages[0]["content"])
        return self.answer


def test_every_term_has_every_language():
    assert set(ts.TARGETS) == set(LANGUAGES) - {"en"}
    for _, terms, _ in ts.CASES.values():
        for term in terms:
            assert set(ts.TERMS[term]) == set(ts.TARGETS)


def test_the_real_bad_answer_fails_and_the_good_one_passes():
    good = "Попередження про помірний дощ. Північне узбережжя Валенсії"
    bad = "Середній дощовий наголос. Північний літорал Валентини"
    assert ts.check("rain", "uk", good) == ([], [])
    failed, missing = ts.check("rain", "uk", bad)
    assert {"terms", "forbid"} <= set(failed) and "valencia" in missing


def test_numbers_must_be_kept():
    failed, _ = ts.check("heat", "es", "Aviso de calor: hasta 4 grados en Murcia.")
    assert "numbers" in failed


def test_glossary_is_off_in_its_own_run_and_restored_after():
    before = dict(translate_mod.GLOSSARY)
    client = Echo("Попередження про помірний дощ. Північне узбережжя Валенсії")
    items = ts.run(client, ["uk"])
    assert before == translate_mod.GLOSSARY
    with_glossary = [s for s, i in zip(client.systems, items, strict=True) if i.glossary]
    without = [s for s, i in zip(client.systems, items, strict=True) if not i.glossary]
    assert all("помірний" in s for s in with_glossary)
    assert not any("помірний" in s for s in without)
    assert "uk" in ts.report(items)


def test_report_names_the_engine():
    assert "engine: madlad" in ts.report([], "madlad")


def test_cli_reads_the_translate_engine_from_the_config(tmp_path, monkeypatch, capsys):
    """``--tasks translate`` follows ``[translate] engine`` like the service does."""
    import httpx
    from fake_server import FakeLlamaServer

    from gloxi.bench.__main__ import main

    config = tmp_path / "config"
    (config / "gloxi").mkdir(parents=True)
    (config / "gloxi" / "config.toml").write_text('[translate]\nengine = "madlad"\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.delenv("GLOXI_TRANSLATE_ENGINE", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))  # no model downloaded
    server = FakeLlamaServer("ok")
    real_client = httpx.Client

    def client_with_fake(*args, **kwargs):
        kwargs["transport"] = server.transport()
        return real_client(*args, **kwargs)

    monkeypatch.setattr("gloxi.llm.httpx.Client", client_with_fake)
    out = tmp_path / "out"
    argv = ["--tasks", "translate", "--only", "es", "--out", str(out), "--model", "fake"]
    assert main(argv) == 1
    assert "madlad" in capsys.readouterr().err and not out.exists()

    monkeypatch.setenv("GLOXI_TRANSLATE_ENGINE", "model")  # the environment wins
    assert main(argv) == 0
    assert "engine: model" in next(out.glob("fake-translate-*.md")).read_text()


def test_right_answers_in_other_forms_pass_and_a_changed_meaning_fails():
    # The model's own inflections and the French way of writing a time are right.
    for case, lang, answer in (
        ("wind", "pl", "Ostrzeżenie o silnym wietrze na wybrzeżu Alicante."),
        ("heat", "lt", "Įspėjimas apie karštį: Mursijoje tikėtina iki 40 °C šilumos."),
        ("rain", "cs", "Upozornění: déšť střední intenzity. Severní pobřeží Valencie."),
        ("storm", "fr", "Alerte orage orange. Intérieur de Castellón, de 14h00 à 21h00."),
    ):
        assert ts.check(case, lang, answer) == ([], []), (case, lang)
    # "moderate" turned into "light" is a wrong translation, not a spelling variant.
    failed, missing = ts.check("rain", "pt", "Alerta de chuva fraca. Litoral norte de Valência.")
    assert failed == ["terms"] and missing == ["moderate"]
