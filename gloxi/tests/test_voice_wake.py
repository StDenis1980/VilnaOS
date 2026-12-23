# SPDX-License-Identifier: GPL-3.0-or-later
"""The wake phrase "Hey Gloxi": matching, phrase cutting, and the controller rules."""

from array import array

import pytest
from test_voice import FakeMic, FakeRecognizer, View, loud, make_controller

from gloxi.voice import session
from gloxi.voice.session import VoicePrefs
from gloxi.voice.wake import WakeWatcher, match

# -- what counts as the name ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Hey Gloxi.",
        "hey, Glocksy",
        "Геї, глокси!",
        "Гей, глуксе",
        "Гей, глукси.",
        "Гей, глоксе!",
        "Гей, Глокси!",
        "Hej Gloxi",
        "ey gloxi",
        "Gloxi",
    ],
)
def test_the_name_is_heard(text):
    assert match(text) == ""


def test_what_follows_the_name_is_returned():
    assert match("Hey Gloxi, what is the weather today?") == "what is the weather today?"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "What is the weather today",
        "I think you should tell Gloxi about it",  # the name is not at the start
        "Hey Google",
        "Glock is a brand of pistol, isn't it?",  # a real false wake-up on KLX
        "Hey there everyone, Gloxi is nice",
    ],
)
def test_other_speech_is_not_the_name(text):
    assert match(text) is None


# -- cutting the sound into phrases --------------------------------------------------------

RATE = 1000


def _watcher(heard, **kw):
    return WakeWatcher(loud, lambda sound: heard.append(len(sound)), rate=RATE, **kw)


def test_a_short_phrase_is_judged_once_after_a_pause():
    heard = []
    w = _watcher(heard, pause_after=0.5, max_phrase=2)
    w.feed([0.5] * 800)
    assert not heard
    w.feed([0.0] * 600)
    assert len(heard) == 1 and heard[0] >= 800


def test_a_long_speech_is_never_judged():
    heard = []
    w = _watcher(heard, pause_after=0.5, max_phrase=1)
    w.feed([0.5] * 3000)
    w.feed([0.0] * 600)
    assert not heard
    w.feed([0.5] * 500)  # and a later short phrase still is
    w.feed([0.0] * 600)
    assert len(heard) == 1


def test_silence_is_never_judged_and_the_sound_is_wiped():
    heard = []
    w = _watcher(heard)
    w.feed([0.0] * 5000)
    assert not heard
    seen = []

    def judge(sound):
        seen.append(sound)

    w2 = WakeWatcher(loud, judge, rate=RATE, pause_after=0.5)
    w2.feed([0.5] * 500)
    w2.feed([0.0] * 600)
    assert seen and len(seen[0]) == 0  # overwritten and emptied after the judgement


def test_switching_off_wipes_what_is_held():
    heard = []
    w = _watcher(heard)
    w.feed([0.5] * 500)
    phrase = w._phrase
    w.wipe()
    assert len(phrase) == 0 and w._phrase is None


# -- the controller ------------------------------------------------------------------------


def _ctl(tmp_path, text="Hey Gloxi.", **prefs):
    view = View(answer=True)
    ctl = make_controller(
        tmp_path,
        view,
        prefs=VoicePrefs(**prefs),
        recognizer=FakeRecognizer(text),
    )
    # the models are "downloaded" by the consent flow of the first press
    return ctl, view


def _say(mic, then_silence=True):
    mic.on_samples([0.5] * 8000)
    if then_silence:
        mic.on_samples([0.0] * 16000)


def test_off_by_default(tmp_path):
    assert VoicePrefs().wake_word is False
    ctl, view = _ctl(tmp_path)
    ctl.resume_wake()
    assert not ctl.waiting and not FakeMic.made


def test_prefs_roundtrip(tmp_path):
    path = tmp_path / "voice.json"
    session.save_prefs(VoicePrefs(wake_word=True), path)
    assert session.load_prefs(path).wake_word is True


def test_turning_it_on_asks_before_downloading_then_waits(tmp_path):
    ctl, view = _ctl(tmp_path)
    ctl.set_wake_word(True)
    assert "ask" in view.kinds()  # consent first (nothing was installed)
    assert ctl.waiting and ("wake", True) in view.events
    assert FakeMic.made[-1].running


def test_the_name_opens_the_microphone_for_one_phrase(tmp_path):
    ctl, view = _ctl(tmp_path)
    ctl.set_wake_word(True)
    wake_mic = FakeMic.made[-1]
    _say(wake_mic)
    assert not wake_mic.running and not ctl.waiting
    assert ctl.listening and ("listening", True) in view.events
    assert ("wake", False) in view.events


def test_words_after_the_name_go_to_the_field_and_it_goes_on_waiting(tmp_path):
    ctl, view = _ctl(tmp_path, text="Hey Gloxi, set a timer")
    ctl.set_wake_word(True)
    _say(FakeMic.made[-1])
    assert ("dictation", "set a timer", False) in view.events
    assert ctl.waiting and not ctl.listening


def test_other_speech_changes_nothing(tmp_path):
    ctl, view = _ctl(tmp_path, text="Let's have lunch")
    ctl.set_wake_word(True)
    _say(FakeMic.made[-1])
    assert ctl.waiting and not ctl.listening
    assert not [e for e in view.events if e[0] == "dictation"]


def test_waiting_resumes_after_dictation_and_stops_when_turned_off(tmp_path):
    ctl, view = _ctl(tmp_path)
    ctl.set_wake_word(True)
    _say(FakeMic.made[-1])
    ctl.cancel_listening()
    assert ctl.waiting
    ctl.set_wake_word(False)
    assert not ctl.waiting and not FakeMic.made[-1].running
    assert view.events[-1] == ("wake", False)


def test_it_does_not_listen_while_gloxi_speaks(tmp_path):
    ctl, view = _ctl(tmp_path, read_aloud=True)
    ctl.set_wake_word(True)
    first = FakeMic.made[-1]
    ctl.speak("Good morning.")
    # the wake microphone was closed before the first sound, and reopened after the last
    assert not first.running
    wake = [e for e in view.events if e[0] in ("wake", "speaking")]
    assert wake.index(("wake", False)) < wake.index(("speaking", True))
    assert ctl.waiting and FakeMic.made[-1] is not first


def test_the_model_stays_loaded_while_waiting(tmp_path):
    ctl, view = _ctl(tmp_path)
    ctl.set_wake_word(True)
    ctl.unload_if_idle()
    assert ctl.recognizer.unloaded == 0


def test_the_sound_is_a_float_array():
    # judged phrases are arrays the recogniser can read, not a copy kept elsewhere
    got = []
    w = WakeWatcher(loud, lambda sound: got.append(type(sound)), rate=RATE, pause_after=0.5)
    w.feed([0.5] * 500)
    w.feed([0.0] * 600)
    assert got == [array]


def test_a_click_is_not_judged_and_a_long_speech_is_not_either():
    heard = []
    w = _watcher(heard, pause_after=0.5, max_phrase=2, min_phrase=0.4)
    w.feed([0.5] * 100)  # a click
    w.feed([0.0] * 600)
    assert not heard
    w.feed([0.5] * 600)
    w.feed([0.0] * 600)
    assert len(heard) == 1


def test_waiting_for_the_name_uses_one_recognition_thread(tmp_path):
    class Threads(FakeRecognizer):
        def __init__(self):
            super().__init__()
            self.num_threads = None

        def set_threads(self, n):
            self.num_threads = n

    view = View(answer=True)
    rec = Threads()
    ctl = make_controller(tmp_path, view, recognizer=rec)
    assert rec.num_threads is None
    ctl.set_wake_word(True)
    assert rec.num_threads == 1
    ctl.set_wake_word(False)
    assert rec.num_threads is None  # dictation gets all of its threads back


def test_catalan_wakes_through_the_own_detector_without_the_recognizer(tmp_path):
    class Net:
        def heard(self, sound):
            return True

    view = View(answer=True)
    ctl = make_controller(
        tmp_path, view, lang="ca", recognizer=FakeRecognizer("nothing like the name")
    )
    ctl.wake_net = Net
    ctl.set_wake_word(True)
    assert ctl.waiting
    _say(FakeMic.made[-1])
    assert ctl.listening  # the phrase opened the microphone for dictation
