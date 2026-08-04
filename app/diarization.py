from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.config import Settings


class DiarizationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class DiarizedTurn:
    start_ms: int
    end_ms: int
    speaker_label: str


class DiarizationEngine(Protocol):
    def diarize(self, audio_path: Path) -> list[DiarizedTurn]: ...


def validate_turns(turns: list[DiarizedTurn]) -> list[DiarizedTurn]:
    ordered = sorted(turns, key=lambda turn: (turn.start_ms, turn.end_ms))
    for turn in ordered:
        if turn.start_ms < 0 or turn.end_ms <= turn.start_ms:
            raise DiarizationError("Diarization returned an invalid interval")
        if not turn.speaker_label or len(turn.speaker_label) > 32:
            raise DiarizationError("Diarization returned an invalid speaker label")
    return ordered


def assign_speakers_by_overlap(
    intervals: list[tuple[int, int]], turns: list[DiarizedTurn]
) -> list[str | None]:
    assignments: list[str | None] = []
    for start_ms, end_ms in intervals:
        overlap_by_speaker: dict[str, int] = {}
        for turn in turns:
            overlap = min(end_ms, turn.end_ms) - max(start_ms, turn.start_ms)
            if overlap > 0:
                overlap_by_speaker[turn.speaker_label] = (
                    overlap_by_speaker.get(turn.speaker_label, 0) + overlap
                )
        assignments.append(
            max(overlap_by_speaker, key=overlap_by_speaker.get)  # type: ignore[arg-type]
            if overlap_by_speaker
            else None
        )
    return assignments


class SherpaOnnxEngine:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def diarize(self, audio_path: Path) -> list[DiarizedTurn]:
        try:
            import numpy as np
            import sherpa_onnx  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover - deployment dependency
            raise DiarizationError("sherpa-onnx is not installed") from exc

        segmentation_path = self.settings.diarization_segmentation_model_path
        embedding_path = self.settings.diarization_embedding_model_path
        if not segmentation_path.is_file() or not embedding_path.is_file():
            raise DiarizationError("Diarization model files are missing")

        try:
            with wave.open(str(audio_path), "rb") as stream:
                if (
                    stream.getnchannels() != 1
                    or stream.getframerate() != 16_000
                    or stream.getsampwidth() != 2
                ):
                    raise DiarizationError("Expected mono 16 kHz PCM audio")
                samples = (
                    np.frombuffer(stream.readframes(stream.getnframes()), dtype=np.int16).astype(
                        np.float32
                    )
                    / 32768.0
                )

            config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
                segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                    pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                        model=str(segmentation_path)
                    ),
                    num_threads=self.settings.diarization_threads,
                    debug=False,
                    provider="cpu",
                ),
                embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(embedding_path),
                    num_threads=self.settings.diarization_threads,
                    debug=False,
                    provider="cpu",
                ),
                clustering=sherpa_onnx.FastClusteringConfig(
                    num_clusters=self.settings.diarization_num_speakers,
                    threshold=self.settings.diarization_cluster_threshold,
                ),
                min_duration_on=0.3,
                min_duration_off=0.5,
            )
            if not config.validate():
                raise DiarizationError("Diarization configuration is invalid")
            diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
            result = diarizer.process(samples).sort_by_start_time()
        except DiarizationError:
            raise
        except (OSError, RuntimeError, ValueError, wave.Error) as exc:
            raise DiarizationError("Local diarization failed") from exc

        return validate_turns(
            [
                DiarizedTurn(
                    start_ms=round(item.start * 1000),
                    end_ms=round(item.end * 1000),
                    speaker_label=f"SPEAKER_{item.speaker:02d}",
                )
                for item in result
            ]
        )
