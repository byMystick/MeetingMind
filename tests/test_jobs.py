from app.jobs import diarize_meeting, transcribe_meeting


def test_transcription_job_allows_long_local_recordings() -> None:
    assert transcribe_meeting.options["time_limit"] == 14_400_000


def test_diarization_job_has_its_own_timeout() -> None:
    assert diarize_meeting.options["time_limit"] == 7_200_000
