import subprocess
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.analysis import AnalysisResult, ProposedFinding
from app.config import Settings
from app.diarization import DiarizedTurn
from app.exports import build_meeting_export, render_json, render_markdown
from app.media import LocalStorage
from app.models import Base, Finding, MediaAsset, Meeting, ProcessingJob
from app.processing import run_analysis, run_diarization, run_preparation, run_transcription
from app.services import delete_meeting, get_meeting
from app.transcription import TranscribedSegment


class E2ETranscriptionEngine:
    def transcribe(self, audio_path: Path, language: str) -> list[TranscribedSegment]:
        assert audio_path.is_file() and language == "ru"
        return [
            TranscribedSegment(0, 900, "Выпускаем версию в пятницу.", 0.94),
            TranscribedSegment(900, 1800, "Анна готовит заметки к релизу.", 0.92),
        ]


class E2EDiarizationEngine:
    def diarize(self, audio_path: Path) -> list[DiarizedTurn]:
        assert audio_path.is_file()
        return [
            DiarizedTurn(0, 900, "SPEAKER_00"),
            DiarizedTurn(900, 1800, "SPEAKER_01"),
        ]


class E2EAnalysisEngine:
    provider = "test"
    model = "deterministic-test"

    def analyze(self, segments: object, speakers: object) -> AnalysisResult:
        return AnalysisResult(
            findings=[
                ProposedFinding(
                    kind="decision",
                    title="Дата релиза",
                    text="Версия выходит в пятницу.",
                    evidence=["S000001"],
                ),
                ProposedFinding(
                    kind="action_item",
                    text="Анна готовит заметки к релизу.",
                    assignee="Анна",
                    evidence=["S000002"],
                ),
            ]
        )


def test_main_workflow_from_media_to_export_and_delete(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'e2e.db'}")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")
    settings = Settings(_env_file=None, storage_root=storage.root)

    with factory() as db:
        meeting = Meeting(title="Сквозная проверка", language="ru")
        db.add(meeting)
        db.flush()
        original_key = f"meetings/{meeting.id}/original.wav"
        original_path = storage.path_for(original_key)
        original_path.parent.mkdir(parents=True)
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
                "sine=frequency=440:duration=2",
                str(original_path),
            ],
            check=True,
        )
        prepare = ProcessingJob(meeting_id=meeting.id, stage="prepare", status="queued")
        db.add_all(
            [
                MediaAsset(
                    meeting_id=meeting.id,
                    kind="original",
                    original_name="meeting.wav",
                    storage_key=original_key,
                    mime_type="audio/wav",
                    size_bytes=original_path.stat().st_size,
                ),
                prepare,
            ]
        )
        db.commit()
        meeting_id, prepare_id = meeting.id, prepare.id

    assert run_preparation(
        meeting_id,
        prepare_id,
        session_factory=factory,
        storage=storage,
        settings=settings,
    )
    with factory() as db:
        transcribe = ProcessingJob(
            meeting_id=meeting_id, stage="transcribe", status="queued"
        )
        db.add(transcribe)
        db.commit()
        transcribe_id = transcribe.id
    assert run_transcription(
        meeting_id,
        transcribe_id,
        session_factory=factory,
        storage=storage,
        settings=settings,
        engine=E2ETranscriptionEngine(),
    )

    with factory() as db:
        diarize = ProcessingJob(meeting_id=meeting_id, stage="diarize", status="queued")
        db.add(diarize)
        db.commit()
        diarize_id = diarize.id
    assert run_diarization(
        meeting_id,
        diarize_id,
        session_factory=factory,
        storage=storage,
        settings=settings,
        engine=E2EDiarizationEngine(),
    )

    with factory() as db:
        analyze = ProcessingJob(meeting_id=meeting_id, stage="analyze", status="queued")
        db.add(analyze)
        db.commit()
        analyze_id = analyze.id
    assert run_analysis(
        meeting_id,
        analyze_id,
        session_factory=factory,
        settings=settings,
        engine=E2EAnalysisEngine(),
    )

    with factory() as db:
        finding = db.scalar(
            select(Finding).where(Finding.kind == "decision")
        )
        assert finding is not None
        finding.review_status = "confirmed"
        db.commit()
        meeting = get_meeting(db, meeting_id)
        assert meeting is not None and meeting.status == "analyzed"
        document = build_meeting_export(meeting)
        assert len(document.analysis.confirmed) == 1
        assert len(document.analysis.proposed) == 1
        assert b"meetingmind-export-v1" in render_json(document)
        assert "Расшифровка" in render_markdown(document).decode("utf-8")
        delete_meeting(db, storage, meeting)

    assert not storage.path_for(f"meetings/{meeting_id}").exists()
    with factory() as db:
        assert db.get(Meeting, meeting_id) is None
