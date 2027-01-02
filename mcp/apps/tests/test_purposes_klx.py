# SPDX-License-Identifier: Apache-2.0
"""Searches that failed on a real computer (#619)."""

from vilna_mcp_apps import purposes
from vilna_mcp_apps.appstream import Component


def app(name, summary, keywords=()):
    return Component(
        id="org.example.App", names={"": name}, summaries={"": summary}, keywords=list(keywords)
    )


def test_sheet_music_and_stream_recorder_are_found():
    score = app("Tinta Partitura", "Write, read and print music scores")
    obs = app("OBS Studio", "Live stream and record videos")
    assert any(purposes.serves(score, p) for p in purposes.purposes("партитур"))
    assert any(purposes.serves(score, p) for p in purposes.purposes("sheet music"))
    assert any(purposes.serves(obs, p) for p in purposes.purposes("запису екрана"))
    assert not purposes.purposes("disk partitions")


def test_an_app_that_names_the_purpose_comes_before_a_keyword():
    wanted = purposes.purposes("backup")
    named = app("Déjà Dup Backups", "Protect yourself from data loss")
    keyword = app("CloudOTP", "Two-Factor Authenticator", ["cloud backup"])
    assert purposes.strength(named, wanted) < purposes.strength(keyword, wanted)
