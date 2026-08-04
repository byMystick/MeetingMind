import dramatiq
from dramatiq.brokers.redis import RedisBroker

from app.config import get_settings
from app.db import SessionLocal
from app.models import Meeting
from app.processing import run_analysis, run_diarization, run_preparation, run_transcription
from app.services import ensure_transcription_job, mark_enqueue_failed

broker = RedisBroker(url=get_settings().redis_url)  # type: ignore[no-untyped-call]
dramatiq.set_broker(broker)


@dramatiq.actor(max_retries=2, min_backoff=10_000, max_backoff=60_000)
def prepare_meeting(meeting_id: str, job_id: str) -> None:
    if not run_preparation(meeting_id, job_id):
        return
    with SessionLocal() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting is None:
            return
        transcription_job, should_enqueue = ensure_transcription_job(db, meeting)
        if should_enqueue:
            try:
                transcribe_meeting.send(meeting_id, transcription_job.id)
            except Exception:
                mark_enqueue_failed(db, meeting_id, transcription_job.id)
                raise


@dramatiq.actor(
    max_retries=2,
    min_backoff=10_000,
    max_backoff=60_000,
    time_limit=get_settings().transcription_timeout_seconds * 1000,
)
def transcribe_meeting(meeting_id: str, job_id: str) -> None:
    run_transcription(meeting_id, job_id)


@dramatiq.actor(
    max_retries=2,
    min_backoff=10_000,
    max_backoff=60_000,
    time_limit=get_settings().diarization_timeout_seconds * 1000,
)
def diarize_meeting(meeting_id: str, job_id: str) -> None:
    run_diarization(meeting_id, job_id)


@dramatiq.actor(
    max_retries=0,
    time_limit=get_settings().analysis_timeout_seconds * 1000,
)
def analyze_meeting(meeting_id: str, job_id: str) -> None:
    run_analysis(meeting_id, job_id)


def enqueue_preparation(meeting_id: str, job_id: str) -> None:
    prepare_meeting.send(meeting_id, job_id)


def enqueue_job(stage: str, meeting_id: str, job_id: str) -> None:
    if stage == "prepare":
        prepare_meeting.send(meeting_id, job_id)
        return
    if stage == "transcribe":
        transcribe_meeting.send(meeting_id, job_id)
        return
    if stage == "diarize":
        diarize_meeting.send(meeting_id, job_id)
        return
    if stage == "analyze":
        analyze_meeting.send(meeting_id, job_id)
        return
    raise ValueError(f"Unsupported processing stage: {stage}")
