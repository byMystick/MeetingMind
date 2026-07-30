import subprocess
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.media import LocalStorage
from app.models import Base, MediaAsset, Meeting, ProcessingJob, TranscriptSegment
from app.processing import run_preparation, run_transcription
from app.transcription import TranscribedSegment


class FakeTranscriptionEngine:
    def transcribe(self, audio_path: Path, language: str) -> list[TranscribedSegment]:
        assert audio_path.is_file()
        assert language == "ru"
        return [
            TranscribedSegment(0, 1200, "Первый сегмент.", 0.91),
            TranscribedSegment(1200, 2500, "Второй сегмент.", 0.87),
        ]


def test_preparation_creates_normalized_audio_and_is_idempotent(tmp_path: Path) -> None:
    database_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{database_path}")
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{database_path}",
        storage_root=storage.root,
    )

    with session_factory() as db:
        meeting = Meeting(title="Проверка обработки")
        db.add(meeting)
        db.flush()
        source_key = f"meetings/{meeting.id}/original.wav"
        source_path = storage.path_for(source_key)
        source_path.parent.mkdir(parents=True)
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-ar",
                "44100",
                str(source_path),
            ],
            check=True,
        )
        source = MediaAsset(
            meeting_id=meeting.id,
            kind="original",
            original_name="source.wav",
            storage_key=source_key,
            mime_type="audio/wav",
            size_bytes=source_path.stat().st_size,
        )
        job = ProcessingJob(meeting_id=meeting.id, stage="prepare", status="queued")
        db.add_all([source, job])
        db.commit()
        meeting_id = meeting.id
        job_id = job.id

    run_preparation(
        meeting_id,
        job_id,
        session_factory=session_factory,
        storage=storage,
        settings=settings,
    )
    run_preparation(
        meeting_id,
        job_id,
        session_factory=session_factory,
        storage=storage,
        settings=settings,
    )

    with session_factory() as db:
        meeting = db.get(Meeting, meeting_id)
        job = db.get(ProcessingJob, job_id)
        normalized = list(
            db.scalars(
                select(MediaAsset).where(
                    MediaAsset.meeting_id == meeting_id,
                    MediaAsset.kind == "normalized_audio",
                )
            )
        )

        assert meeting is not None
        assert meeting.status == "ready"
        assert meeting.current_stage == "prepared"
        assert meeting.duration_ms is not None
        assert 900 <= meeting.duration_ms <= 1100
        assert job is not None
        assert job.status == "succeeded"
        assert len(normalized) == 1
        assert normalized[0].size_bytes > 0


def test_preparation_marks_job_failed_when_original_is_missing(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'missing.db'}")
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")

    with session_factory() as db:
        meeting = Meeting(title="Нет исходника", status="queued", current_stage="prepare")
        db.add(meeting)
        db.flush()
        job = ProcessingJob(meeting_id=meeting.id, stage="prepare", status="queued")
        db.add(job)
        db.commit()
        meeting_id = meeting.id
        job_id = job.id

    run_preparation(
        meeting_id,
        job_id,
        session_factory=session_factory,
        storage=storage,
        settings=Settings(_env_file=None, storage_root=storage.root),
    )

    with session_factory() as db:
        meeting = db.get(Meeting, meeting_id)
        job = db.get(ProcessingJob, job_id)

        assert meeting is not None
        assert meeting.status == "failed"
        assert meeting.error_code == "original_missing"
        assert job is not None
        assert job.status == "failed"


def test_transcription_persists_validated_segments_and_preserves_original(
    tmp_path: Path,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'transcription.db'}")
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")

    with session_factory() as db:
        meeting = Meeting(
            title="Расшифровка",
            language="ru",
            status="transcription_queued",
            current_stage="transcribe",
        )
        db.add(meeting)
        db.flush()
        audio_key = f"meetings/{meeting.id}/normalized.wav"
        audio_path = storage.path_for(audio_key)
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        audio_path.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
        db.add(
            MediaAsset(
                meeting_id=meeting.id,
                kind="normalized_audio",
                original_name="normalized.wav",
                storage_key=audio_key,
                mime_type="audio/wav",
                size_bytes=audio_path.stat().st_size,
            )
        )
        job = ProcessingJob(meeting_id=meeting.id, stage="transcribe", status="queued")
        db.add(job)
        db.commit()
        meeting_id = meeting.id
        job_id = job.id

    assert run_transcription(
        meeting_id,
        job_id,
        session_factory=session_factory,
        storage=storage,
        settings=Settings(_env_file=None, storage_root=storage.root),
        engine=FakeTranscriptionEngine(),
    )

    with session_factory() as db:
        meeting = db.get(Meeting, meeting_id)
        job = db.get(ProcessingJob, job_id)
        segments = list(
            db.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.meeting_id == meeting_id)
                .order_by(TranscriptSegment.sequence)
            )
        )
        assert meeting is not None
        assert meeting.status == "transcribed"
        assert meeting.current_stage == "transcribed"
        assert job is not None
        assert job.status == "succeeded"
        assert [segment.original_text for segment in segments] == [
            "Первый сегмент.",
            "Второй сегмент.",
        ]
        assert all(segment.edited_text is None for segment in segments)
