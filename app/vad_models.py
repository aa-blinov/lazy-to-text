"""The selectable voice-activity detectors.

Each entry names the onnx-asr model id and the public repository whose
ONNX export the mirror holds. The id is both the config value and the
argument passed to ``onnx_asr.load_vad``; the repository supplies the
``config.json`` and model file the downloader verifies.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class VadModel:
    id: str
    repo: str
    label: str


VAD_MODELS: Tuple[VadModel, ...] = (
    VadModel("silero", "istupakov/silero-vad-onnx", "Silero VAD"),
    VadModel("gigaam-vad", "istupakov/gigaam-vad-onnx", "GigaAM VAD"),
    VadModel("firered-vad", "istupakov/firered-vad-onnx", "FireRed VAD"),
    VadModel("ten-vad", "istupakov/ten-vad-onnx", "TEN VAD"),
    VadModel("nemo-marblenet-vad", "istupakov/marblenet-vad-onnx", "MarbleNet VAD"),
)

VAD_MODEL_IDS = tuple(model.id for model in VAD_MODELS)
VAD_BY_ID = {model.id: model for model in VAD_MODELS}
DEFAULT_VAD_MODEL = "silero"


def normalise_vad_model(value: object) -> str:
    """A stored or requested model id, or the default for anything unknown."""
    return value if isinstance(value, str) and value in VAD_BY_ID else DEFAULT_VAD_MODEL
