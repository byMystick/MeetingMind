from __future__ import annotations

from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings
from app.media import LocalStorage
from app.models import MediaAsset, Meeting, ProcessingJob, utc_now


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
        .options(selectinload(Meeting.media_assets), selectinload(Meeting.jobs))
    )
    return db.scalar(statement)


def create_retry_job(db: Session, meeting: Meeting) -> ProcessingJob:
    previous_attempt = max((job.attempt for job in meeting.jobs), default=0)
    job = ProcessingJob(
        stage="prepare",
        status="queued",
        attempt=previous_attempt + 1,
    )
    meeting.jobs.append(job)
    meeting.status = "queued"
    meeting.current_stage = "prepare"
    meeting.error_code = None
    meeting.safe_error_message = None
    db.commit()
    return job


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
