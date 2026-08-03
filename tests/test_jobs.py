from app.jobs import transcribe_meeting


def test_transcription_job_allows_long_local_recordings() -> None:
    assert transcribe_meeting.options["time_limit"] == 14_400_000
