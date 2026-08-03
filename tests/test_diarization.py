from pathlib import Path

import pytest

from app.diarization import (
    DiarizationError,
    DiarizedTurn,
    assign_speakers_by_overlap,
    validate_turns,
)


def test_assigns_speaker_with_largest_total_overlap() -> None:
    turns = [
        DiarizedTurn(0, 700, "SPEAKER_00"),
        DiarizedTurn(600, 1500, "SPEAKER_01"),
        DiarizedTurn(1500, 2200, "SPEAKER_00"),
    ]

    assert assign_speakers_by_overlap([(0, 1000), (1000, 1800), (2300, 2500)], turns) == [
        "SPEAKER_00",
        "SPEAKER_01",
        None,
    ]


def test_rejects_invalid_diarization_intervals() -> None:
    with pytest.raises(DiarizationError):
        validate_turns([DiarizedTurn(1000, 900, "SPEAKER_00")])


class FakeDiarizationEngine:
    def diarize(self, audio_path: Path) -> list[DiarizedTurn]:
        assert audio_path.is_file()
        return [
            DiarizedTurn(0, 1400, "SPEAKER_00"),
            DiarizedTurn(1400, 3000, "SPEAKER_01"),
        ]
