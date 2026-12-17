"""The level loop sleeps in idle and wakes at once when recording starts."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from app.server import runtime as runtime_module
from app.server.runtime import Runtime


def test_level_loop_waits_for_recording_and_wakes_at_once(monkeypatch):
    emitted = []

    class FakeBus:
        def emit(self, name, payload):
            if name == "level":
                emitted.append(payload)

    monkeypatch.setattr(runtime_module, "bus", FakeBus())
    rt = Runtime(config=object())
    reads = []

    def current_input_level():
        reads.append(1)
        return 0.25

    rt.state_manager = SimpleNamespace(
        audio_recorder=SimpleNamespace(current_input_level=current_input_level)
    )
    rt._last_state = "idle"
    thread = threading.Thread(target=rt._level_loop, daemon=True)
    thread.start()
    try:
        time.sleep(0.15)
        assert emitted == []
        assert reads == []

        # The poll loop sets the state and wakes the sleeping level thread.
        rt._last_state = "recording"
        woke = time.monotonic()
        rt._level_wake.set()
        deadline = time.monotonic() + 1.0
        while not emitted and time.monotonic() < deadline:
            time.sleep(0.005)
        assert emitted, "recording did not produce a level event"
        assert time.monotonic() - woke < 0.5

        rt._last_state = "idle"
        time.sleep(0.12)
        before = len(emitted)
        time.sleep(0.15)
        assert len(emitted) == before
    finally:
        rt.shutdown()
        thread.join(timeout=1.0)
    assert not thread.is_alive()
