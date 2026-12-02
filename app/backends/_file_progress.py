"""How far one file run has got, from the engine to whoever started it.

A file run has three stretches: decoding the file, finding the speakers (when
asked for) and recognising the speech. Each reports how far it is *within
itself*, from 0 to 1, with the name of the stretch. The receiver turns that
into one bar; nothing here knows about weights or the window.

The callback is process-wide, like the model-download one: the worker process
sets it to push the report over its pipe, an in-process backend sets it to the
file handler directly. A callback that raises is dropped, and never fails a
run: progress is a courtesy, the transcript is the job.
"""

from __future__ import annotations

from typing import Callable, Optional

_callback: Optional[Callable[[str, float], None]] = None


def set_file_progress_callback(callback: Optional[Callable[[str, float], None]]) -> None:
    global _callback
    _callback = callback


def report_file_progress(stage: str, fraction: float) -> None:
    callback = _callback
    if callback is None:
        return
    try:
        callback(str(stage), max(0.0, min(1.0, float(fraction))))
    except Exception:
        return
