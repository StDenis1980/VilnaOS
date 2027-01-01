# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import pytest
from helpers import LOCAL

from gloxi import cli
from gloxi import translate as translate_mod
from gloxi import translate_madlad as tm
from gloxi.config import ConfigError, load_settings
from gloxi.service import local_translator


class FakeSp:
    def encode(self, text, out_type=str):
        return [text]

    def decode(self, pieces):
        return pieces[0]


class FakeResult:
    def __init__(self, text):
        self.hypotheses = [[text]]


class FakeEngine:
    """Answers each sentence with a repeat and an invented sentence, as the model does."""

    def __init__(self, extra=" Se repite. Se inventa algo."):
        self.extra = extra

    def translate_batch(self, batch, **options):
        assert "repetition_penalty" not in options  # it changed 21:00 to 21:30
        return [FakeResult(sentence.split("> ", 1)[1] + self.extra) for [sentence] in batch]


def madlad(engine):
    model = tm.Madlad(Path("/nonexistent"))
    model._engine, model._sp = engine, FakeSp()
    return model


def test_only_the_first_sentence_of_each_answer_is_kept():
    out = madlad(FakeEngine()).translate("Aviso naranja. Hasta las 21:00.", "es")
    assert out == "Aviso naranja. Hasta las 21:00."


def test_a_lost_number_is_refused():
    with pytest.raises(ValueError):
        _lossy().translate("Heat: up to 40 °C.", "es")


def _lossy():
    class Lossy(FakeEngine):
        def translate_batch(self, batch, **options):
            return [FakeResult("Calor extremo.") for _ in batch]

    return madlad(Lossy())


def test_not_available_without_the_model(tmp_path):
    assert not tm.available(tmp_path)


def test_the_chat_model_steps_in_when_the_model_fails():
    def broken(text, language):
        raise ValueError("no")

    assert tm.chain(broken, lambda text, language: "fallback")("x", "es") == "fallback"


def test_every_language_has_help_for_the_chat_model():
    assert set(translate_mod.GLOSSARY) == set(translate_mod.LANGUAGES) - {"en"}
    assert set(tm.TAGS) == set(translate_mod.LANGUAGES)


def test_engine_setting(tmp_path):
    assert load_settings(tmp_path / "none.toml", env={}).translate_engine == "model"
    path = tmp_path / "c.toml"
    path.write_text('[translate]\nengine = "madlad"\n')
    assert load_settings(path, env={}).translate_engine == "madlad"
    path.write_text('[translate]\nengine = "x"\n')
    with pytest.raises(ConfigError):
        load_settings(path, env={})


def test_madlad_engine_without_the_model_translates_with_the_chat_model(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    seen = []
    monkeypatch.setattr(
        translate_mod, "translate", lambda client, text, lang: seen.append(lang) or "ok"
    )
    from gloxi.llm import ChatClient

    run = local_translator(ChatClient(LOCAL), "madlad")
    assert run("Rain", "es") == "ok" and seen == ["es"]


def test_pinned_files_and_every_one_is_checked(tmp_path, monkeypatch):
    # the revision is in every address, so the files cannot change under the hashes
    assert all(tm.REVISION in f.url for f in tm.FILES)
    assert {f.filename for f in tm.FILES} >= {"model.bin", "sentencepiece.model"}
    assert sum(f.size for f in tm.FILES) == tm.TOTAL_SIZE

    fetched = []

    def fake_download(file, folder, **kwargs):
        fetched.append(file.filename)
        kwargs["progress"](file.size, file.size)

    monkeypatch.setattr(tm, "download", fake_download)
    seen = []
    tm.download_model(tmp_path, progress=lambda done, total: seen.append(done))
    assert fetched == [f.filename for f in tm.FILES]
    assert seen[-1] == tm.TOTAL_SIZE and seen == sorted(seen)


def fake_serve(models, conn, idle):
    """A stand-in for the process of the model (it must be importable: spawn)."""
    while conn.poll(idle):
        text, language = conn.recv()
        conn.send(("error", "ValueError: no") if text == "bad" else ("ok", f"{language}:{text}"))


def worker(tmp_path, **kwargs):
    return tm.Worker(tmp_path, serve=fake_serve, idle=1.0, answer_timeout=20, **kwargs)


def test_worker_answers_and_reports_errors(tmp_path):
    w = worker(tmp_path, available=lambda: None)
    try:
        assert w.translate("rain", "es") == "es:rain"
        with pytest.raises(ValueError):
            w.translate("bad", "es")
        assert w.translate("snow", "uk") == "uk:snow"  # still the same process
    finally:
        w._stop()


def test_worker_leaves_when_idle_and_starts_again(tmp_path):

    w = worker(tmp_path, available=lambda: None)
    try:
        w.translate("rain", "es")
        proc = w._proc
        proc.join(10)  # nothing asked for: it ends by itself, with its memory
        assert not proc.is_alive()
        assert w.translate("rain", "pl") == "pl:rain" and w._proc is not proc
    finally:
        w._stop()


def test_worker_does_not_start_without_free_memory(tmp_path):
    w = worker(tmp_path, available=lambda: 1 << 30)
    with pytest.raises(MemoryError):
        w.translate("rain", "es")
    assert w._proc is None


def test_memory_available_reads_meminfo(tmp_path):
    info = tmp_path / "meminfo"
    info.write_text("MemTotal: 100 kB\nMemAvailable: 2048 kB\n")
    assert tm.memory_available(info) == 2048 * 1024
    assert tm.memory_available(tmp_path / "none") is None


def test_full_stop_after_number_or_abbreviation_is_not_a_sentence_end():
    from gloxi import translate_madlad as m

    assert m.sentences("Reunión o godz. 10:30 w piątek. Potem wiatr.") == [
        "Reunión o godz. 10:30 w piątek.",
        "Potem wiatr.",
    ]
    assert m.sentences("Vėjas 12 d. Gruodžio mėn.") == ["Vėjas 12 d. Gruodžio mėn."]
    assert len(m.sentences("It rains. Then it stops. Wind.")) == 3


def test_numbers_may_change_separator_but_not_value():
    from gloxi import translate_madlad as m

    assert m.numbers_kept("Departs at 10:30.", "Wyjazd o 10.30.")
    assert m.numbers_kept("Wind from 19:00.", "Vėjas nuo 19 val.")
    assert not m.numbers_kept("Departs at 21:00.", "Salida a las 21:30.")
    assert not m.numbers_kept("Delayed.", "Retraso de 45 minutos.")


def test_repeats_and_added_text_are_refused():
    from gloxi import translate_madlad as m

    src = "Salt and water arrive."
    assert m.invented(src, "12 camiones de agua y 12 camiones de agua")
    assert m.invented(src, "Dziękuję, dziękuję")
    assert m.invented("Rain.", "Lluvia " + "intensa y persistente " * 6)
    ok = "Se espera viento fuerte en la costa."
    assert not m.invented("Strong wind expected on the coast.", ok)


def test_model_of_the_package_is_found_when_the_person_has_none(tmp_path):
    from gloxi import translate_madlad as m

    own, system = tmp_path / "own", tmp_path / "system"
    assert m.model_folder(own, system) == own / m.FOLDER  # nothing yet: where a download goes
    (system / m.FOLDER).mkdir(parents=True)
    (system / m.FOLDER / "model.bin").write_bytes(b"x")
    assert m.model_folder(own, system) == system / m.FOLDER
    (own / m.FOLDER).mkdir(parents=True)
    (own / m.FOLDER / "model.bin").write_bytes(b"y")
    assert m.model_folder(own, system) == own / m.FOLDER


def test_a_repeat_glued_on_without_a_space_is_a_separate_sentence():
    from gloxi import translate_madlad as m

    glued = "Viento en la costa de Alicante.Alerta de fuertes vientos en la costa."
    assert len(m.sentences(glued)) == 2
    assert m.sentences(glued)[0].endswith("Alicante.")
    # Initials and decimals stay whole.
    assert len(m.sentences("Ve a U.S.A y 3.5 grados.")) == 1


class Recording(FakeEngine):
    def __init__(self):
        super().__init__(extra="")
        self.calls = []

    def translate_batch(self, batch, **options):
        self.calls.append((batch, options.get("suppress_sequences")))
        return super().translate_batch(batch, **options)


def test_a_wrong_word_is_forbidden_only_for_the_source_word_and_language():
    engine = Recording()
    out = madlad(engine).translate("Moderate rain warning. Interior of Castellón.", "ro")
    assert out.startswith("Moderate rain warning.")  # the fake model translates nothing
    # the first sentence has "moderate": the Romanian words for light and weak are out;
    # the second has no such word and runs with nothing forbidden
    (first, bans_first), (second, bans_second) = engine.calls
    assert first == [["<2ro> Moderate rain warning."]]
    assert ["slabă"] in bans_first and ["Slabă"] in bans_first
    assert bans_second is None
    # no list for Spanish: nothing is forbidden anywhere
    engine = Recording()
    madlad(engine).translate("Moderate rain warning. Interior of Castellón.", "es")
    assert [bans for _, bans in engine.calls] == [None]
    # a sentence without the source word does not lose the word "weak"
    engine = Recording()
    madlad(engine).translate("A weak signal.", "cs")
    assert [bans for _, bans in engine.calls] == [None]


def test_a_sentence_said_twice_with_nothing_between_is_kept_once():
    from gloxi import translate_madlad as m

    assert m.without_repeat("Litoral nord de València Litoral nord de València") == (
        "Litoral nord de València"
    )
    # A sentence that merely has a repeated word, or two different halves, stays.
    assert m.without_repeat("Ha ha") == "Ha ha"
    assert m.without_repeat("Vent fort sur la côte Vent faible sur la mer") == (
        "Vent fort sur la côte Vent faible sur la mer"
    )


def test_a_refused_text_is_retried_a_sentence_at_a_time():
    def primary(text, language):
        if "bad" in text:
            raise ValueError("the translation repeats or adds text")
        return text.upper()

    calls = []

    def fallback(text, language):
        calls.append(text)
        return f"<{text}>"

    run = tm.chain(primary, fallback)
    # the whole text is refused; only the sentence the model cannot do goes to the fallback
    assert run("Good one. A bad one. Good two.", "es") == "GOOD ONE. <A bad one.> GOOD TWO."
    assert calls == ["A bad one."]
    # a single sentence has nothing to split: it goes to the fallback whole
    assert run("A bad one.", "es") == "<A bad one.>"


@pytest.mark.parametrize(
    ("answer", "downloaded"), [("y", True), ("т", True), ("n", False), ("", False)]
)
def test_the_download_asks_and_takes_a_yes_in_the_persons_letters(
    tmp_path, monkeypatch, answer, downloaded
):
    calls = []
    monkeypatch.setattr("gloxi.engine.models_dir", lambda: tmp_path)
    monkeypatch.setattr(tm, "download_model", lambda *a, **k: calls.append(a))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)

    assert cli._translate_model(False) == (0 if downloaded else 1)
    assert bool(calls) is downloaded
