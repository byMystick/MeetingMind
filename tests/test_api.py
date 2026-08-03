from collections.abc import Generator
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.api import get_enqueue
from app.config import Settings, get_settings
from app.db import get_db
from app.main import app
from app.media import LocalStorage, get_storage
from app.models import (
    Base,
    MediaAsset,
    Meeting,
    ProcessingJob,
    Speaker,
    TranscriptSegment,
    utc_now,
)


def test_upload_creates_meeting_and_enqueues_job(tmp_path: Path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'api.db'}", connect_args={"check_same_thread": False}
    )
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        storage_root=storage.root,
        max_upload_bytes=1024 * 1024,
    )
    queued: list[tuple[str, str, str]] = []

    def override_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_enqueue] = (
        lambda: lambda stage, meeting_id, job_id: queued.append((stage, meeting_id, job_id))
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/meetings",
            data={"title": "Демо-встреча", "language": "ru"},
            files={
                "media": (
                    "meeting.wav",
                    b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 64,
                    "audio/wav",
                )
            },
        )

        assert response.status_code == 201
        body = response.json()
        assert body["title"] == "Демо-встреча"
        assert body["status"] == "queued"
        assert body["media_assets"][0]["kind"] == "original"
        assert len(queued) == 1

        index = client.get("/api/meetings")
        assert index.status_code == 200
        assert [meeting["id"] for meeting in index.json()] == [body["id"]]

        with session_factory() as db:
            meeting = db.get(Meeting, body["id"])
            assert meeting is not None
            meeting.status = "failed"
            meeting.error_code = "test_failure"
            meeting.safe_error_message = "Проверочная ошибка."
            db.commit()

        retry = client.post(f"/api/meetings/{body['id']}/retry")
        assert retry.status_code == 200
        retry_body = retry.json()
        assert retry_body["status"] == "queued"
        assert max(job["attempt"] for job in retry_body["jobs"]) == 2
        assert len(queued) == 2

        with session_factory() as db:
            meeting = db.get(Meeting, body["id"])
            assert meeting is not None
            meeting.status = "ready"
            meeting.current_stage = "prepared"
            normalized_path = storage.path_for(f"meetings/{meeting.id}/normalized.wav")
            normalized_path.parent.mkdir(parents=True, exist_ok=True)
            normalized_path.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
            db.add(
                MediaAsset(
                    meeting_id=meeting.id,
                    kind="normalized_audio",
                    original_name="normalized.wav",
                    storage_key=f"meetings/{meeting.id}/normalized.wav",
                    mime_type="audio/wav",
                    size_bytes=normalized_path.stat().st_size,
                )
            )
            db.commit()

        transcribe = client.post(f"/api/meetings/{body['id']}/transcribe")
        assert transcribe.status_code == 200
        assert transcribe.json()["status"] == "transcription_queued"
        assert queued[-1][0] == "transcribe"

        with session_factory() as db:
            meeting = db.get(Meeting, body["id"])
            transcription_job = db.scalar(
                select(ProcessingJob).where(
                    ProcessingJob.meeting_id == body["id"],
                    ProcessingJob.stage == "transcribe",
                )
            )
            assert meeting is not None
            assert transcription_job is not None
            meeting.status = "transcribing"
            transcription_job.status = "running"
            transcription_job.started_at = utc_now() - timedelta(hours=5)
            db.commit()

        recovered = client.post(f"/api/meetings/{body['id']}/retry")
        assert recovered.status_code == 200
        recovered_body = recovered.json()
        assert recovered_body["status"] == "transcription_queued"
        assert max(
            job["attempt"]
            for job in recovered_body["jobs"]
            if job["stage"] == "transcribe"
        ) == 2
        assert queued[-1][0] == "transcribe"

        with session_factory() as db:
            segment = TranscriptSegment(
                meeting_id=body["id"],
                sequence=0,
                start_ms=0,
                end_ms=1500,
                original_text="Исходный текст",
            )
            db.add(segment)
            db.commit()
            segment_id = segment.id

        edited = client.patch(
            f"/api/transcript-segments/{segment_id}",
            json={"text": "Исправленный текст"},
        )
        assert edited.status_code == 200
        assert edited.json()["original_text"] == "Исходный текст"
        assert edited.json()["edited_text"] == "Исправленный текст"

        restored = client.patch(
            f"/api/transcript-segments/{segment_id}",
            json={"text": None},
        )
        assert restored.status_code == 200
        assert restored.json()["edited_text"] is None

        with session_factory() as db:
            meeting = db.get(Meeting, body["id"])
            assert meeting is not None
            meeting.status = "transcribed"
            speaker = Speaker(
                meeting_id=meeting.id,
                label="SPEAKER_00",
                sort_order=0,
            )
            db.add(speaker)
            db.commit()
            speaker_id = speaker.id

        diarize = client.post(
            f"/api/meetings/{body['id']}/diarize",
            json={"speaker_count": 2},
        )
        assert diarize.status_code == 200
        assert diarize.json()["status"] == "diarization_queued"
        assert diarize.json()["speaker_count"] == 2
        assert queued[-1][0] == "diarize"

        renamed = client.patch(
            f"/api/speakers/{speaker_id}",
            json={"display_name": "Алексей"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["display_name"] == "Алексей"
    finally:
        app.dependency_overrides.clear()
