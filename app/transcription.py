from __future__ import annotations

import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Protocol

from pydantic import BaseModel, Field, ValidationError

from app.config import Settings


class TranscriptionError(RuntimeError):
    pass


@dataclass(frozen=True)
class TranscribedSegment:
    start_ms: int
    end_ms: int
    text: str
    confidence: float | None


class TranscriptionEngine(Protocol):
    def transcribe(self, audio_path: Path, language: str) -> list[TranscribedSegment]: ...


class _TimestampRange(BaseModel):
    start: str = Field(alias="from")
    end: str = Field(alias="to")


class _Token(BaseModel):
    probability: float | None = Field(default=None, alias="p")


class _TranscriptionItem(BaseModel):
    timestamps: _TimestampRange
    text: str
    tokens: list[_Token] = Field(default_factory=list)


class _WhisperResult(BaseModel):
    transcription: list[_TranscriptionItem]


_TIMESTAMP_PATTERN = re.compile(
    r"^(?P<hours>\d{2}):(?P<minutes>\d{2}):(?P<seconds>\d{2})[,.](?P<millis>\d{3})$"
)


def parse_timestamp_ms(value: str) -> int:
    match = _TIMESTAMP_PATTERN.fullmatch(value)
    if match is None:
        raise TranscriptionError("Whisper returned an invalid timestamp")
    return (
        int(match["hours"]) * 3_600_000
        + int(match["minutes"]) * 60_000
        + int(match["seconds"]) * 1000
        + int(match["millis"])
    )


class WhisperCppEngine:
    def __init__(self, settings: Settings) -> None:
        self._binary = settings.whisper_bin
        self._model_path = settings.whisper_model_path
        self._threads = settings.whisper_threads
        self._timeout = settings.transcription_timeout_seconds

    def transcribe(self, audio_path: Path, language: str) -> list[TranscribedSegment]:
        if not audio_path.is_file():
            raise TranscriptionError("Normalized audio is missing")
        if not self._model_path.is_file():
            raise TranscriptionError("Whisper model is missing")

        with tempfile.TemporaryDirectory(prefix="meetingmind-transcribe-") as temp_dir:
            output_prefix = Path(temp_dir) / "result"
            try:
                subprocess.run(
                    [
                        self._binary,
                        "-m",
                        str(self._model_path),
                        "-f",
                        str(audio_path),
                        "-l",
                        language,
                        "-t",
                        str(self._threads),
                        "-ojf",
                        "-of",
                        str(output_prefix),
                        "-np",
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=self._timeout,
                )
                payload = _WhisperResult.model_validate_json(
                    output_prefix.with_suffix(".json").read_text(encoding="utf-8")
                )
            except (
                OSError,
                subprocess.SubprocessError,
                ValidationError,
                json.JSONDecodeError,
            ) as exc:
                raise TranscriptionError("Whisper transcription failed") from exc

        result: list[TranscribedSegment] = []
        previous_start = 0
        for item in payload.transcription:
            text = item.text.strip()
            if not text:
                continue
            start_ms = parse_timestamp_ms(item.timestamps.start)
            end_ms = parse_timestamp_ms(item.timestamps.end)
            if start_ms < previous_start or end_ms <= start_ms:
                raise TranscriptionError("Whisper returned inconsistent timestamps")
            probabilities = [
                token.probability
                for token in item.tokens
                if token.probability is not None and token.probability > 0
            ]
            result.append(
                TranscribedSegment(
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text=text,
                    confidence=fmean(probabilities) if probabilities else None,
                )
            )
            previous_start = start_ms
        return result
