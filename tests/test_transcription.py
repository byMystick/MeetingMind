import json
import subprocess
from pathlib import Path

import pytest

from app.config import Settings
from app.transcription import (
    TranscriptionError,
    WhisperCppEngine,
    parse_timestamp_ms,
)


def test_parse_timestamp_ms_accepts_whisper_json_format() -> None:
    assert parse_timestamp_ms("00:01:02,500") == 62_500
    assert parse_timestamp_ms("01:00:00.125") == 3_600_125
    with pytest.raises(TranscriptionError, match="invalid timestamp"):
        parse_timestamp_ms("not-a-timestamp")


def test_whisper_cpp_engine_parses_segments_without_logging_text(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio_path = tmp_path / "audio.wav"
    model_path = tmp_path / "model.bin"
    audio_path.write_bytes(b"RIFF")
    model_path.write_bytes(b"model")

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert kwargs["capture_output"] is True
        output_prefix = Path(args[args.index("-of") + 1])
        output_prefix.with_suffix(".json").write_text(
            json.dumps(
                {
                    "transcription": [
                        {
                            "timestamps": {
                                "from": "00:00:01,250",
                                "to": "00:00:03,500",
                            },
                            "text": " Проверяемый сегмент. ",
                            "tokens": [{"p": 0.8}, {"p": 0.6}],
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = WhisperCppEngine(
        Settings(
            _env_file=None,
            whisper_bin="whisper-cli",
            whisper_model_path=model_path,
        )
    )

    segments = engine.transcribe(audio_path, "ru")

    assert len(segments) == 1
    assert segments[0].start_ms == 1_250
    assert segments[0].end_ms == 3_500
    assert segments[0].text == "Проверяемый сегмент."
    assert segments[0].confidence == pytest.approx(0.7)


def test_whisper_cpp_engine_normalizes_zero_length_segment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio_path = tmp_path / "audio.wav"
    model_path = tmp_path / "model.bin"
    audio_path.write_bytes(b"RIFF")
    model_path.write_bytes(b"model")

    def fake_run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        output_prefix = Path(args[args.index("-of") + 1])
        output_prefix.with_suffix(".json").write_text(
            json.dumps(
                {
                    "transcription": [
                        {
                            "timestamps": {
                                "from": "00:00:02,000",
                                "to": "00:00:02,000",
                            },
                            "text": "Нулевой интервал",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = WhisperCppEngine(
        Settings(_env_file=None, whisper_model_path=model_path)
    )

    segments = engine.transcribe(audio_path, "ru")

    assert len(segments) == 1
    assert segments[0].start_ms == 2_000
    assert segments[0].end_ms == 2_010


def test_whisper_cpp_engine_allows_overlapping_segments(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio_path = tmp_path / "audio.wav"
    model_path = tmp_path / "model.bin"
    audio_path.write_bytes(b"RIFF")
    model_path.write_bytes(b"model")

    def fake_run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        output_prefix = Path(args[args.index("-of") + 1])
        output_prefix.with_suffix(".json").write_text(
            json.dumps(
                {
                    "transcription": [
                        {
                            "timestamps": {
                                "from": "00:00:02,000",
                                "to": "00:00:04,000",
                            },
                            "text": "Первый сегмент",
                        },
                        {
                            "timestamps": {
                                "from": "00:00:03,500",
                                "to": "00:00:05,000",
                            },
                            "text": "Второй сегмент",
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    engine = WhisperCppEngine(
        Settings(_env_file=None, whisper_model_path=model_path)
    )

    segments = engine.transcribe(audio_path, "ru")

    assert [segment.start_ms for segment in segments] == [2_000, 3_500]
    assert [segment.text for segment in segments] == [
        "Первый сегмент",
        "Второй сегмент",
    ]
