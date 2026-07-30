from __future__ import annotations

import json
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.media import LocalStorage, get_storage
from app.models import MediaAsset, Meeting, ProcessingJob, TranscriptSegment, utc_now
from app.transcription import TranscriptionEngine, TranscriptionError, WhisperCppEngine

logger = logging.getLogger(__name__)


class PreparationError(RuntimeError):
    pass


def _run_command(command: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _probe_duration_ms(path: Path, settings: Settings) -> int:
    result = _run_command(
        [
            settings.ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        timeout=60,
    )
    try:
        duration = float(json.loads(result.stdout)["format"]["duration"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise PreparationError("FFprobe did not return a valid duration") from exc
    return round(duration * 1000)


def run_preparation(
    meeting_id: str,
    job_id: str,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    storage: LocalStorage | None = None,
    settings: Settings | None = None,
) -> bool:
    active_settings = settings or get_settings()
    active_storage = storage or get_storage()

    with session_factory() as db:
        meeting = db.get(Meeting, meeting_id)
        job = db.get(ProcessingJob, job_id)
        if meeting is None or job is None:
            logger.error(
                "Preparation target is missing",
                extra={"meeting_id": meeting_id, "job_id": job_id, "stage": "prepare"},
            )
            return False
        if job.status == "succeeded":
            return True

        original = db.scalar(
            select(MediaAsset).where(
                MediaAsset.meeting_id == meeting_id, MediaAsset.kind == "original"
            )
        )
        if original is None:
            _mark_failed(db, meeting, job, "original_missing", "Исходный файл не найден.")
            return False

        job.status = "running"
        job.started_at = utc_now()
        meeting.status = "preparing"
        meeting.current_stage = "prepare"
        db.commit()

        source_path = active_storage.path_for(original.storage_key)
        output_key = f"meetings/{meeting_id}/normalized.wav"
        output_path = active_storage.path_for(output_key)
        temporary_path = output_path.with_suffix(".wav.part")
        output_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            _run_command(
                [
                    active_settings.ffmpeg_bin,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(source_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    "-f",
                    "wav",
                    str(temporary_path),
                ],
                timeout=4 * 60 * 60,
            )
            duration_ms = _probe_duration_ms(temporary_path, active_settings)
            os.replace(temporary_path, output_path)

            normalized = db.scalar(
                select(MediaAsset).where(
                    MediaAsset.meeting_id == meeting_id,
                    MediaAsset.kind == "normalized_audio",
                )
            )
            size_bytes = output_path.stat().st_size
            if normalized is None:
                normalized = MediaAsset(
                    meeting_id=meeting_id,
                    kind="normalized_audio",
                    original_name="normalized.wav",
                    storage_key=output_key,
                    mime_type="audio/wav",
                    size_bytes=size_bytes,
                    duration_ms=duration_ms,
                )
                db.add(normalized)
            else:
                normalized.storage_key = output_key
                normalized.size_bytes = size_bytes
                normalized.duration_ms = duration_ms

            original.duration_ms = duration_ms
            meeting.duration_ms = duration_ms
            meeting.status = "ready"
            meeting.current_stage = "prepared"
            meeting.error_code = None
            meeting.safe_error_message = None
            job.status = "succeeded"
            job.finished_at = utc_now()
            job.error_code = None
            job.safe_error_message = None
            db.commit()
            logger.info(
                "Preparation completed",
                extra={
                    "meeting_id": meeting_id,
                    "job_id": job_id,
                    "stage": "prepare",
                    "attempt": job.attempt,
                },
            )
            return True
        except (subprocess.SubprocessError, OSError, PreparationError) as exc:
            temporary_path.unlink(missing_ok=True)
            logger.exception(
                "Preparation failed",
                extra={
                    "meeting_id": meeting_id,
                    "job_id": job_id,
                    "stage": "prepare",
                    "attempt": job.attempt,
                },
            )
            _mark_failed(
                db,
                meeting,
                job,
                "media_preparation_failed",
                "Не удалось подготовить аудио. Проверьте файл и повторите обработку.",
            )
            raise PreparationError("Media preparation failed") from exc


def run_transcription(
    meeting_id: str,
    job_id: str,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    storage: LocalStorage | None = None,
    settings: Settings | None = None,
    engine: TranscriptionEngine | None = None,
) -> bool:
    active_settings = settings or get_settings()
    active_storage = storage or get_storage()
    active_engine = engine or WhisperCppEngine(active_settings)

    with session_factory() as db:
        meeting = db.get(Meeting, meeting_id)
        job = db.get(ProcessingJob, job_id)
        if meeting is None or job is None:
            logger.error(
                "Transcription target is missing",
                extra={"meeting_id": meeting_id, "job_id": job_id, "stage": "transcribe"},
            )
            return False
        if job.status == "succeeded":
            return True

        normalized = db.scalar(
            select(MediaAsset).where(
                MediaAsset.meeting_id == meeting_id,
                MediaAsset.kind == "normalized_audio",
            )
        )
        if normalized is None:
            _mark_failed(
                db,
                meeting,
                job,
                "normalized_audio_missing",
                "Подготовленный аудиофайл не найден.",
            )
            return False

        job.status = "running"
        job.started_at = utc_now()
        meeting.status = "transcribing"
        meeting.current_stage = "transcribe"
        db.commit()

        try:
            segments = active_engine.transcribe(
                active_storage.path_for(normalized.storage_key),
                meeting.language,
            )
            db.execute(
                delete(TranscriptSegment).where(TranscriptSegment.meeting_id == meeting_id)
            )
            db.add_all(
                [
                    TranscriptSegment(
                        meeting_id=meeting_id,
                        sequence=sequence,
                        start_ms=segment.start_ms,
                        end_ms=segment.end_ms,
                        original_text=segment.text,
                        confidence=segment.confidence,
                    )
                    for sequence, segment in enumerate(segments)
                ]
            )
            meeting.status = "transcribed"
            meeting.current_stage = "transcribed"
            meeting.error_code = None
            meeting.safe_error_message = None
            job.status = "succeeded"
            job.finished_at = utc_now()
            job.error_code = None
            job.safe_error_message = None
            db.commit()
            logger.info(
                "Transcription completed",
                extra={
                    "meeting_id": meeting_id,
                    "job_id": job_id,
                    "stage": "transcribe",
                    "attempt": job.attempt,
                },
            )
            return True
        except (OSError, TranscriptionError) as exc:
            logger.exception(
                "Transcription failed",
                extra={
                    "meeting_id": meeting_id,
                    "job_id": job_id,
                    "stage": "transcribe",
                    "attempt": job.attempt,
                },
            )
            _mark_failed(
                db,
                meeting,
                job,
                "transcription_failed",
                "Не удалось расшифровать аудио. Проверьте модель и повторите обработку.",
            )
            raise TranscriptionError("Meeting transcription failed") from exc


def _mark_failed(
    db: Session,
    meeting: Meeting,
    job: ProcessingJob,
    error_code: str,
    safe_message: str,
) -> None:
    meeting.status = "failed"
    meeting.error_code = error_code
    meeting.safe_error_message = safe_message
    job.status = "failed"
    job.error_code = error_code
    job.safe_error_message = safe_message
    job.finished_at = utc_now()
    db.commit()
