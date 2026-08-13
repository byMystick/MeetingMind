from collections.abc import Generator
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.analysis import transcript_revision
from app.db import get_db
from app.main import app
from app.media import LocalStorage, get_storage
from app.models import (
    AnalysisRun,
    Base,
    Finding,
    FindingEvidence,
    MediaAsset,
    Meeting,
    ProcessingJob,
    Speaker,
    TranscriptSegment,
)


def create_exportable_meeting(db: Session, storage: LocalStorage) -> str:
    meeting = Meeting(
        title="Планирование релиза",
        description="Проверка экспорта",
        language="ru",
        status="analyzed",
        current_stage="analyzed",
        duration_ms=12_000,
    )
    db.add(meeting)
    db.flush()
    speaker = Speaker(
        meeting_id=meeting.id,
        label="SPEAKER_00",
        display_name="Анна",
        sort_order=0,
    )
    segment = TranscriptSegment(
        meeting_id=meeting.id,
        speaker=speaker,
        sequence=0,
        start_ms=1_000,
        end_ms=4_000,
        original_text="Релиз делаем в пятницу.",
    )
    db.add_all([speaker, segment])
    db.flush()
    revision = transcript_revision([segment], [speaker])
    analysis = AnalysisRun(
        meeting_id=meeting.id,
        provider="test",
        model="local-test",
        prompt_version="meeting-protocol-v1",
        input_revision=revision,
        status="succeeded",
    )
    db.add(analysis)
    db.flush()
    confirmed = Finding(
        analysis_run_id=analysis.id,
        kind="decision",
        title="Дата релиза",
        text="Релиз назначен на пятницу.",
        review_status="confirmed",
        sort_order=0,
    )
    proposed = Finding(
        analysis_run_id=analysis.id,
        kind="action_item",
        text="Подготовить релиз.",
        review_status="proposed",
        sort_order=1,
    )
    rejected = Finding(
        analysis_run_id=analysis.id,
        kind="risk",
        text="Этот вывод отклонён.",
        review_status="rejected",
        sort_order=2,
    )
    db.add_all([confirmed, proposed, rejected])
    db.flush()
    db.add_all(
        [
            FindingEvidence(finding_id=finding.id, segment_id=segment.id)
            for finding in (confirmed, proposed, rejected)
        ]
    )
    meeting_dir = storage.path_for(f"meetings/{meeting.id}")
    meeting_dir.mkdir(parents=True)
    original_path = meeting_dir / "original.wav"
    original_path.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
    db.add(
        MediaAsset(
            meeting_id=meeting.id,
            kind="original",
            original_name="meeting.wav",
            storage_key=f"meetings/{meeting.id}/original.wav",
            mime_type="audio/wav",
            size_bytes=original_path.stat().st_size,
        )
    )
    db.add(
        ProcessingJob(
            meeting_id=meeting.id,
            stage="analyze",
            status="succeeded",
            attempt=1,
        )
    )
    db.commit()
    return meeting.id


def test_export_separates_review_status_and_delete_removes_all_data(tmp_path: Path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'export.db'}", connect_args={"check_same_thread": False}
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")
    with factory() as db:
        meeting_id = create_exportable_meeting(db, storage)

    def override_db() -> Generator[Session, None, None]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        client = TestClient(app)
        json_response = client.get(
            f"/api/meetings/{meeting_id}/export", params={"format": "json"}
        )
        assert json_response.status_code == 200
        body = json_response.json()
        assert body["schema_version"] == "meetingmind-export-v1"
        assert [item["kind"] for item in body["analysis"]["confirmed"]] == ["decision"]
        assert [item["kind"] for item in body["analysis"]["proposed"]] == ["action_item"]
        assert "Этот вывод отклонён" not in json_response.text
        assert body["analysis"]["confirmed"][0]["evidence"][0]["text"] == (
            "Релиз делаем в пятницу."
        )

        markdown = client.get(
            f"/api/meetings/{meeting_id}/export", params={"format": "markdown"}
        )
        assert markdown.status_code == 200
        assert "## Подтверждено" in markdown.text
        assert "## Предложено — требует проверки" in markdown.text
        assert "не являются установленными фактами" in markdown.text
        assert "[00:01](#segment-1)" in markdown.text

        deleted = client.delete(f"/api/meetings/{meeting_id}")
        assert deleted.status_code == 204
        assert not storage.path_for(f"meetings/{meeting_id}").exists()
        with factory() as db:
            assert db.get(Meeting, meeting_id) is None
            assert db.scalar(select(Finding)) is None
            assert db.scalar(select(TranscriptSegment)) is None
    finally:
        app.dependency_overrides.clear()


def test_export_rejects_stale_protocol_and_delete_rejects_active_job(tmp_path: Path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'stale.db'}", connect_args={"check_same_thread": False}
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")
    with factory() as db:
        meeting_id = create_exportable_meeting(db, storage)
        segment = db.scalar(
            select(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id)
        )
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.meeting_id == meeting_id))
        assert segment is not None and job is not None
        segment.edited_text = "Релиз перенесли на понедельник."
        job.status = "running"
        db.commit()

    def override_db() -> Generator[Session, None, None]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        client = TestClient(app)
        export = client.get(
            f"/api/meetings/{meeting_id}/export", params={"format": "json"}
        )
        assert export.status_code == 409
        assert "устарел" in export.json()["detail"]

        deleted = client.delete(f"/api/meetings/{meeting_id}")
        assert deleted.status_code == 409
        assert storage.path_for(f"meetings/{meeting_id}").exists()
        with factory() as db:
            assert db.get(Meeting, meeting_id) is not None
    finally:
        app.dependency_overrides.clear()
