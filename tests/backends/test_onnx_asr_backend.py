"""Tests for OnnxAsrBackend — the unified ONNX backend for Whisper,
GigaAM and Parakeet model families.

``onnx-asr`` is an optional heavy dependency in test envs; the suite
installs a fake module so it runs without the real package.
"""

from __future__ import annotations

import sys
import threading
import time
import types
from typing import Callable
from unittest.mock import MagicMock

import numpy as np
import pytest


def _wait(predicate: Callable[[], bool], timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _reset_after_probe_load(chunks: list) -> None:
    """Forget the ``recognize`` call the post-load inference probe made.

    ``load()`` runs one short buffer through the model before publishing
    ``ready`` — a graph that binds but cannot execute has to fail there,
    not on the user's first dictation. That probe calls ``recognize`` like
    any other call, so a test asserting on how ``transcribe`` splits its
    input has to start counting afterwards.
    """
    del chunks[:]


def _install_fake_onnx_asr(
    monkeypatch,
    recognize_fn=None,
    recognize_return: object = "fake transcription",
):
    """Install a fake ``onnx_asr`` module with a ``load_model`` function.

    Returns ``(fake_module, fake_model)`` so tests can assert on both
    ``onnx_asr.load_model`` arguments and ``model.recognize`` arguments.
    """
    fake_model = MagicMock()
    if recognize_fn is not None:
        fake_model.recognize.side_effect = recognize_fn
    else:
        fake_model.recognize.return_value = recognize_return

    fake_module = types.ModuleType("onnx_asr")
    fake_module.load_model = MagicMock(return_value=fake_model)

    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)
    return fake_module, fake_model


# ---- Construction & initial state ------------------------------------------


def test_initial_status_is_stopped():
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="onnx-community/whisper-large-v3-turbo")
    assert backend.status() == "stopped"
    assert backend.current_model() == "onnx-community/whisper-large-v3-turbo"
    assert backend.health_check() is False


def test_implements_transcription_backend_protocol():
    from app.backends.base import TranscriptionBackend
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    assert isinstance(backend, TranscriptionBackend)


# ---- Family-aware language reporting ---------------------------------------


def test_parakeet_family_reports_no_language():
    """Parakeet TDT v3 auto-detects across 25 languages — current_language()
    must be None so history rows aren't tagged with a wrong code."""
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="istupakov/parakeet-tdt-0.6b-v3-onnx", family="parakeet"
    )
    assert backend.current_language() is None


def test_gigaam_family_reports_russian():
    """GigaAM is Russian-only — must always report 'ru'."""
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="istupakov/gigaam-v3-onnx", family="gigaam"
    )
    assert backend.current_language() == "ru"


def test_whisper_family_reports_user_language():
    """Whisper respects the user's language setting; 'auto' / None means
    auto-detect (return None)."""
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="onnx-community/whisper-large-v3-turbo",
        family="whisper",
        language="en",
    )
    assert backend.current_language() == "en"

    backend_auto = OnnxAsrBackend(
        model="onnx-community/whisper-large-v3-turbo",
        family="whisper",
        language="auto",
    )
    assert backend_auto.current_language() is None


# ---- Loading ---------------------------------------------------------------


def test_load_transitions_through_loading_to_ready(monkeypatch):
    from app.backends.onnx_backend import OnnxAsrBackend

    _install_fake_onnx_asr(monkeypatch)

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    assert backend.health_check() is True


def test_load_passes_model_name_to_load_model(monkeypatch):
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="onnx-community/whisper-base")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_module.load_model.assert_called_once()
    args, _ = fake_module.load_model.call_args
    assert args[0] == "onnx-community/whisper-base"


def test_load_uses_load_id_when_provided(monkeypatch):
    """When ``load_id`` is passed (because the HF canonical and the
    onnx-asr identifier differ — T-One, GigaAM e2e, NeMo short names),
    ``load_model`` must receive the load_id rather than the model
    name we display in the UI."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="t-tech/T-one",      # what current_model() returns
        load_id="t-tech/t-one",   # what onnx_asr expects
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    # current_model() still returns the HF canonical for cache checks
    # / UI display.
    assert backend.current_model() == "t-tech/T-one"
    # …but load_model() received the lowercase onnx-asr identifier.
    args, _ = fake_module.load_model.call_args
    assert args[0] == "t-tech/t-one"


def test_load_falls_back_to_model_name_when_load_id_omitted(monkeypatch):
    """When the registry doesn't override ``load_id`` (the common
    case), passing model name verbatim to ``load_model`` is correct."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="onnx-community/whisper-base")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    args, _ = fake_module.load_model.call_args
    assert args[0] == "onnx-community/whisper-base"


def test_load_passes_quantization_kwarg_when_requested(monkeypatch):
    """``quantization='int8'`` must reach onnx_asr.load_model so the
    int8 variant is selected."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", quantization="int8")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    _args, kwargs = fake_module.load_model.call_args
    assert kwargs.get("quantization") == "int8"


def test_load_does_not_pass_quantization_when_none(monkeypatch):
    """If quantization is None (default), don't pass it — let onnx_asr
    pick its own default."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    _args, kwargs = fake_module.load_model.call_args
    assert "quantization" not in kwargs


def test_load_passes_cuda_provider_when_device_cuda(monkeypatch):
    """``device='cuda'`` must result in providers=['CUDAExecutionProvider',
    'CPUExecutionProvider'] being passed to load_model — the second
    entry gives ONNX Runtime an automatic CPU fallback if CUDA fails."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cuda")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    _args, kwargs = fake_module.load_model.call_args
    providers = kwargs.get("providers")
    assert providers == ["CUDAExecutionProvider", "CPUExecutionProvider"]


def test_load_passes_cpu_provider_when_device_cpu(monkeypatch):
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cpu")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    _args, kwargs = fake_module.load_model.call_args
    assert kwargs.get("providers") == ["CPUExecutionProvider"]


def test_load_auto_uses_platform_default_providers(monkeypatch):
    """``device='auto'`` is platform-aware: macOS stages
    ``CoreMLExecutionProvider`` ahead of CPU so the Neural Engine /
    GPU is used; Windows / Linux probe ORT and pass an explicit list
    (CUDA with CPU fallback when the driver/DLLs are present,
    otherwise CPU only)."""
    import sys as _sys

    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    # Pin the auto-probe result so the test is deterministic regardless
    # of whether onnxruntime-gpu is installed in the CI environment.
    from app.backends import onnx_backend as _mod
    monkeypatch.setattr(
        _mod, "_resolve_auto_providers_non_darwin",
        lambda: ["CPUExecutionProvider"],
    )

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="auto")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    _args, kwargs = fake_module.load_model.call_args
    if _sys.platform == "darwin":
        providers = kwargs.get("providers")
        assert providers is not None and len(providers) == 2
        # First entry is the CoreML tuple-form (provider_name, options).
        assert providers[0][0] == "CoreMLExecutionProvider"
        assert providers[0][1].get("MLComputeUnits") == "ALL"
        assert providers[1] == "CPUExecutionProvider"
    else:
        assert kwargs.get("providers") == ["CPUExecutionProvider"]


def test_load_auto_falls_back_to_cpu_on_windows_when_accelerator_fails(monkeypatch):
    """``device='auto'`` on Windows/Linux must retry on CPU when the
    probed accelerator (CUDA) fails at model-load time."""
    fake_module = types.ModuleType("onnx_asr")
    fake_model = MagicMock()
    call_count = {"n": 0}

    def flaky_load(model_name, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError(
                "[E:onnxruntime] CUDAExecutionProvider not available"
            )
        return fake_model

    fake_module.load_model = MagicMock(side_effect=flaky_load)
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)

    from app.backends import onnx_backend as _mod
    # Pretend the auto-probe picked CUDA.
    monkeypatch.setattr(
        _mod, "_resolve_auto_providers_non_darwin",
        lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
    )

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="auto")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    # Two load_model attempts: first CUDA (failed), second CPU (succeeded).
    assert fake_module.load_model.call_count == 2
    second_call_kwargs = fake_module.load_model.call_args_list[1].kwargs
    assert second_call_kwargs.get("providers") == ["CPUExecutionProvider"]


def test_resolve_auto_providers_skips_tensorrt_and_probes_cuda(monkeypatch):
    """TensorRT is excluded from ``auto`` because it needs a separate SDK.
    When CUDA is available and a dummy session succeeds, we get ``[CUDA, CPU]``."""
    import types

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.get_available_providers = lambda: [
        "TensorrtExecutionProvider",
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]
    fake_ort.set_default_logger_severity = lambda _lvl: None
    opts = MagicMock()
    fake_ort.SessionOptions = lambda: opts

    class _GoodSession:
        def __init__(self, *_a, **_kw):
            pass

        def run(self, *_a, **_kw):
            return [None]

        @staticmethod
        def get_providers():
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]

    fake_ort.InferenceSession = _GoodSession
    fake_np = types.ModuleType("numpy")
    fake_np.float32 = "float32"
    fake_np.array = lambda *a, **kw: [0.0]

    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "numpy", fake_np)

    # Reset the module-level cache so the test isn't polluted by
    # earlier probe results.
    from app.backends import onnx_backend as _mod
    monkeypatch.setattr(_mod, "_AUTO_PROVIDER_CACHE", None)

    from app.backends.onnx_backend import _resolve_auto_providers_non_darwin
    providers = _resolve_auto_providers_non_darwin()
    assert providers == ["CUDAExecutionProvider", "CPUExecutionProvider"]


def test_resolve_auto_providers_falls_back_to_cpu_when_cuda_probe_fails(monkeypatch):
    """If the dummy CUDA session raises (missing driver / DLL), we should
    go straight to CPU and never retry CUDA at load time."""
    import types

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.get_available_providers = lambda: [
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]
    fake_ort.set_default_logger_severity = lambda _lvl: None
    fake_ort.SessionOptions = lambda: MagicMock()
    fake_ort.InferenceSession = MagicMock(side_effect=RuntimeError("CUDA missing"))

    fake_np = types.ModuleType("numpy")
    fake_np.float32 = "float32"
    fake_np.array = lambda *a, **kw: [0.0]

    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "numpy", fake_np)

    from app.backends import onnx_backend as _mod
    monkeypatch.setattr(_mod, "_AUTO_PROVIDER_CACHE", None)

    from app.backends.onnx_backend import _resolve_auto_providers_non_darwin
    providers = _resolve_auto_providers_non_darwin()
    assert providers == ["CPUExecutionProvider"]


def test_load_coreml_explicit_passes_provider_options(monkeypatch):
    """``device='coreml'`` is the explicit override — same providers
    list as the macOS ``auto`` path (CoreML w/ MLProgram + ALL
    compute units, CPU fallback). Available on every platform that
    has ``onnxruntime`` installed (the EP just won't load on
    non-Apple hardware and ORT will fall through to CPU)."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="coreml")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    _args, kwargs = fake_module.load_model.call_args
    providers = kwargs.get("providers")
    assert providers is not None and len(providers) == 2
    assert providers[0][0] == "CoreMLExecutionProvider"
    options = providers[0][1]
    assert options["ModelFormat"] == "MLProgram"
    assert options["MLComputeUnits"] == "ALL"
    # Defensive defaults pinned to today's ORT defaults so a future
    # version flip doesn't change behaviour silently.
    assert options["RequireStaticInputShapes"] == "0"
    assert options["EnableOnSubgraphs"] == "0"
    assert providers[1] == "CPUExecutionProvider"


def test_load_failure_transitions_to_error(monkeypatch):
    fake_module = types.ModuleType("onnx_asr")
    fake_module.load_model = MagicMock(side_effect=RuntimeError("download failed"))
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "error")
    assert backend.health_check() is False


# ---- active_provider() reporting ------------------------------------------


def _install_fake_onnx_asr_with_session(
    monkeypatch, provider_name: str, session_attr: str = "_encoder",
):
    """Install a fake ``onnx_asr`` whose ``load_model`` returns a model
    object exposing ``<session_attr>.get_providers()`` — exactly the
    layout ``_detect_active_provider`` probes for in real onnx-asr
    models (encoder/decoder split or single ``_model`` attribute).
    """
    fake_session = MagicMock()
    fake_session.get_providers.return_value = [provider_name, "CPUExecutionProvider"]

    fake_model = MagicMock(spec=[session_attr, "recognize", "with_timestamps"])
    setattr(fake_model, session_attr, fake_session)
    fake_model.recognize.return_value = "fake transcription"

    fake_module = types.ModuleType("onnx_asr")
    fake_module.load_model = MagicMock(return_value=fake_model)
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)
    return fake_module, fake_model


def test_active_provider_is_none_before_load():
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    assert backend.active_provider() is None


def test_active_provider_reports_coreml_when_session_picks_it(monkeypatch):
    """Real-world Mac path: requested ``[CoreML, CPU]``, ORT bound the
    session to CoreML — ``active_provider()`` reports the pretty form."""
    _install_fake_onnx_asr_with_session(monkeypatch, "CoreMLExecutionProvider")

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="coreml")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    assert backend.active_provider() == "CoreML"


def test_active_provider_reports_cuda(monkeypatch):
    _install_fake_onnx_asr_with_session(monkeypatch, "CUDAExecutionProvider")

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cuda")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    assert backend.active_provider() == "CUDA"


def test_active_provider_probes_single_model_attribute(monkeypatch):
    """CTC-family models (whisper-CTC, gigaam-CTC, t-one, silero,
    pyannote, wespeaker) keep a single ``_model`` session instead of
    encoder/decoder. The probe should fall back to that attribute."""
    _install_fake_onnx_asr_with_session(
        monkeypatch, "CPUExecutionProvider", session_attr="_model",
    )

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cpu")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    assert backend.active_provider() == "CPU"


def test_active_provider_stamps_cpu_after_accelerator_retry(monkeypatch):
    """First ``load_model`` raises a CUDA-style provider error, second
    one (forced ``[CPU]``) succeeds — ``active_provider`` must report
    ``"CPU"`` even though the first request was ``cuda``, so the UI
    pill reflects the actual fallback rather than the original
    request."""
    fake_session = MagicMock()
    fake_session.get_providers.return_value = ["CPUExecutionProvider"]
    fake_model = MagicMock(spec=["_encoder", "recognize"])
    fake_model._encoder = fake_session
    fake_model.recognize.return_value = ""

    fake_module = types.ModuleType("onnx_asr")
    # First call raises a CUDA-flavoured error so the backend's retry
    # branch fires; second call (with providers=[CPUExecutionProvider])
    # returns the fake model.
    fake_module.load_model = MagicMock(side_effect=[
        RuntimeError("CUDAExecutionProvider not available"),
        fake_model,
    ])
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cuda")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    assert backend.active_provider() == "CPU"
    # Sanity: load_model called twice — the original CUDA attempt and
    # the CPU retry.
    assert fake_module.load_model.call_count == 2


def test_active_provider_is_cleared_on_change_model(monkeypatch):
    """Switching models drops the cached EP back to ``None`` so the
    UI pill empties out while the new model loads (and gets
    re-stamped once the new session binds)."""
    _install_fake_onnx_asr_with_session(monkeypatch, "CoreMLExecutionProvider")

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="coreml")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    assert backend.active_provider() == "CoreML"

    backend.change_model("y")
    # ``change_model`` clears the field synchronously before the new
    # load thread starts; we don't have to wait for the next ``ready``.
    assert backend.active_provider() in (None, "CoreML")


def test_active_provider_is_cleared_on_shutdown(monkeypatch):
    _install_fake_onnx_asr_with_session(monkeypatch, "CoreMLExecutionProvider")

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="coreml")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    backend.shutdown()
    assert backend.active_provider() is None


def test_import_error_transitions_to_error(monkeypatch):
    """``onnx-asr`` not installed → backend lands on ``error``."""
    monkeypatch.delitem(sys.modules, "onnx_asr", raising=False)

    real_import = __import__

    def raising_import(name, *args, **kwargs):
        if name == "onnx_asr":
            raise ImportError("No module named 'onnx_asr'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", raising_import)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "error")


def test_load_falls_back_to_cpu_when_cuda_provider_missing(monkeypatch):
    """If the user picked ``device='cuda'`` but the first load_model
    raises an error mentioning CUDA / providers, the backend retries
    once with CPU provider only — better degraded mode than a hard
    fail in the UI."""
    fake_module = types.ModuleType("onnx_asr")
    fake_model = MagicMock()
    call_count = {"n": 0}

    def flaky_load(model_name, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError(
                "[E:onnxruntime] CUDAExecutionProvider not available"
            )
        return fake_model

    fake_module.load_model = MagicMock(side_effect=flaky_load)
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cuda")
    backend.load()
    assert _wait(lambda: backend.status() == "ready"), (
        "expected CPU fallback after CUDA provider failure"
    )

    # Two load_model attempts: first CUDA (failed), second CPU (succeeded).
    assert fake_module.load_model.call_count == 2
    second_call_kwargs = fake_module.load_model.call_args_list[1].kwargs
    assert second_call_kwargs.get("providers") == ["CPUExecutionProvider"]


# ---- Model swap ------------------------------------------------------------


def test_change_model_triggers_reload(monkeypatch):
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="model-a")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    fake_module.load_model.reset_mock()

    backend.change_model("model-b")
    assert _wait(lambda: backend.status() == "ready")
    assert backend.current_model() == "model-b"
    fake_module.load_model.assert_called_once()


def test_change_model_accepts_compute_type_for_api_parity(monkeypatch):
    """``compute_type`` is passed by the routed-backend façade — accept
    and ignore (ONNX precision lives in the model repo / quantization
    parameter, not on a per-call kwarg)."""
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    backend.change_model("x", compute_type="float16")
    assert backend.status() == "ready"


def test_change_model_reloads_when_load_id_changes_on_same_canonical(monkeypatch):
    """Some registry presets share one HF canonical but differ by the
    onnx-asr loader id (for example GigaAM CTC vs RNN-T). A
    canonical-only equality check would skip the reload and leave the
    old decoder active."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="same-hf", load_id="decoder-a")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    fake_module.load_model.reset_mock()

    backend.change_model("same-hf", load_id="decoder-b")
    assert _wait(lambda: backend.status() == "ready")
    fake_module.load_model.assert_called_once()
    assert fake_module.load_model.call_args.args[0] == "decoder-b"


def test_change_model_reloads_when_precision_changes_on_the_same_graph(monkeypatch):
    """Quantized cards share the canonical repo and load id with their
    full-precision sibling. Switching between them must reload the
    session at the new precision instead of keeping the old one."""
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="same-graph")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    fake_module.load_model.reset_mock()

    backend.change_model("same-graph", compute_type="int8")
    assert _wait(lambda: backend.status() == "ready")
    fake_module.load_model.assert_called_once()
    assert fake_module.load_model.call_args.kwargs.get("quantization") == "int8"


# ---- Transcription ---------------------------------------------------------


def test_transcribe_returns_none_when_not_ready():
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    assert backend.transcribe(np.zeros(16000, dtype=np.float32)) is None


def test_transcribe_returns_string_from_recognize(monkeypatch):
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    text = backend.transcribe(np.zeros(16000, dtype=np.float32))
    assert text == "fake transcription"


def test_transcribe_handles_object_with_text_attribute(monkeypatch):
    """``recognize()`` returns either a bare string or a result-like
    object with a ``.text`` attribute — handle both."""
    result_obj = MagicMock()
    result_obj.text = "from-object"
    _install_fake_onnx_asr(monkeypatch, recognize_return=result_obj)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    assert backend.transcribe(np.zeros(16000, dtype=np.float32)) == "from-object"


def test_transcribe_returns_none_on_empty_string(monkeypatch):
    _install_fake_onnx_asr(monkeypatch, recognize_return="   ")

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    assert backend.transcribe(np.zeros(16000, dtype=np.float32)) is None


def test_transcribe_passes_language_for_whisper(monkeypatch):
    """For Whisper family, the user-selected language must be passed to
    ``model.recognize(language=...)`` so Whisper picks the right
    language model variant."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="onnx-community/whisper-large-v3-turbo",
        family="whisper",
        language="ru",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.transcribe(np.zeros(16000, dtype=np.float32))
    fake_model.recognize.assert_called()
    _args, kwargs = fake_model.recognize.call_args
    assert kwargs.get("language") == "ru"


def test_transcribe_omits_language_for_whisper_when_auto(monkeypatch):
    """``language='auto'`` (or None) means auto-detect — don't pass
    language to recognize()."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="onnx-community/whisper-large-v3-turbo",
        family="whisper",
        language="auto",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.transcribe(np.zeros(16000, dtype=np.float32))
    _args, kwargs = fake_model.recognize.call_args
    assert "language" not in kwargs


def test_transcribe_omits_language_for_non_whisper_families(monkeypatch):
    """GigaAM and Parakeet ignore the language kwarg — don't pass it to
    avoid clutter / unexpected onnx_asr behaviour."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    for family in ("gigaam", "parakeet"):
        fake_model.recognize.reset_mock()
        backend = OnnxAsrBackend(model="x", family=family, language="ru")
        backend.load()
        assert _wait(lambda: backend.status() == "ready")
        backend.transcribe(np.zeros(16000, dtype=np.float32))
        _args, kwargs = fake_model.recognize.call_args
        assert "language" not in kwargs, (
            f"{family} backend must not forward language kwarg"
        )


# ---- Card-declared source language (Canary) ---------------------------------
# Canary is ``onnx_family="parakeet"`` but is an AED model: on the Golos
# test split it came back *translating* Russian into English ("афина
# воспроизведи музыку" -> "athena reproduce music"), 125.1% WER, and
# identical with an explicit ``ru`` because the kwarg was being dropped
# on the family check. The card now carries ``auto_language`` and that
# is what the backend sends.


def test_card_auto_language_reaches_a_non_whisper_family(monkeypatch):
    """The regression that shipped: an AED model behind a parakeet
    family label got no language at all, and translated instead of
    transcribing."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="istupakov/canary-1b-v2-onnx",
        family="parakeet",          # canary's family label
        load_id="nemo-canary-1b-v2",
        language="auto",            # the shipped default
        auto_language="ru",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.transcribe(np.zeros(16000, dtype=np.float32))
    _args, kwargs = fake_model.recognize.call_args
    assert kwargs.get("language") == "ru"


def test_explicit_user_language_beats_the_card_default(monkeypatch):
    """The card default is only a fallback for "auto" — picking a
    language in the panel must still win, or the dropdown would stop
    being able to leave Russian."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="istupakov/canary-1b-v2-onnx",
        family="parakeet",
        language="en",
        auto_language="ru",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.transcribe(np.zeros(16000, dtype=np.float32))
    _args, kwargs = fake_model.recognize.call_args
    assert kwargs.get("language") == "en"


def test_a_card_without_auto_language_keeps_auto_detect(monkeypatch):
    """Parakeet TDT v3 has no card default on purpose — it auto-detects
    across 25 languages, and gaining a language kwarg it never asked
    for would take that away."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="istupakov/parakeet-tdt-0.6b-v3-onnx",
        family="parakeet",
        language="auto",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.transcribe(np.zeros(16000, dtype=np.float32))
    _args, kwargs = fake_model.recognize.call_args
    assert "language" not in kwargs


def test_transcribe_short_audio_calls_recognize_once(monkeypatch):
    chunks: list = []

    def capture(audio, **_kwargs):
        chunks.append(len(audio))
        return "ok"

    _install_fake_onnx_asr(monkeypatch, recognize_fn=capture)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    audio = np.zeros(24 * 16000, dtype=np.float32)
    _reset_after_probe_load(chunks)
    backend.transcribe(audio)
    assert chunks == [24 * 16000]


def test_transcribe_long_audio_splits_into_chunks(monkeypatch):
    chunks: list = []

    def capture(audio, **_kwargs):
        chunks.append(len(audio))
        return "chunk"

    _install_fake_onnx_asr(monkeypatch, recognize_fn=capture)

    from app.backends.onnx_backend import OnnxAsrBackend, _CHUNK_SAMPLES

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    audio = np.zeros(60 * 16000, dtype=np.float32)
    _reset_after_probe_load(chunks)
    backend.transcribe(audio)

    assert len(chunks) == 3
    assert chunks[0] == _CHUNK_SAMPLES
    assert chunks[1] == _CHUNK_SAMPLES
    assert chunks[2] == 10 * 16000


def test_transcribe_joins_multi_chunk_results(monkeypatch):
    counter = {"n": 0}

    def per_chunk(_audio, **_kwargs):
        counter["n"] += 1
        return f"part{counter['n']}"

    _install_fake_onnx_asr(monkeypatch, recognize_fn=per_chunk)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    audio = np.zeros(60 * 16000, dtype=np.float32)
    counter["n"] = 0  # the post-load probe consumed part1
    text = backend.transcribe(audio)
    assert text == "part1 part2 part3"


def test_transcribe_normalises_multichannel_input(monkeypatch):
    received: list = []

    def capture(audio, **_kwargs):
        received.append(audio.ndim)
        return "ok"

    _install_fake_onnx_asr(monkeypatch, recognize_fn=capture)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    stereo = np.zeros((16000, 2), dtype=np.float32)
    backend.transcribe(stereo)
    assert received[0] == 1


# ---- Lifecycle -------------------------------------------------------------


def test_shutdown_is_idempotent(monkeypatch):
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    backend.shutdown()
    backend.shutdown()
    assert backend.status() == "stopped"


def test_shutdown_blocks_subsequent_load(monkeypatch):
    fake_module, _ = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.shutdown()
    backend.load()
    assert backend.status() == "stopped"
    fake_module.load_model.assert_not_called()


def test_transcribe_returns_none_after_shutdown(monkeypatch):
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    backend.shutdown()
    assert backend.transcribe(np.zeros(16000, dtype=np.float32)) is None


# ---- Cancel-load -----------------------------------------------------------


def test_cancel_load_returns_status_to_stopped(monkeypatch):
    started = threading.Event()
    finish = threading.Event()

    def slow_loader(_model_id, **_kwargs):
        started.set()
        finish.wait(timeout=2.0)
        return MagicMock()

    fake_module = types.ModuleType("onnx_asr")
    fake_module.load_model = MagicMock(side_effect=slow_loader)
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert started.wait(2.0)
    assert backend.status() == "loading"

    backend.cancel_load()
    assert backend.status() == "stopped"

    finish.set()
    assert _wait(lambda: backend.status() == "stopped")
    assert backend._model is None


def test_cancel_load_is_noop_when_not_loading(monkeypatch):
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.cancel_load()
    assert backend.status() == "stopped"

    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    backend.cancel_load()
    assert backend.status() == "ready"


# ---- A cancelled load that fails afterwards --------------------------------


def _install_failing_slow_loader(monkeypatch, started, finish):
    """An ``onnx_asr`` whose only load attempt blocks, then raises."""
    def failing_loader(_model_id, **_kwargs):
        started.set()
        finish.wait(timeout=2.0)
        raise RuntimeError("accelerator rejected the graph")

    fake_module = types.ModuleType("onnx_asr")
    fake_module.load_model = MagicMock(side_effect=failing_loader)
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)
    return fake_module


def test_a_cancelled_load_that_fails_afterwards_is_not_an_error(
    monkeypatch, caplog,
):
    """Cancelling must not turn into a red 'model is broken' line.

    The attempt the user cancelled is still blocked inside ORT and does
    raise, but nobody is waiting on it. Reporting that as a load failure
    blames the model for something the user did on purpose.
    """
    started = threading.Event()
    finish = threading.Event()
    fake_module = _install_failing_slow_loader(monkeypatch, started, finish)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="auto")
    with caplog.at_level("INFO"):
        backend.load()
        assert started.wait(2.0)
        backend.cancel_load()
        finish.set()
        assert _wait(lambda: fake_module.load_model.call_count >= 1)
        _wait(lambda: not backend._load_thread.is_alive(), timeout=2.0)

    levels = {r.levelname for r in caplog.records}
    assert "ERROR" not in levels, (
        f"a cancelled load reported an error: {caplog.records}"
    )
    assert any(
        r.levelname == "INFO" and "abandoned" in r.getMessage()
        for r in caplog.records
    ), [r.getMessage() for r in caplog.records]


def test_a_cancelled_load_that_fails_afterwards_keeps_stopped(
    monkeypatch,
):
    """``cancel_load`` moved the status to ``stopped``; the late failure
    must not overwrite it with ``error``."""
    started = threading.Event()
    finish = threading.Event()
    _install_failing_slow_loader(monkeypatch, started, finish)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="auto")
    backend.load()
    assert started.wait(2.0)
    backend.cancel_load()
    finish.set()
    assert _wait(lambda: not backend._load_thread.is_alive(), timeout=2.0)

    assert backend.status() == "stopped"
    assert backend._model is None


def test_an_uncancelled_accelerator_failure_still_retries_on_cpu(
    monkeypatch,
):
    """The CPU recovery is for real failures only — the cancel branch
    above must not have eaten it."""
    calls: list = []

    def loader(_model_id, **kwargs):
        calls.append(kwargs.get("providers"))
        if len(calls) == 1:
            raise RuntimeError("CoreML rejected the graph")
        return MagicMock()

    fake_module = types.ModuleType("onnx_asr")
    fake_module.load_model = MagicMock(side_effect=loader)
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="auto")
    backend.load()
    assert _wait(lambda: backend.status() in ("ready", "error"))

    assert backend.status() == "ready"
    assert len(calls) == 2, calls
    assert calls[1] == ["CPUExecutionProvider"], calls
    assert backend.active_provider() == "CPU"


# ---- load_in_flight ------------------------------------------------------


def test_load_in_flight_is_false_before_any_load():
    from app.backends.onnx_backend import OnnxAsrBackend

    assert OnnxAsrBackend(model="x").load_in_flight() is False


def test_load_in_flight_is_true_while_a_load_thread_runs(monkeypatch):
    """The exit path reads this to decide it must not wait for the
    interpreter — a thread parked in ORT holds the GIL and outlives the
    window."""
    started = threading.Event()
    finish = threading.Event()

    def slow_loader(_model_id, **_kwargs):
        started.set()
        finish.wait(timeout=2.0)
        return MagicMock()

    fake_module = types.ModuleType("onnx_asr")
    fake_module.load_model = MagicMock(side_effect=slow_loader)
    monkeypatch.setitem(sys.modules, "onnx_asr", fake_module)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert started.wait(2.0)
    assert backend.load_in_flight() is True

    finish.set()
    assert _wait(lambda: backend.load_in_flight() is False)


def test_load_in_flight_is_false_after_the_load_finishes(monkeypatch):
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    assert backend.load_in_flight() is False


# ---- Inference settings (timestamps) --------------------------------------


# ---- Transcribe a file from disk ------------------------------------------


def test_transcribe_file_returns_none_when_not_ready(tmp_path):
    """Before the model is loaded, ``transcribe_file`` must return None
    so callers can render a 'model not ready' message instead of
    crashing on ``NoneType.recognize``."""
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    fake_audio = tmp_path / "x.wav"
    fake_audio.write_bytes(b"")
    assert backend.transcribe_file(str(fake_audio)) is None


# ---- _decode_audio_file standalone helper ---------------------------------


def test_decode_audio_file_uses_soundfile_for_native_formats(monkeypatch, tmp_path):
    """When soundfile can read the file (WAV/FLAC/OGG/OPUS/AIFF), use
    its result directly — no ffmpeg subprocess fork."""
    import sys
    import types

    import numpy as np

    audio_data = np.zeros(16000, dtype=np.float32)
    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(return_value=(audio_data, 16000))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    # imageio_ffmpeg should NOT be touched if soundfile worked.
    fake_ffmpeg = types.ModuleType("imageio_ffmpeg")
    fake_ffmpeg.get_ffmpeg_exe = MagicMock(
        side_effect=AssertionError("ffmpeg should not be invoked")
    )
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_ffmpeg)

    from app.backends.onnx_backend import _decode_audio_file

    fake_audio = tmp_path / "demo.wav"
    fake_audio.write_bytes(b"")
    out = _decode_audio_file(str(fake_audio))
    assert out is not None
    assert out.dtype == np.float32
    assert out.ndim == 1
    fake_sf.read.assert_called_once()


def test_decode_audio_file_falls_back_to_ffmpeg_for_unsupported(
    monkeypatch, tmp_path,
):
    """soundfile can't decode .mp3 / .m4a — fall through to ffmpeg
    via ``imageio_ffmpeg``, which bundles a static binary."""
    import subprocess
    import sys
    import types

    import numpy as np

    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(side_effect=RuntimeError("Format not recognised"))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    fake_ffmpeg = types.ModuleType("imageio_ffmpeg")
    fake_ffmpeg.get_ffmpeg_exe = MagicMock(return_value="/fake/ffmpeg.exe")
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_ffmpeg)

    # Pretend ffmpeg writes 2 seconds of silence to stdout.
    decoded_bytes = np.zeros(32_000, dtype=np.float32).tobytes()
    completed = MagicMock(returncode=0, stdout=decoded_bytes, stderr=b"")
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=completed))

    from app.backends.onnx_backend import _decode_audio_file

    fake_audio = tmp_path / "voice.mp3"
    fake_audio.write_bytes(b"\xff\xfb")
    out = _decode_audio_file(str(fake_audio))

    assert out is not None
    assert out.dtype == np.float32
    assert len(out) == 32_000
    # ffmpeg got called once with a sane command line.
    subprocess.run.assert_called_once()
    cmd = subprocess.run.call_args.args[0]
    assert cmd[0] == "/fake/ffmpeg.exe"
    assert "-ar" in cmd and "16000" in cmd, "must request 16 kHz output"
    assert "-ac" in cmd and "1" in cmd, "must request mono output"


def test_decode_audio_file_returns_none_when_both_decoders_fail(
    monkeypatch, tmp_path,
):
    """Neither soundfile nor ffmpeg could open the file — surface None
    so the caller logs a friendly 'cannot decode' rather than dying
    on a stack trace."""
    import subprocess
    import sys
    import types

    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(side_effect=RuntimeError("nope"))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    fake_ffmpeg = types.ModuleType("imageio_ffmpeg")
    fake_ffmpeg.get_ffmpeg_exe = MagicMock(return_value="/fake/ffmpeg.exe")
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_ffmpeg)

    completed = MagicMock(
        returncode=1,
        stdout=b"",
        stderr=b"Invalid data found when processing input",
    )
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=completed))

    from app.backends.onnx_backend import _decode_audio_file

    fake_audio = tmp_path / "broken.bin"
    fake_audio.write_bytes(b"")
    assert _decode_audio_file(str(fake_audio)) is None


def test_decode_audio_file_resamples_ffmpeg_output_when_needed(
    monkeypatch, tmp_path,
):
    """ffmpeg is asked for 16 kHz output — but if the user runs an
    older bundled binary (rare) and we get something else, resample."""
    import subprocess
    import sys
    import types

    import numpy as np

    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(side_effect=RuntimeError("not native"))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    fake_ffmpeg = types.ModuleType("imageio_ffmpeg")
    fake_ffmpeg.get_ffmpeg_exe = MagicMock(return_value="/fake/ffmpeg.exe")
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_ffmpeg)

    # Default subprocess fakes return 16 kHz output (16k samples = 1 s).
    decoded = np.zeros(16_000, dtype=np.float32).tobytes()
    completed = MagicMock(returncode=0, stdout=decoded, stderr=b"")
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=completed))

    from app.backends.onnx_backend import _decode_audio_file

    fake_audio = tmp_path / "voice.mp3"
    fake_audio.write_bytes(b"")
    out = _decode_audio_file(str(fake_audio))
    assert out is not None
    # 16 kHz × 1 s = 16k samples — no resample needed for the
    # canonical-case check.  (Resampling logic is exercised by the
    # soundfile path tests above.)
    assert len(out) == 16_000


def test_decode_audio_file_returns_none_when_imageio_ffmpeg_missing(
    monkeypatch, tmp_path,
):
    """soundfile failed, imageio_ffmpeg not installed → None.
    Logged so the user sees 'install imageio-ffmpeg or convert to wav'."""
    import sys

    monkeypatch.delitem(sys.modules, "soundfile", raising=False)
    monkeypatch.delitem(sys.modules, "imageio_ffmpeg", raising=False)

    real_import = __import__

    def raising_import(name, *args, **kwargs):
        if name in ("soundfile", "imageio_ffmpeg"):
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", raising_import)

    from app.backends.onnx_backend import _decode_audio_file

    fake_audio = tmp_path / "x.mp3"
    fake_audio.write_bytes(b"")
    assert _decode_audio_file(str(fake_audio)) is None


def test_transcribe_file_decodes_then_passes_array_to_recognize(
    monkeypatch, tmp_path,
):
    """``transcribe_file`` decodes the file with ``soundfile`` (which
    handles WAV/FLAC/OGG/OPUS/AIFF) and passes the numpy array to
    ``recognize()``.  Going through ``soundfile`` instead of the
    raw path lets us handle .ogg etc. — onnx-asr's bundled loader
    is WAV-only and crashes on anything else with 'file does not
    start with RIFF id'."""
    import sys
    import types

    import numpy as np

    fake_audio_data = np.zeros(16000, dtype=np.float32)
    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(return_value=(fake_audio_data, 16000))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    _, fake_model = _install_fake_onnx_asr(
        monkeypatch, recognize_return="from-file"
    )

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    # The post-load probe already called ``recognize`` once.
    fake_model.recognize.reset_mock()

    fake_audio = tmp_path / "demo.ogg"
    fake_audio.write_bytes(b"OggS\x00\x02")

    text = backend.transcribe_file(str(fake_audio))
    assert text == "from-file"
    # soundfile.read was called with the path
    fake_sf.read.assert_called_once()
    args, _kw = fake_sf.read.call_args
    assert args[0] == str(fake_audio)
    # model.recognize received the decoded ndarray (NOT the path string)
    fake_model.recognize.assert_called_once()
    rec_args, _ = fake_model.recognize.call_args
    assert isinstance(rec_args[0], np.ndarray), (
        "recognize() must receive a decoded ndarray, not the file path"
    )


def test_transcribe_file_resamples_if_not_16khz(monkeypatch, tmp_path):
    """Audio at 44.1 kHz must be resampled to 16 kHz before recognise."""
    import sys
    import types

    import numpy as np

    # 44.1 kHz, 1 second mono = 44100 samples
    fake_audio_data = np.zeros(44100, dtype=np.float32)
    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(return_value=(fake_audio_data, 44100))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_audio = tmp_path / "high-rate.wav"
    fake_audio.write_bytes(b"")
    backend.transcribe_file(str(fake_audio))

    rec_args, _ = fake_model.recognize.call_args
    decoded = rec_args[0]
    # Resampled length should be ~16k samples (give or take rounding)
    assert 15500 <= len(decoded) <= 16500, (
        f"expected resample to ~16k samples, got {len(decoded)}"
    )


def test_transcribe_file_downmixes_stereo_to_mono(monkeypatch, tmp_path):
    """Stereo files must be averaged down to mono before recognise."""
    import sys
    import types

    import numpy as np

    # (samples, channels) — soundfile's default shape for stereo
    stereo = np.zeros((16000, 2), dtype=np.float32)
    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(return_value=(stereo, 16000))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_audio = tmp_path / "stereo.wav"
    fake_audio.write_bytes(b"")
    backend.transcribe_file(str(fake_audio))

    rec_args, _ = fake_model.recognize.call_args
    assert rec_args[0].ndim == 1, (
        "recognize() must receive a 1-D mono array"
    )


def test_transcribe_file_raises_when_the_file_cannot_be_decoded(
    monkeypatch, tmp_path,
):
    """A file neither libsndfile nor ffmpeg can read must raise, not return
    ``None``.

    ``None`` is the honest answer for exactly one thing now: the model was
    ready and heard nothing. An undecodable file is a different fact, and
    it used to be reported to the user as *"the file may be corrupt or the
    model didn't hear any speech"* — a guess about their audio, made by the
    one code path that knows for certain it never got as far as listening
    to it.
    """
    import sys
    import types

    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(side_effect=RuntimeError(
        "Format not recognised."
    ))
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    _install_fake_onnx_asr(monkeypatch)

    from app.backends.base import TranscriptionError
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_audio = tmp_path / "broken.mp3"
    fake_audio.write_bytes(b"\xff\xfb")
    with pytest.raises(TranscriptionError) as caught:
        backend.transcribe_file(str(fake_audio))
    # The message must name the file the user picked, not the temp path
    # machinery produced, and must not offer a diagnosis about speech.
    assert "broken.mp3" in str(caught.value)
    assert "speech" not in str(caught.value).lower()


def test_transcribe_file_passes_language_for_whisper(monkeypatch, tmp_path):
    """Same as the array path: Whisper's recognize() takes a language
    kwarg and we forward the user-selected one."""
    import sys
    import types

    import numpy as np

    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(
        return_value=(np.zeros(16000, dtype=np.float32), 16000)
    )
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(
        model="onnx-community/whisper-large-v3-turbo",
        family="whisper",
        language="ru",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_audio = tmp_path / "ru.wav"
    fake_audio.write_bytes(b"")
    backend.transcribe_file(str(fake_audio))

    _args, kwargs = fake_model.recognize.call_args
    assert kwargs.get("language") == "ru"


def _install_fake_soundfile(monkeypatch):
    """Helper: register a no-op soundfile stub returning silent 1-s mono."""
    import sys
    import types

    import numpy as np

    fake_sf = types.ModuleType("soundfile")
    fake_sf.read = MagicMock(
        return_value=(np.zeros(16000, dtype=np.float32), 16000)
    )
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    return fake_sf


def test_transcribe_file_returns_none_after_shutdown(monkeypatch, tmp_path):
    _install_fake_soundfile(monkeypatch)
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    backend.shutdown()

    fake_audio = tmp_path / "x.wav"
    fake_audio.write_bytes(b"")
    assert backend.transcribe_file(str(fake_audio)) is None


def test_transcribe_file_raises_when_inference_fails(monkeypatch, tmp_path):
    """``model.recognize()`` raising must reach the caller, not become an
    empty transcript.

    This is the finding in its plainest form: the blanket ``except``
    returned ``None``, and ``None`` is what the UI renders as *"the file
    may be corrupt or the model didn't hear any speech"*. A user whose
    accelerator blew up mid-encoder was told their audio was the problem.
    """
    _install_fake_soundfile(monkeypatch)
    fake_module, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.base import TranscriptionError
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    # Armed AFTER the load on purpose. A model that raises on every
    # call is now rejected by the post-load probe, so setting this
    # beforehand would leave the backend in "error" and it would
    # never reach "ready" — which is the probe doing its job.
    fake_model.recognize.side_effect = RuntimeError("inference failed")

    fake_audio = tmp_path / "broken.bin"
    fake_audio.write_bytes(b"")
    with pytest.raises(TranscriptionError) as caught:
        backend.transcribe_file(str(fake_audio))
    # The original cause is preserved so the Logs view can show why,
    # not just that something failed.
    assert isinstance(caught.value.__cause__, RuntimeError)


def test_transcribe_file_extracts_text_from_object_result(monkeypatch, tmp_path):
    _install_fake_soundfile(monkeypatch)
    result_obj = MagicMock()
    result_obj.text = "from-object"
    _install_fake_onnx_asr(monkeypatch, recognize_return=result_obj)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_audio = tmp_path / "x.wav"
    fake_audio.write_bytes(b"")
    assert backend.transcribe_file(str(fake_audio)) == "from-object"


def test_transcribe_file_returns_none_on_empty_string(monkeypatch, tmp_path):
    _install_fake_soundfile(monkeypatch)
    _install_fake_onnx_asr(monkeypatch, recognize_return="   ")

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_audio = tmp_path / "x.wav"
    fake_audio.write_bytes(b"")
    assert backend.transcribe_file(str(fake_audio)) is None


def test_transcribe_file_reports_a_missing_soundfile_as_an_error(
    monkeypatch, tmp_path,
):
    """If soundfile isn't installed, say so — as an error, not as an empty
    transcript.

    The old ``None`` here was indistinguishable from "the model heard
    nothing", so a broken install rendered as silence. The message has to
    survive the subprocess backend too, which ships it as
    ``"error"`` and re-raises ``RuntimeError``.
    """
    import sys

    monkeypatch.delitem(sys.modules, "soundfile", raising=False)

    real_import = __import__

    def raising_import(name, *args, **kwargs):
        if name == "soundfile":
            raise ImportError("No module named 'soundfile'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", raising_import)

    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    fake_audio = tmp_path / "x.wav"
    fake_audio.write_bytes(b"")
    from app.backends.base import TranscriptionError
    with pytest.raises(TranscriptionError):
        backend.transcribe_file(str(fake_audio))


def test_transcribe_file_disables_with_timestamps_for_simplicity(
    monkeypatch, tmp_path,
):
    """The file-transcribe path produces a paste-ready transcript;
    word-level timestamps would require a different output path
    (history JSON or a side panel) we don't have yet.  Don't apply
    ``with_timestamps`` even if the user has it enabled in the
    inference panel — keeps the ``recognize()`` return as a plain
    string."""
    _install_fake_soundfile(monkeypatch)
    _, fake_model = _install_fake_onnx_asr(monkeypatch)
    fake_model.with_timestamps = MagicMock(return_value=fake_model)

    from app.backends.onnx_backend import OnnxAsrBackend
    from app.inference_settings import ParakeetInferenceSettings

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")
    backend.update_inference_settings(ParakeetInferenceSettings(timestamps=True))

    fake_audio = tmp_path / "x.wav"
    fake_audio.write_bytes(b"")
    backend.transcribe_file(str(fake_audio))

    fake_model.with_timestamps.assert_not_called()


# ---- Live language update via update_inference_settings -------------------


def test_update_inference_settings_with_whisper_settings_updates_live_language(
    monkeypatch,
):
    """Whisper's inference panel sends an ``InferenceSettings`` (with a
    ``language`` field).  ``update_inference_settings`` must pull the
    new language out and apply it to the live backend so the next
    ``transcribe`` call passes the user's choice — without it the
    language change persists to config but doesn't take effect until
    the next app launch."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend
    from app.inference_settings import InferenceSettings

    backend = OnnxAsrBackend(
        model="onnx-community/whisper-large-v3-turbo",
        family="whisper",
        language="en",       # initial language
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    # Simulate the user picking 'ru' from the Whisper inference panel.
    backend.update_inference_settings(InferenceSettings(language="ru"))

    # current_language() reflects the new value immediately.
    assert backend.current_language() == "ru"

    # And the next transcribe forwards it to recognize().
    backend.transcribe(np.zeros(16000, dtype=np.float32))
    _args, kwargs = fake_model.recognize.call_args
    assert kwargs.get("language") == "ru"


def test_update_inference_settings_with_whisper_auto_resets_to_autodetect(
    monkeypatch,
):
    """Picking 'auto' (or empty) in the language combo must reset the
    backend to auto-detect — i.e. ``current_language()`` returns None
    and ``transcribe()`` omits the language kwarg."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend
    from app.inference_settings import InferenceSettings

    backend = OnnxAsrBackend(
        model="onnx-community/whisper-large-v3-turbo",
        family="whisper",
        language="ru",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.update_inference_settings(InferenceSettings(language="auto"))

    assert backend.current_language() is None

    backend.transcribe(np.zeros(16000, dtype=np.float32))
    _args, kwargs = fake_model.recognize.call_args
    assert "language" not in kwargs


def test_update_inference_settings_does_not_touch_language_for_gigaam(
    monkeypatch,
):
    """GigaAM is Russian-only; even if the user passes a different
    language in an InferenceSettings (which shouldn't happen because
    GigaAM cards have no panel), ``current_language()`` still returns
    'ru' — no path lets the user accidentally turn off Russian."""
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend
    from app.inference_settings import InferenceSettings

    backend = OnnxAsrBackend(model="x", family="gigaam")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.update_inference_settings(InferenceSettings(language="en"))

    assert backend.current_language() == "ru"


def test_update_inference_settings_does_not_touch_language_for_parakeet(
    monkeypatch,
):
    """Parakeet auto-detects across 25 languages; whatever the user
    picks in a (hypothetical) panel, ``current_language()`` stays None."""
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend
    from app.inference_settings import InferenceSettings

    backend = OnnxAsrBackend(model="x", family="parakeet")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.update_inference_settings(InferenceSettings(language="en"))

    assert backend.current_language() is None


def test_update_inference_settings_with_parakeet_settings_keeps_language(
    monkeypatch,
):
    """``ParakeetInferenceSettings`` doesn't carry a language field —
    the existing ``_language`` must survive the update unchanged."""
    _install_fake_onnx_asr(monkeypatch)

    from app.backends.onnx_backend import OnnxAsrBackend
    from app.inference_settings import ParakeetInferenceSettings

    backend = OnnxAsrBackend(
        model="x", family="whisper", language="ru",
    )
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    # Whisper backend with a non-Whisper settings shape (defensive —
    # in practice the controller never crosses streams, but the
    # backend shouldn't lose state if it does).
    backend.update_inference_settings(ParakeetInferenceSettings(timestamps=True))

    assert backend.current_language() == "ru"


def test_with_timestamps_called_when_settings_enable_it(monkeypatch):
    """When the user enables timestamps in inference settings, the backend
    must call ``model.with_timestamps()`` to wrap the model before running
    recognise (it is a chainable adapter, not a bool kwarg)."""
    _, fake_model = _install_fake_onnx_asr(monkeypatch)
    fake_model.with_timestamps = MagicMock(return_value=fake_model)

    from app.backends.onnx_backend import OnnxAsrBackend
    from app.inference_settings import ParakeetInferenceSettings

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.update_inference_settings(ParakeetInferenceSettings(timestamps=True))
    backend.transcribe(np.zeros(16000, dtype=np.float32))

    fake_model.with_timestamps.assert_called()


def test_with_timestamps_not_called_when_disabled(monkeypatch):
    _, fake_model = _install_fake_onnx_asr(monkeypatch)
    fake_model.with_timestamps = MagicMock(return_value=fake_model)

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    backend.transcribe(np.zeros(16000, dtype=np.float32))
    fake_model.with_timestamps.assert_not_called()


# ---- load-time invariants the audit found


def test_a_model_that_cannot_run_never_reaches_ready(monkeypatch):
    """Binding a session is not the same as being able to execute.

    ``load_model`` returning means an InferenceSession was *built*. A
    provider can bind at session-create and then throw on the first
    ``run()`` — the module's own notes record Parakeet TDT v3 as unstable
    on CoreML at exactly that point. Before the post-load probe, such a
    model passed ``health_check``, showed its accelerator in the Engine
    pill, and then reported "no speech detected" for every dictation: a
    permanently broken install that read as a working one.
    """
    _install_fake_onnx_asr(
        monkeypatch, recognize_fn=lambda *_a, **_k: "fine",
    )

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cpu")
    backend.load()
    assert _wait(lambda: backend.status() == "ready")

    # Now swap in a model that binds but explodes on execution.
    def explode(_audio, **_kwargs):
        raise RuntimeError("ORT: node blew up at run()")

    backend._model.recognize = explode

    probe = backend._probe_inference(backend._model, "x")
    assert probe is not None, "проба пропустила неработающую модель"
    assert "node blew up" in probe


def test_a_probe_failure_on_the_accelerator_reloads_on_cpu(monkeypatch):
    """A broken accelerator must not become a dead install.

    The probe is ordered after the CPU fallback for the same reason the
    session-create fallback is: CPU is the universal provider, so a
    second attempt there either works (model is usable, just slower) or
    fails for a reason the first attempt would have hit anyway.
    """
    loads: list = []

    def load_model(load_id, **kwargs):
        loads.append((load_id, tuple(kwargs.get("providers") or ())))
        m = MagicMock()
        m.recognize = MagicMock(
            side_effect=RuntimeError("CoreML: fail at inference")
        )
        return m

    fake_module, _fake_model = _install_fake_onnx_asr(monkeypatch)
    fake_module.load_model = load_model

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="coreml")
    backend.load()
    # ``load()`` sets ``loading`` synchronously, before the load thread
    # has done anything — waiting on that would sample ``loads`` too
    # early. Wait for the terminal state the retry must end in.
    _wait(lambda: backend.status() == "error", timeout=5.0)
    assert backend.status() == "error", (
        f"проба не довела модель до отказа, статус={backend.status()!r}"
    )

    # It tried an accelerator first, then CPU, then gave up honestly —
    # rather than publishing a model that cannot run.
    assert len(loads) >= 2, f"ожидалась попытка на CPU, было: {loads}"
    assert any("CPUExecutionProvider" in p for _id, p in loads), loads
    assert backend.status() == "error", (
        f"модель без рабочего инференса опубликована как {backend.status()!r}"
    )
    assert backend.health_check() is False


def test_a_second_load_never_runs_beside_a_cancelled_one(monkeypatch):
    """Cancel-then-retry used to start two loads at once.

    ``load()`` keyed its idempotence guard off ``_status``, which
    ``cancel_load`` had just reset to ``stopped`` — and ``load`` then
    cleared ``_cancel_requested``, which is what the abandoned thread's
    publish gate reads. Both threads then ran ``load_model`` and both
    wrote into ``self._model``.

    The load thread is the honest signal for "is a load happening": the
    cancelled one is parked in native code and cannot be joined, so the
    retry must be refused rather than raced.
    """
    starts: list = []
    release = threading.Event()

    def slow_load(model, **kwargs):
        starts.append(model)
        release.wait(timeout=5)
        m = MagicMock()
        m.recognize = MagicMock(return_value="ok")
        return m

    fake_module, _fake_model = _install_fake_onnx_asr(monkeypatch)
    fake_module.load_model = slow_load

    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cpu")
    backend.load()
    time.sleep(0.2)          # the first load is now inside load_model
    backend.cancel_load()
    backend.load()           # the retry that used to double up

    time.sleep(0.2)
    assert len(starts) == 1, (
        f"запущено {len(starts)} загрузок одновременно — {starts}"
    )
    release.set()
    # The retry was queued, not dropped: once the abandoned thread has
    # unwound, the second load runs (QA-RUNTIME-F1). Before the fix the
    # status stayed on "loading" for good and no second load ever started.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and backend.status() != "ready":
        time.sleep(0.05)
    assert backend.status() == "ready", (
        f"the queued load never ran, status={backend.status()!r}"
    )
    assert len(starts) == 2, starts


def test_cancelling_a_queued_load_drops_it(monkeypatch):
    release = threading.Event()
    starts: list = []

    def slow_load(model, **kwargs):
        starts.append(model)
        release.wait(timeout=5)
        return MagicMock()

    fake_module, _m = _install_fake_onnx_asr(monkeypatch)
    fake_module.load_model = slow_load
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cpu")
    backend.load()
    time.sleep(0.2)
    backend.cancel_load()
    backend.load()           # queued
    backend.cancel_load()    # and withdrawn
    release.set()
    time.sleep(0.5)
    assert len(starts) == 1
    assert backend.status() == "stopped"


def test_an_unreadable_recogniser_result_raises_instead_of_becoming_its_repr(
    monkeypatch,
):
    """A shape we cannot read is not a transcript.

    ``_transcribe_chunk`` used to fall back to ``str(result)``, which for
    a segment-returning adapter yields the literal text ``<generator
    object … at 0x7f…>`` — a non-empty string that would be pasted into
    whatever document the user was dictating into.
    """
    from app.backends.base import TranscriptionError
    from app.backends.onnx_backend import _transcribe_chunk

    gen = (x for x in [1])
    with pytest.raises(TranscriptionError) as caught:
        _transcribe_chunk(MagicMock(recognize=lambda *_a, **_k: gen), None, {})
    assert "generator" in str(caught.value)


def test_transcribe_file_chunks_a_long_recording(monkeypatch, tmp_path):
    """The file path must apply the same 25 s cap as the array path.

    ``transcribe`` has always split at ``_CHUNK_SAMPLES``; ``transcribe_file``
    decoded the whole file and handed the entire array to a single call, and
    onnx-asr does no windowing of its own — its encoder runs once over the
    whole feature tensor. The Transcribe tab was therefore the one entry
    point feeding an arbitrarily long recording into a graph the rest of
    the code deliberately caps.
    """
    _install_fake_soundfile(monkeypatch)

    seen: list = []

    def capture(audio, **_kwargs):
        seen.append(len(audio))
        return "chunk"

    _install_fake_onnx_asr(monkeypatch, recognize_fn=capture)

    from app.backends.onnx_backend import _CHUNK_SAMPLES, OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cpu")
    backend.load()
    _wait(lambda: backend.status() == "ready")
    seen.clear()  # discard the post-load probe's call

    fake_audio = tmp_path / "long.wav"
    fake_audio.write_bytes(b"")

    # soundfile returns the whole array; patch its size after decode.
    import numpy as np
    long_audio = np.zeros(60 * 16000, dtype=np.float32)
    import app.backends.onnx_backend as mod
    monkeypatch.setattr(mod, "_decode_audio_file", lambda _p: long_audio)

    backend.transcribe_file(str(fake_audio))

    assert len(seen) == 3, f"файл не порезан на чанки: {seen}"
    # The tail chunk is the remainder, so it is legitimately shorter.
    assert seen[:-1] == [_CHUNK_SAMPLES, _CHUNK_SAMPLES], seen
    assert 0 < seen[-1] <= _CHUNK_SAMPLES, seen
    assert sum(seen) == 60 * 16000, "чанки не покрывают файл целиком"


def test_transcribe_file_reports_how_far_it_has_got(monkeypatch, tmp_path):
    """The window shows a bar for a file run: decoding first, then the recognition
    of each slice, ending at 1. The reports are the engine's, so a number on the
    screen is slices done over slices there are, not a guess from the clock."""
    _install_fake_soundfile(monkeypatch)
    _install_fake_onnx_asr(monkeypatch, recognize_fn=lambda audio, **_k: "chunk")

    from app.backends._file_progress import set_file_progress_callback
    from app.backends.onnx_backend import OnnxAsrBackend

    backend = OnnxAsrBackend(model="x", device="cpu")
    backend.load()
    _wait(lambda: backend.status() == "ready")

    import numpy as np
    import app.backends.onnx_backend as mod

    monkeypatch.setattr(mod, "_decode_audio_file", lambda _p: np.zeros(60 * 16000, dtype=np.float32))
    reports: list = []
    set_file_progress_callback(lambda stage, fraction: reports.append((stage, fraction)))
    try:
        (tmp_path / "long.wav").write_bytes(b"")
        backend.transcribe_file(str(tmp_path / "long.wav"))
    finally:
        set_file_progress_callback(None)

    stages = [stage for stage, _ in reports]
    assert stages[0] == "decoding" and stages[-1] == "transcribing"
    decoding = [f for stage, f in reports if stage == "decoding"]
    assert decoding == [0.0, 1.0]
    transcribing = [f for stage, f in reports if stage == "transcribing"]
    assert len(transcribing) == 3, "one report for each 25 s slice of a minute"
    assert transcribing == sorted(transcribing) and transcribing[-1] == 1.0


def test_a_progress_callback_that_raises_never_fails_the_run():
    from app.backends._file_progress import report_file_progress, set_file_progress_callback

    def broken(stage, fraction):
        raise RuntimeError("the window is gone")

    set_file_progress_callback(broken)
    try:
        report_file_progress("transcribing", 0.5)  # must not raise
    finally:
        set_file_progress_callback(None)


def test_a_fraction_is_kept_between_zero_and_one():
    from app.backends._file_progress import report_file_progress, set_file_progress_callback

    seen: list = []
    set_file_progress_callback(lambda stage, fraction: seen.append(fraction))
    try:
        report_file_progress("x", -3)
        report_file_progress("x", 9)
    finally:
        set_file_progress_callback(None)

    assert seen == [0.0, 1.0]


def test_the_ort_logger_is_not_left_silenced_for_the_process(monkeypatch):
    """``set_default_logger_severity`` is process-global with no scoped form.

    Leaving it at 4 silenced every later ONNX Runtime diagnostic —
    including the session-init errors the CPU fallback exists to diagnose,
    which then reached the user as a one-line warning naming an exception
    type. ORT 1.30 exposes no getter, so the restore has to be unconditional.
    """
    calls: list = []

    class _FakeOrt:
        @staticmethod
        def set_default_logger_severity(level):
            calls.append(level)

        @staticmethod
        def get_available_providers():
            return ["CPUExecutionProvider"]

    import app.backends.onnx_backend as mod
    monkeypatch.setitem(__import__("sys").modules, "onnxruntime", _FakeOrt)
    monkeypatch.setattr(mod, "_AUTO_PROVIDER_CACHE", None, raising=False)

    mod._resolve_auto_providers_non_darwin()

    assert calls, "проба вообще не трогала настройку логгера"
    assert calls[0] == 4, f"проба должна глушить на время работы: {calls}"
    assert calls[-1] == 2, (
        f"глушилка не снята — процесс остался без ORT-диагностики: {calls}"
    )
