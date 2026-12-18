"""The selectable voice-activity detectors.

Each entry names the onnx-asr model id and the public repository whose
ONNX export the mirror holds. The id is both the config value and the
argument passed to ``onnx_asr.load_vad``; the repository supplies the
``config.json`` and model file the downloader verifies.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

from app.translation_mark import mark


@dataclass(frozen=True)
class VadModel:
    id: str
    repo: str
    label: str
    description: str


VAD_MODELS: Tuple[VadModel, ...] = (
    VadModel(
        "silero", "istupakov/silero-vad-onnx", "Silero VAD",
        mark(
            "VadModel",
            "Silero VAD, the default detector: small, fast on CPU and widely "
            "used for spotting speech in any recording.",
        ),
    ),
    VadModel(
        "gigaam-vad", "istupakov/gigaam-vad-onnx", "GigaAM VAD",
        mark(
            "VadModel",
            "GigaAM VAD from Sber: a detector paired with the GigaAM Russian "
            "speech family.",
        ),
    ),
    VadModel(
        "firered-vad", "istupakov/firered-vad-onnx", "FireRed VAD",
        mark(
            "VadModel",
            "FireRed VAD: a compact detector from the FireRed team for speech "
            "and silence segmentation.",
        ),
    ),
    VadModel(
        "ten-vad", "istupakov/ten-vad-onnx", "TEN VAD",
        mark(
            "VadModel",
            "TEN VAD: the smallest detector in the catalogue, fitting in less "
            "than half a megabyte.",
        ),
    ),
    VadModel(
        "nemo-marblenet-vad", "istupakov/marblenet-vad-onnx", "MarbleNet VAD",
        mark(
            "VadModel",
            "NVIDIA NeMo MarbleNet VAD: a lightweight speech detector from the "
            "NeMo toolkit.",
        ),
    ),
)

VAD_MODEL_IDS = tuple(model.id for model in VAD_MODELS)
VAD_BY_ID = {model.id: model for model in VAD_MODELS}
DEFAULT_VAD_MODEL = "silero"


def normalise_vad_model(value: object) -> str:
    """A stored or requested model id, or the default for anything unknown."""
    return value if isinstance(value, str) and value in VAD_BY_ID else DEFAULT_VAD_MODEL
