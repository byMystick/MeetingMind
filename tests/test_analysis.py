from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.analysis import AnalysisResult, ProposedFinding, transcript_revision
from app.models import AnalysisRun, Base, Finding, Meeting, ProcessingJob, TranscriptSegment
from app.processing import run_analysis


class FakeAnalysisEngine:
    provider = "fake-local"
    model = "test-model"

    def analyze(self, segments, speakers):  # type: ignore[no-untyped-def]
        return AnalysisResult(
            findings=[
                ProposedFinding(
                    kind="decision",
                    title="Выбор",
                    text="Использовать локальную обработку.",
                    confidence=0.9,
                    evidence=["S000001"],
                )
            ]
        )


def test_analysis_persists_evidence_and_revision(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'analysis.db'}")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    with factory() as db:
        meeting = Meeting(title="Тест", status="diarized", current_stage="diarized")
        db.add(meeting)
        db.flush()
        segment = TranscriptSegment(
            meeting_id=meeting.id,
            sequence=0,
            start_ms=0,
            end_ms=1000,
            original_text="Работаем локально.",
        )
        job = ProcessingJob(meeting_id=meeting.id, stage="analyze", status="queued")
        db.add_all([segment, job])
        db.commit()
        meeting_id, job_id, segment_id = meeting.id, job.id, segment.id

    assert run_analysis(meeting_id, job_id, session_factory=factory, engine=FakeAnalysisEngine())
    with factory() as db:
        run = db.scalar(select(AnalysisRun))
        finding = db.scalar(select(Finding))
        assert run is not None and run.status == "succeeded"
        assert finding is not None and finding.evidence[0].segment_id == segment_id
        segment = db.get(TranscriptSegment, segment_id)
        assert segment is not None
        segment.edited_text = "Работаем только локально."
        db.commit()
        assert run.input_revision != transcript_revision([segment], [])


def test_result_requires_evidence() -> None:
    try:
        ProposedFinding(kind="summary", text="Без опоры", evidence=[])
    except Exception:
        return
    raise AssertionError("Finding without evidence must be rejected")
