# SPDX-License-Identifier: GPL-3.0-or-later
"""Resilience, versioning, recovery, and security tests for ``gloxi.upgrade`` (D229).

Strictly offline: uses only temporary directories, in-memory ``httpx.MockTransport``
handlers, and synthetic machine/state fixtures. Never touches the network, never
requires root, and never writes outside ``tmp_path``.

Genuine defects found on ``origin/main`` are marked ``@pytest.mark.xfail(strict=True)``
so they stay visible and turn into ``XPASS`` failures once fixed.
"""

from __future__ import annotations

import ast
import io
import json
import math
import os
import stat
import threading
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from gloxi.cli import prepare_engine
from gloxi.config import load_settings
from gloxi.engine import (
    BEST_MODEL,
    DEFAULT_MODEL,
    GPU_MODEL,
    LARGE_MODEL,
    LARGE_MODEL_MIN_RAM,
    EngineError,
    ModelFile,
    Plan,
)
from gloxi.gui.controller import DownloadCancelled, ModelSetup
from gloxi.upgrade import Machine, SpeedResult, Tier, measure_speed

from gloxi import upgrade

GIB = 1024**3
FAST_32G = Machine(31 * GIB, 12 * GIB, 100 * GIB)
MID_16G = Machine(16 * GIB, None, 100 * GIB)


class FakeEngine:
    def __init__(self, *args):
        pass

    def start(self):
        pass

    def stop(self):
        pass


class StepClock:
    def __init__(self, steps: list[float]):
        self._steps = list(steps)
        self._index = 0
        self.now = 0.0

    def __call__(self) -> float:
        if self._index < len(self._steps):
            self.now = self._steps[self._index]
            self._index += 1
        return self.now


def _plan(folder: Path | None, model: ModelFile = DEFAULT_MODEL) -> Plan:
    return Plan("start", model=model, binary="/bin/llama-server", folder=folder)


def _mark_verified_size(folder: Path, model: ModelFile) -> None:
    with (folder / model.filename).open("wb") as fh:
        fh.truncate(model.size)


# -- 1. Offline hygiene ------------------------------------------------------------


def test_module_imports_no_network_clients_beyond_mocked_httpx():
    """Guardrail: this test module must stay strictly offline."""
    forbidden = {"socket", "urllib", "http", "requests", "aiohttp", "ftplib", "smtplib"}
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in forbidden:
                    found.add(top)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in forbidden:
                found.add(top)
    assert found == set()


# -- 2. Old and newer state file versions (forward / backward compatibility) -------


def test_legacy_minimal_state_without_model_or_offered_still_offers(tmp_path):
    """v0 state with only tokens_per_second (no model, offered, or answer)."""
    upgrade.state_path(tmp_path).write_text('{"tokens_per_second": 14.0}', encoding="utf-8")
    assert not upgrade.needs_test(_plan(tmp_path), 16 * GIB)
    offer = upgrade.should_offer(tmp_path, MID_16G)
    assert offer is not None and offer.model is LARGE_MODEL


def test_legacy_state_with_yes_answer_without_offered_and_reset(tmp_path):
    """Old state with answer='yes' and no 'offered' key blocks re-ask until reset."""
    upgrade.save_state(tmp_path, {"tokens_per_second": 89.0, "answer": "yes"})
    assert upgrade.should_offer(tmp_path, FAST_32G) is None
    upgrade.record_answer_reset(tmp_path)
    state = upgrade.load_state(tmp_path)
    assert "answer" not in state
    assert state["tokens_per_second"] == 89.0
    offer = upgrade.should_offer(tmp_path, FAST_32G)
    assert offer is not None and offer.model is BEST_MODEL


def test_legacy_retired_model_names_do_not_break_tier_selection(tmp_path):
    """State referencing a retired model filename still evaluates current TIERS."""
    upgrade.save_state(
        tmp_path,
        {
            "model": "retired-v0-small.gguf",
            "tokens_per_second": 20.0,
            "offered": "retired-v0-large.gguf",
        },
    )
    offer = upgrade.should_offer(tmp_path, FAST_32G)
    assert offer is not None and offer.model is BEST_MODEL
    updated = upgrade.record_result(tmp_path, SpeedResult(15.25))
    assert updated["model"] == DEFAULT_MODEL.filename
    assert updated["tokens_per_second"] == 15.25


def test_newer_state_version_unknown_fields_are_preserved_across_updates(tmp_path):
    """A state file written by a newer Gloxi version keeps its unknown fields."""
    future_state = {
        "schema_version": 99,
        "version": 99,
        "tokens_per_second": 20.0,
        "future_metrics": {"p95_tps": 18.4, "backend": "vulkan-v2"},
    }
    upgrade.save_state(tmp_path, future_state)
    loaded = upgrade.load_state(tmp_path)
    assert loaded["schema_version"] == 99
    assert loaded["future_metrics"] == {"p95_tps": 18.4, "backend": "vulkan-v2"}

    offer = upgrade.should_offer(tmp_path, FAST_32G)
    assert offer is not None and offer.model is BEST_MODEL

    upgrade.record_answer(tmp_path, True, offer.model)
    after_answer = upgrade.load_state(tmp_path)
    assert after_answer["schema_version"] == 99
    assert after_answer["future_metrics"] == {"p95_tps": 18.4, "backend": "vulkan-v2"}
    assert after_answer["answer"] == "yes"

    upgrade.record_answer_reset(tmp_path)
    after_reset = upgrade.load_state(tmp_path)
    assert after_reset["schema_version"] == 99
    assert after_reset["future_metrics"] == {"p95_tps": 18.4, "backend": "vulkan-v2"}
    assert "answer" not in after_reset


@pytest.mark.parametrize("raw", ["[]", '"hello"', "42", "true", "null"])
def test_non_object_json_roots_are_treated_as_empty(tmp_path, raw):
    upgrade.state_path(tmp_path).write_text(raw, encoding="utf-8")
    assert upgrade.load_state(tmp_path) == {}
    assert upgrade.should_offer(tmp_path, FAST_32G) is None


@pytest.mark.xfail(
    strict=True,
    reason="U10: should_offer checks 'answer' in state, so answer=null blocks offers",
)
def test_null_answer_from_newer_serializer_does_not_block_offer(tmp_path):
    """A newer/external writer emitting {'answer': null} has not answered yet."""
    upgrade.save_state(tmp_path, {"tokens_per_second": 89.0, "answer": None})
    offer = upgrade.should_offer(tmp_path, FAST_32G)
    assert offer is not None and offer.model is BEST_MODEL


# -- 3. Idempotency, repeat runs, and interrupted mid-upgrade recovery -------------


def test_repeat_record_result_and_answer_and_reset_are_idempotent(tmp_path):
    # Resetting before any state file exists creates a clean empty dict and does not crash.
    upgrade.record_answer_reset(tmp_path)
    assert upgrade.load_state(tmp_path) == {}

    for speed in (12.345, 12.345, 18.765):
        upgrade.record_result(tmp_path, SpeedResult(speed))
    state = upgrade.load_state(tmp_path)
    assert state["tokens_per_second"] == 18.77
    assert state["model"] == DEFAULT_MODEL.filename

    for _ in range(3):
        upgrade.record_answer(tmp_path, False, LARGE_MODEL)
    assert upgrade.load_state(tmp_path)["answer"] == "no"
    assert upgrade.should_offer(tmp_path, MID_16G) is None

    for _ in range(3):
        upgrade.record_answer_reset(tmp_path)
    assert "answer" not in upgrade.load_state(tmp_path)
    assert upgrade.should_offer(tmp_path, MID_16G).model is LARGE_MODEL


@pytest.mark.parametrize("exc_factory", [lambda: EngineError("disk full"), KeyboardInterrupt])
def test_cli_interrupted_download_resets_answer_and_retries_without_retesting(
    tmp_path, exc_factory
):
    """Mid-upgrade CLI failure resets answer, preserves speed, and re-offers next run."""
    settings = replace(load_settings(tmp_path / "none.toml", env={}), start_server=True)
    measured = []
    fetched = []

    def measure(url):
        measured.append(url)
        return SpeedResult(14.0)

    def failing_fetch(model, folder, progress):
        fetched.append(("fail", model.filename))
        raise exc_factory()

    out1 = io.StringIO()
    prepare_engine(
        settings,
        read=lambda prompt: "y",
        out=out1,
        planner=lambda url, **kw: _plan(tmp_path),
        fetch=failing_fetch,
        engine_type=FakeEngine,
        ram=16 * GIB,
        measure=measure,
        machine=lambda folder, ram: Machine(ram, None, 100 * GIB),
    )
    assert len(measured) == 1
    assert fetched == [("fail", LARGE_MODEL.filename)]
    state = upgrade.load_state(tmp_path)
    assert "answer" not in state
    assert state["tokens_per_second"] == 14.0

    # Second run: must NOT re-run speed test, MUST re-offer and complete download.
    def succeeding_fetch(model, folder, progress):
        fetched.append(("ok", model.filename))
        progress(model.size, model.size)
        return folder / model.filename

    out2 = io.StringIO()
    prepare_engine(
        settings,
        read=lambda prompt: "y",
        out=out2,
        planner=lambda url, **kw: _plan(tmp_path),
        fetch=succeeding_fetch,
        engine_type=FakeEngine,
        ram=16 * GIB,
        measure=measure,
        machine=lambda folder, ram: Machine(ram, None, 100 * GIB),
    )
    assert len(measured) == 1
    assert fetched == [("fail", LARGE_MODEL.filename), ("ok", LARGE_MODEL.filename)]
    assert upgrade.load_state(tmp_path)["answer"] == "yes"


@pytest.mark.parametrize("exc_factory", [DownloadCancelled, lambda: EngineError("io error")])
def test_gui_interrupted_download_resets_answer_and_preserves_speed(tmp_path, exc_factory):
    """Mid-upgrade GUI cancellation or error resets answer and keeps speed-test.json."""
    events: list[tuple[str, str]] = []

    class View:
        def ask_model_download(self, text, answer):
            events.append(("ask", text))
            answer(True)

        def show_model_progress(self, text, fraction):
            events.append(("progress", text))

        def hide_model_progress(self):
            pass

        def show_error(self, text):
            events.append(("error", text))

        def show_note(self, text):
            events.append(("note", text))

    def broken_fetch(model, folder, progress, cancelled):
        raise exc_factory()

    settings = replace(load_settings(tmp_path / "none.toml", env={}), start_server=True)
    setup = ModelSetup(
        settings,
        View(),
        runner=lambda job: job(),
        planner=lambda url, **kw: _plan(tmp_path),
        fetch=broken_fetch,
        engine_type=FakeEngine,
        ram=lambda: 16 * GIB,
        measure=lambda url: SpeedResult(14.0),
        machine=lambda folder, ram: Machine(ram, None, 100 * GIB),
    )
    setup.begin()
    state = upgrade.load_state(tmp_path)
    assert state["tokens_per_second"] == 14.0
    assert "answer" not in state
    assert upgrade.should_offer(tmp_path, MID_16G).model is LARGE_MODEL


def test_leftover_partial_tmp_file_does_not_corrupt_or_block_save(tmp_path):
    """A stale speed-test.tmp file from a crashed write is ignored and overwritten."""
    upgrade.save_state(tmp_path, {"tokens_per_second": 14.0})
    tmp_file = upgrade.state_path(tmp_path).with_suffix(".tmp")
    tmp_file.write_text('{"truncated": ', encoding="utf-8")

    assert upgrade.load_state(tmp_path) == {"tokens_per_second": 14.0}
    upgrade.record_answer(tmp_path, False, LARGE_MODEL)
    assert upgrade.load_state(tmp_path)["answer"] == "no"


@pytest.mark.xfail(
    strict=True,
    reason="U4a: save_state uses fixed speed-test.tmp and crashes with IsADirectoryError",
)
def test_leftover_tmp_directory_does_not_block_save_state(tmp_path):
    (tmp_path / "speed-test.tmp").mkdir()
    upgrade.save_state(tmp_path, {"tokens_per_second": 14.0})
    assert upgrade.load_state(tmp_path) == {"tokens_per_second": 14.0}


@pytest.mark.xfail(
    strict=True,
    reason="U4b: save_state leaks an empty speed-test.tmp when json.dumps fails",
)
def test_failed_save_state_leaves_no_orphan_tmp_and_preserves_old_state(tmp_path):
    upgrade.save_state(tmp_path, {"tokens_per_second": 14.0})
    with pytest.raises(TypeError):
        upgrade.save_state(tmp_path, {"bad": object()})
    assert upgrade.load_state(tmp_path) == {"tokens_per_second": 14.0}
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


# -- 4. Tier boundaries, downgrade protection, and needs_test edge cases -----------


def test_tier_boundaries_ram_gpu_disk_and_speed(tmp_path):
    # RAM boundary for LARGE_MODEL
    assert (
        upgrade.best_offer(14.0, Machine(LARGE_MODEL_MIN_RAM - 1, None, 100 * GIB), tmp_path)
        is None
    )
    assert (
        upgrade.best_offer(14.0, Machine(LARGE_MODEL_MIN_RAM, None, 100 * GIB), tmp_path).model
        is LARGE_MODEL
    )

    # Exact speed boundary: LARGE_MIN_SPEED / LARGE_SPEED_FACTOR = 12.5
    exact = upgrade.LARGE_MIN_SPEED / upgrade.LARGE_SPEED_FACTOR
    assert upgrade.best_offer(exact - 1e-6, MID_16G, tmp_path) is None
    assert upgrade.best_offer(exact, MID_16G, tmp_path).model is LARGE_MODEL

    # Exact disk boundary: model.size + DISK_MARGIN
    exact_disk = LARGE_MODEL.size + upgrade.DISK_MARGIN
    assert upgrade.best_offer(14.0, Machine(16 * GIB, None, exact_disk - 1), tmp_path) is None
    assert (
        upgrade.best_offer(14.0, Machine(16 * GIB, None, exact_disk), tmp_path).model is LARGE_MODEL
    )

    # Exact GPU boundary for GPU_MODEL (11 GiB)
    assert (
        upgrade.best_offer(20.0, Machine(16 * GIB, 11 * GIB - 1, 100 * GIB), tmp_path).model
        is LARGE_MODEL
    )
    assert (
        upgrade.best_offer(20.0, Machine(16 * GIB, 11 * GIB, 100 * GIB), tmp_path).model
        is GPU_MODEL
    )


def test_negative_or_zero_machine_values_never_produce_offer(tmp_path):
    for machine in (
        Machine(None, 12 * GIB, 100 * GIB),
        Machine(0, 12 * GIB, 100 * GIB),
        Machine(-16 * GIB, 12 * GIB, 100 * GIB),
        Machine(32 * GIB, -12 * GIB, 0),
        Machine(32 * GIB, 12 * GIB, -1),
    ):
        assert upgrade.best_offer(89.0, machine, tmp_path) is None


def test_tier_of_known_and_unknown_models():
    for model in upgrade.UPGRADE_MODELS:
        tier = upgrade.tier_of(model)
        assert tier is not None and tier.model is model
    assert upgrade.tier_of(DEFAULT_MODEL) is None
    unknown = replace(DEFAULT_MODEL, name="Other", filename="other.gguf")
    assert upgrade.tier_of(unknown) is None


def test_gpu_model_present_blocks_downgrade_to_large_when_disk_too_small_for_best(tmp_path):
    """If GPU_MODEL is already installed and BEST_MODEL doesn't fit on disk, do not offer LARGE."""
    _mark_verified_size(tmp_path, GPU_MODEL)
    # Disk fits LARGE_MODEL and GPU_MODEL, but not BEST_MODEL.
    disk = BEST_MODEL.size + upgrade.DISK_MARGIN - 1
    assert upgrade.best_offer(89.0, Machine(32 * GIB, 12 * GIB, disk), tmp_path) is None


def test_needs_test_skips_when_folder_none_or_non_default_or_upgrade_present(tmp_path):
    assert not upgrade.needs_test(_plan(None), 16 * GIB)
    assert not upgrade.needs_test(_plan(tmp_path, LARGE_MODEL), 16 * GIB)
    assert not upgrade.needs_test(_plan(tmp_path, BEST_MODEL), 32 * GIB)
    _mark_verified_size(tmp_path, LARGE_MODEL)
    assert not upgrade.needs_test(_plan(tmp_path), 16 * GIB)


@pytest.mark.xfail(
    strict=True,
    reason="U7a: needs_test only checks key presence, so corrupt speed wedges forever",
)
@pytest.mark.parametrize("bad_speed", [None, "fast", -5.0, True, []])
def test_needs_test_retries_when_saved_speed_is_corrupt_or_invalid(tmp_path, bad_speed):
    upgrade.save_state(tmp_path, {"tokens_per_second": bad_speed})
    assert upgrade.needs_test(_plan(tmp_path), 16 * GIB)


@pytest.mark.xfail(
    strict=True,
    reason="U7b: needs_test ignores existing answer when tokens_per_second is absent",
)
def test_needs_test_respects_existing_answer_without_speed(tmp_path):
    """Docstring: 'Run the test once, on 16 GB computers ... and have no answer yet.'"""
    upgrade.save_state(tmp_path, {"answer": "no"})
    assert not upgrade.needs_test(_plan(tmp_path), 16 * GIB)


# -- 5. Non-finite floats, 1e309 overflow bypass, and bool type confusion ----------


@pytest.mark.xfail(
    strict=True,
    reason="U5a: 1e309 overflows to float('inf') bypassing json.loads(parse_constant=_finite)",
)
def test_json_float_overflow_1e309_cannot_bypass_finite_check(tmp_path):
    upgrade.state_path(tmp_path).write_text('{"tokens_per_second": 1e309}', encoding="utf-8")
    assert upgrade.should_offer(tmp_path, FAST_32G) is None


@pytest.mark.xfail(
    strict=True,
    reason="U5b: passes() and best_offer() accept float('inf') as a valid speed",
)
def test_passes_and_best_offer_reject_non_finite_speeds(tmp_path):
    for bad in (float("inf"), float("-inf"), float("nan")):
        assert not upgrade.passes(upgrade.TIERS[0], bad, FAST_32G)
        assert upgrade.best_offer(bad, FAST_32G, tmp_path) is None


@pytest.mark.xfail(
    strict=True,
    reason="U5c: bool is an int subclass; passes() accepts True as 1.0 tokens/s",
)
def test_passes_rejects_boolean_speed():
    synthetic_tier = Tier(
        LARGE_MODEL, min_ram=LARGE_MODEL_MIN_RAM, min_gpu_memory=0, speed_factor=10.0
    )
    assert not upgrade.passes(synthetic_tier, True, FAST_32G)


@pytest.mark.xfail(
    strict=True,
    reason="U2a: save_state uses json.dumps(allow_nan=True) and writes invalid Infinity/NaN",
)
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_save_state_rejects_non_finite_floats(tmp_path, bad):
    upgrade.save_state(tmp_path, {"tokens_per_second": 14.0})
    with pytest.raises(ValueError):
        upgrade.save_state(tmp_path, {"tokens_per_second": bad})
    assert upgrade.load_state(tmp_path) == {"tokens_per_second": 14.0}


@pytest.mark.xfail(
    strict=True,
    reason="U2b: record_result accepts non-finite and negative speeds without validation",
)
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), -1.0])
def test_record_result_rejects_non_finite_or_negative_speed(tmp_path, bad):
    with pytest.raises(ValueError):
        upgrade.record_result(tmp_path, SpeedResult(bad))


# -- 6. Filesystem security: missing/RO dirs, symlinks, FIFOs, oversized files -----


def test_missing_nested_folder_loads_empty_and_saves_with_0600(tmp_path):
    nested = tmp_path / "a" / "b" / "models"
    assert upgrade.load_state(nested) == {}
    upgrade.save_state(nested, {"tokens_per_second": 15.0})
    path = upgrade.state_path(nested)
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert upgrade.load_state(nested) == {"tokens_per_second": 15.0}


def test_read_only_folder_still_loads_and_save_raises_permission_error(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("Permission test requires non-root")
    folder = tmp_path / "ro"
    upgrade.save_state(folder, {"tokens_per_second": 16.0})
    folder.chmod(0o500)
    try:
        assert upgrade.load_state(folder) == {"tokens_per_second": 16.0}
        with pytest.raises(PermissionError):
            upgrade.save_state(folder, {"tokens_per_second": 20.0})
    finally:
        folder.chmod(0o700)


def test_save_state_replaces_symlink_without_modifying_target(tmp_path):
    """Atomic replace on POSIX replaces the symlink itself, leaving target untouched."""
    target = tmp_path / "victim.txt"
    target.write_text("do-not-touch", encoding="utf-8")
    models = tmp_path / "models"
    models.mkdir()
    upgrade.state_path(models).symlink_to(target)

    upgrade.save_state(models, {"tokens_per_second": 14.0})
    assert target.read_text(encoding="utf-8") == "do-not-touch"
    assert not upgrade.state_path(models).is_symlink()


@pytest.mark.xfail(
    strict=True,
    reason="U1a: load_state uses Path.read_text() and follows symlinks (no O_NOFOLLOW)",
)
def test_load_state_refuses_symlink(tmp_path):
    secret = tmp_path / "outside.json"
    secret.write_text('{"tokens_per_second": 89.0}', encoding="utf-8")
    models = tmp_path / "models"
    models.mkdir()
    upgrade.state_path(models).symlink_to(secret)
    assert upgrade.load_state(models) == {}


@pytest.mark.xfail(
    strict=True,
    reason="U1b: load_state blocks on a FIFO instead of O_NONBLOCK + S_ISREG rejection",
)
def test_load_state_refuses_fifo_without_blocking(tmp_path):
    fifo = upgrade.state_path(tmp_path)
    os.mkfifo(fifo)

    # Background writer unblocks buggy load_state after 0.1s so the xfail never hangs.
    def _writer():
        time.sleep(0.1)
        try:
            fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            return
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write('{"tokens_per_second": 89.0}')

    thread = threading.Thread(target=_writer, daemon=True)
    thread.start()
    try:
        state = upgrade.load_state(tmp_path)
        assert state == {}
    finally:
        thread.join(timeout=1.0)


@pytest.mark.xfail(
    strict=True,
    reason="U1c: load_state has no file size cap and reads arbitrarily large JSON files",
)
def test_load_state_rejects_oversized_state_file(tmp_path):
    huge = json.dumps({"tokens_per_second": 89.0, "pad": "A" * (128 * 1024)})
    upgrade.state_path(tmp_path).write_text(huge, encoding="utf-8")
    assert upgrade.load_state(tmp_path) == {}


# -- 7. Concurrent upgrade races ---------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    reason="U3: save_state shares one fixed speed-test.tmp and races under concurrency",
)
def test_concurrent_save_state_calls_never_fail_or_corrupt(tmp_path):
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker(worker_id: int) -> None:
        barrier.wait()
        for step in range(25):
            try:
                upgrade.save_state(
                    tmp_path,
                    {"tokens_per_second": float(10 + worker_id), "step": step},
                )
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert errors == []
    final = upgrade.load_state(tmp_path)
    assert isinstance(final.get("tokens_per_second"), float)


# -- 8. Hostile / malformed measure_speed responses and clock anomalies ------------


def test_measure_speed_raises_on_http_error_and_invalid_json():
    def err_handler(request):
        return httpx.Response(503, text="overloaded")

    client = httpx.Client(transport=httpx.MockTransport(err_handler))
    with pytest.raises(httpx.HTTPStatusError):
        measure_speed("http://127.0.0.1:8080/v1", seconds=1.0, warmup=0.0, client=client)

    def bad_json_handler(request):
        return httpx.Response(200, content=b"{not-json")

    client2 = httpx.Client(transport=httpx.MockTransport(bad_json_handler))
    with pytest.raises(ValueError):
        measure_speed("http://127.0.0.1:8080/v1", seconds=1.0, warmup=0.0, client=client2)


def test_measure_speed_ignores_bidi_and_control_chars_in_response_text():
    clock = StepClock([0.0, 0.0, 0.0, 2.0, 5.0])

    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "\u202e\x00\x1b[31mFAKE_SPEED"}}],
                "usage": {"completion_tokens": 32},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = measure_speed(
        "http://127.0.0.1:8080/v1", seconds=1.0, warmup=0.0, client=client, clock=clock
    )
    assert math.isclose(result.tokens_per_second, 16.0)


@pytest.mark.xfail(
    strict=True,
    reason="U8a: _completion_tokens raises AttributeError on malformed JSON structures",
)
@pytest.mark.parametrize(
    "raw_body",
    [
        b"[]",
        b'"ok"',
        b"42",
        b"null",
        b'{"usage": "not-a-dict"}',
        b'{"usage": [1, 2], "timings": "bad"}',
        b'{"timings": 123}',
    ],
)
def test_measure_speed_rejects_malformed_json_structure_with_value_error(raw_body):
    clock = StepClock([0.0, 0.0, 0.0, 1.0, 2.0])

    def handler(request):
        return httpx.Response(
            200,
            content=raw_body,
            headers={"content-type": "application/json"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError):
        measure_speed(
            "http://127.0.0.1:8080/v1", seconds=1.0, warmup=0.0, client=client, clock=clock
        )


@pytest.mark.xfail(
    strict=True,
    reason="U8b: _completion_tokens accepts negative/bool counts or crashes on 1e309",
)
@pytest.mark.parametrize(
    "raw_body",
    [
        b'{"usage": {"completion_tokens": -64}}',
        b'{"usage": {"completion_tokens": true}}',
        b'{"usage": {"completion_tokens": 1e309}}',
        b'{"timings": {"predicted_n": -10}}',
    ],
)
def test_measure_speed_rejects_hostile_token_counts_with_value_error(raw_body):
    clock = StepClock([0.0, 0.0, 0.0, 1.0, 2.0])

    def handler(request):
        return httpx.Response(
            200,
            content=raw_body,
            headers={"content-type": "application/json"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError):
        measure_speed(
            "http://127.0.0.1:8080/v1", seconds=1.0, warmup=0.0, client=client, clock=clock
        )


@pytest.mark.xfail(
    strict=True,
    reason="U9: measure_speed does not guard against backwards/negative step duration",
)
def test_measure_speed_handles_non_monotonic_clock_without_inflated_speed():
    # Call 1: took=2.0s (64 tok -> 32 tok/s). Call 2: clock jumps back (took=-1.9s),
    # which on origin/main shrinks spent to 0.1s and inflates speed to 1280 tok/s!
    clock = StepClock([0.0, 0.0, 0.0, 2.0, 2.0, 2.0, 0.1, 10.0])

    def handler(request):
        return httpx.Response(200, json={"usage": {"completion_tokens": 64}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = measure_speed(
        "http://127.0.0.1:8080/v1", seconds=5.0, warmup=0.0, client=client, clock=clock
    )
    assert math.isfinite(result.tokens_per_second) and 0.0 <= result.tokens_per_second <= 32.0
