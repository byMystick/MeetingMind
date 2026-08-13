from __future__ import annotations

import logging
from datetime import UTC, timedelta
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.analysis import transcript_revision
from app.config import Settings
from app.media import LocalStorage
from app.models import (
    AnalysisRun,
    Finding,
    MediaAsset,
    Meeting,
    ProcessingJob,
    Speaker,
    TranscriptSegment,
    utc_now,
)

logger = logging.getLogger(__name__)


def create_meeting(
    db: Session,
    storage: LocalStorage,
    settings: Settings,
    *,
    title: str,
    description: str | None,
    language: str,
    original_name: str | None,
    stream: BinaryIO,
) -> tuple[Meeting, ProcessingJob]:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Название встречи обязательно.")
    if len(clean_title) > 200:
        raise ValueError("Название встречи не должно превышать 200 символов.")

    meeting = Meeting(
        title=clean_title,
        description=description.strip() if description and description.strip() else None,
        language=language,
        status="uploaded",
        current_stage="upload",
    )
    db.add(meeting)
    db.flush()
    saved_storage_key: str | None = None

    try:
        stored = storage.save_upload(
            stream, meeting_id=meeting.id, max_bytes=settings.max_upload_bytes
        )
        saved_storage_key = stored.storage_key
        meeting.media_assets.append(
            MediaAsset(
                kind="original",
                original_name=Path(original_name).name[:255] if original_name else None,
                storage_key=stored.storage_key,
                mime_type=stored.mime_type,
                size_bytes=stored.size_bytes,
                sha256=stored.sha256,
            )
        )
        job = ProcessingJob(meeting_id=meeting.id, stage="prepare", status="queued", attempt=1)
        db.add(job)
        meeting.status = "queued"
        meeting.current_stage = "prepare"
        db.commit()
        return meeting, job
    except Exception:
        db.rollback()
        storage.delete(f"meetings/{meeting.id}/original.part")
        if saved_storage_key is not None:
            storage.delete(saved_storage_key)
        raise


def list_meetings(db: Session) -> list[Meeting]:
    return list(db.scalars(select(Meeting).order_by(Meeting.created_at.desc())).all())


def get_meeting(db: Session, meeting_id: str) -> Meeting | None:
    statement = (
        select(Meeting)
        .where(Meeting.id == meeting_id)
        .options(
            selectinload(Meeting.media_assets),
            selectinload(Meeting.jobs),
            selectinload(Meeting.transcript_segments).selectinload(TranscriptSegment.speaker),
            selectinload(Meeting.speakers),
            selectinload(Meeting.analysis_runs)
            .selectinload(AnalysisRun.findings)
            .selectinload(Finding.evidence),
        )
    )
    meeting = db.scalar(statement)
    if meeting is not None:
        revision = transcript_revision(meeting.transcript_segments, meeting.speakers)
        for run in meeting.analysis_runs:
            run.is_stale = run.input_revision != revision
    return meeting


def delete_meeting(db: Session, storage: LocalStorage, meeting: Meeting) -> None:
    active_job = next(
        (job for job in meeting.jobs if job.status in {"queued", "running"}), None
    )
    if active_job is not None:
        raise ValueError("Дождитесь завершения текущей обработки перед удалением.")

    quarantined = storage.quarantine_meeting(meeting.id)
    try:
        db.delete(meeting)
        db.commit()
    except Exception:
        db.rollback()
        if quarantined is not None:
            storage.restore_meeting(quarantined)
        raise

    if quarantined is not None:
        try:
            storage.purge_meeting(quarantined)
        except OSError:
            logger.exception(
                "Failed to purge quarantined meeting media meeting_id=%s stage=delete attempt=1",
                meeting.id,
            )


def create_retry_job(db: Session, meeting: Meeting) -> ProcessingJob:
    if not meeting.jobs:
        raise ValueError("У встречи нет задания для повторного запуска.")
    latest_job = max(meeting.jobs, key=lambda item: item.created_at)
    return create_stage_job(db, meeting, latest_job.stage)


def make_stale_job_retryable(
    db: Session,
    meeting: Meeting,
    timeout_seconds: int,
) -> bool:
    if meeting.status == "failed":
        return True
    if not meeting.jobs:
        return False

    latest_job = max(meeting.jobs, key=lambda item: item.created_at)
    if latest_job.status != "running" or latest_job.started_at is None:
        return False

    started_at = latest_job.started_at
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    if utc_now() - started_at <= timedelta(seconds=timeout_seconds):
        return False

    safe_message = "Предыдущая обработка была прервана. Можно запустить новую попытку."
    latest_job.status = "failed"
    latest_job.error_code = "processing_interrupted"
    latest_job.safe_error_message = safe_message
    latest_job.finished_at = utc_now()
    meeting.status = "failed"
    meeting.error_code = "processing_interrupted"
    meeting.safe_error_message = safe_message
    db.commit()
    return True


def create_stage_job(
    db: Session,
    meeting: Meeting,
    stage: str,
) -> ProcessingJob:
    previous_attempt = max(
        (job.attempt for job in meeting.jobs if job.stage == stage),
        default=0,
    )
    job = ProcessingJob(
        stage=stage,
        status="queued",
        attempt=previous_attempt + 1,
    )
    meeting.jobs.append(job)
    meeting.status = {
        "prepare": "queued",
        "transcribe": "transcription_queued",
        "diarize": "diarization_queued",
        "analyze": "analysis_queued",
    }[stage]
    meeting.current_stage = stage
    meeting.error_code = None
    meeting.safe_error_message = None
    db.commit()
    return job


def ensure_transcription_job(
    db: Session,
    meeting: Meeting,
) -> tuple[ProcessingJob, bool]:
    existing = db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.meeting_id == meeting.id,
            ProcessingJob.stage == "transcribe",
            ProcessingJob.status.in_(("queued", "running", "succeeded")),
        )
        .order_by(ProcessingJob.created_at.desc())
    )
    if existing is not None:
        return existing, existing.status == "queued"
    return create_stage_job(db, meeting, "transcribe"), True


def ensure_diarization_job(
    db: Session,
    meeting: Meeting,
) -> tuple[ProcessingJob, bool]:
    existing = db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.meeting_id == meeting.id,
            ProcessingJob.stage == "diarize",
            ProcessingJob.status.in_(("queued", "running")),
        )
        .order_by(ProcessingJob.created_at.desc())
    )
    if existing is not None:
        return existing, existing.status == "queued"
    return create_stage_job(db, meeting, "diarize"), True


def ensure_analysis_job(db: Session, meeting: Meeting) -> tuple[ProcessingJob, bool]:
    existing = db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.meeting_id == meeting.id,
            ProcessingJob.stage == "analyze",
            ProcessingJob.status.in_(("queued", "running")),
        )
        .order_by(ProcessingJob.created_at.desc())
    )
    if existing is not None:
        return existing, existing.status == "queued"
    return create_stage_job(db, meeting, "analyze"), True


def mark_enqueue_failed(db: Session, meeting_id: str, job_id: str) -> None:
    meeting = db.get(Meeting, meeting_id)
    job = db.get(ProcessingJob, job_id)
    if meeting is None or job is None:
        return
    safe_message = "Очередь обработки временно недоступна. Повторите попытку."
    meeting.status = "failed"
    meeting.error_code = "queue_unavailable"
    meeting.safe_error_message = safe_message
    job.status = "failed"
    job.error_code = "queue_unavailable"
    job.safe_error_message = safe_message
    job.finished_at = utc_now()
    db.commit()


def update_transcript_segment(
    db: Session,
    segment_id: str,
    text: str | None,
) -> TranscriptSegment | None:
    segment = db.get(TranscriptSegment, segment_id)
    if segment is None:
        return None
    if text is None:
        segment.edited_text = None
    else:
        cleaned = text.strip()
        if len(cleaned) > 10_000:
            raise ValueError("Сегмент расшифровки слишком длинный.")
        segment.edited_text = None if cleaned == segment.original_text else cleaned
    db.commit()
    db.refresh(segment)
    return segment


def update_speaker_name(
    db: Session,
    speaker_id: str,
    display_name: str | None,
) -> Speaker | None:
    speaker = db.get(Speaker, speaker_id)
    if speaker is None:
        return None
    cleaned = display_name.strip() if display_name else ""
    if len(cleaned) > 100:
        raise ValueError("Имя участника не должно превышать 100 символов.")
    speaker.display_name = cleaned or None
    db.commit()
    db.refresh(speaker)
    return speaker


def update_finding(
    db: Session,
    finding_id: str,
    *,
    title: str | None,
    text: str | None,
    assignee: str | None,
    due_date: str | None,
    review_status: str | None,
) -> Finding | None:
    finding = db.get(Finding, finding_id)
    if finding is None:
        return None
    if review_status is not None and review_status not in {"proposed", "confirmed", "rejected"}:
        raise ValueError("Неизвестный статус проверки.")
    if text is not None:
        finding.text = text.strip()
    if title is not None:
        finding.title = title.strip() or None
    if assignee is not None:
        finding.assignee = assignee.strip() or None
    if due_date is not None:
        finding.due_date = due_date.strip() or None
    if review_status is not None:
        finding.review_status = review_status
    finding.edited_by_user = True
    db.commit()
    return db.scalar(
        select(Finding).where(Finding.id == finding_id).options(selectinload(Finding.evidence))
    )
