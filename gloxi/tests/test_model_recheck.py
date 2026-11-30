# SPDX-License-Identifier: GPL-3.0-or-later
"""A model is trusted by size and change time at start; its hash is checked in the background."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import replace

import httpx

from gloxi import engine
from gloxi.engine import DEFAULT_MODEL, download, recheck, recheck_due, recheck_models, verified
from gloxi.service import check_models_weekly

DATA = b"GGUF" + bytes(range(256)) * 8


def tiny():
    import hashlib

    return replace(
        DEFAULT_MODEL,
        filename="tiny.gguf",
        size=len(DATA),
        sha256=hashlib.sha256(DATA).hexdigest(),
    )


def fetched(tmp_path):
    model = tiny()
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=DATA))
    )
    download(model, tmp_path, client=client)
    return model


def test_a_downloaded_model_is_trusted_until_it_changes(tmp_path):
    model = fetched(tmp_path)
    path = tmp_path / model.filename
    assert verified(model, tmp_path) == path
    assert not recheck_due(model, tmp_path)
    path.write_bytes(DATA[:-1] + b"X")  # same size, other bytes
    assert verified(model, tmp_path) is None


def test_the_background_check_catches_a_file_put_in_place_of_the_model(tmp_path):
    model = tiny()
    path = tmp_path / model.filename
    path.write_bytes(b"\0" * model.size)  # right size, no check yet: counted by size
    assert verified(model, tmp_path) == path
    assert recheck_due(model, tmp_path)
    recheck_models(tmp_path, (model,))
    assert verified(model, tmp_path) is None
    path.write_bytes(DATA)  # the real file again
    assert recheck(model, tmp_path)
    assert verified(model, tmp_path) == path


def test_a_check_older_than_a_week_is_due_again(tmp_path):
    model = fetched(tmp_path)
    later = time.time() + engine.RECHECK_SECONDS + 1
    assert recheck_due(model, tmp_path, now=later)


def test_the_service_checks_in_the_background(tmp_path):
    model_dir = tmp_path / "gloxi" / "models"
    model_dir.mkdir(parents=True)
    path = model_dir / DEFAULT_MODEL.filename
    with path.open("wb") as fh:
        fh.truncate(4096)  # a stand-in: no check is due for a file of the wrong size
    stop = threading.Event()
    calls = []
    original = engine.recheck_models
    engine.recheck_models = lambda folder, models=None: calls.append(folder)
    try:
        t = threading.Thread(
            target=check_models_weekly,
            args=(stop,),
            kwargs={"delay": 0.01, "every": 0.01, "env": {"XDG_DATA_HOME": str(tmp_path)}},
        )
        t.start()
        deadline = time.time() + 5
        while len(calls) < 2 and time.time() < deadline:
            time.sleep(0.01)
        stop.set()
        t.join(5)
    finally:
        engine.recheck_models = original
    assert calls and calls[0] == model_dir
    assert os.path.exists(path)
