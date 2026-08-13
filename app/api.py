from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from redis import Redis
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.exports import (
    ExportUnavailableError,
    build_meeting_export,
    export_filename,
    render_json,
    render_markdown,
)
from app.jobs import enqueue_job
from app.media import InvalidMediaError, LocalStorage, UploadTooLargeError, get_storage
from app.models import MediaAsset
from app.schemas import (
    DiarizationRequest,
    FindingOut,
    FindingUpdate,
    HealthOut,
    MeetingDetailOut,
    MeetingSummaryOut,
    SpeakerOut,
    SpeakerUpdate,
    TranscriptSegmentOut,
    TranscriptSegmentUpdate,
)
from app.services import (
    create_meeting,
    create_retry_job,
    delete_meeting,
    ensure_analysis_job,
    ensure_diarization_job,
    ensure_transcription_job,
    get_meeting,
    list_meetings,
    make_stale_job_retryable,
    mark_enqueue_failed,
    update_finding,
    update_speaker_name,
    update_transcript_segment,
)

router = APIRouter()


def get_enqueue() -> Callable[[str, str, str], None]:
    return enqueue_job


@router.get("/health", response_model=HealthOut)
def health() -> HealthOut:
    return HealthOut(status="ok")


@router.get("/ready", response_model=HealthOut)
def readiness(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HealthOut:
    try:
        db.execute(text("SELECT 1"))
        Redis.from_url(settings.redis_url).ping()
        get_storage().root.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Service dependencies are not ready") from exc
    return HealthOut(status="ready")


@router.get("/api/meetings", response_model=list[MeetingSummaryOut])
def meetings_index(db: Session = Depends(get_db)) -> list[MeetingSummaryOut]:
    return [MeetingSummaryOut.model_validate(item) for item in list_meetings(db)]


@router.post(
    "/api/meetings",
    response_model=MeetingDetailOut,
    status_code=status.HTTP_201_CREATED,
)
def meetings_create(
    title: str = Form(...),
    description: str | None = Form(None),
    language: str = Form("ru"),
    media: UploadFile = File(...),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: LocalStorage = Depends(get_storage),
    enqueue: Callable[[str, str, str], None] = Depends(get_enqueue),
) -> MeetingDetailOut:
    try:
        meeting, job = create_meeting(
            db,
            storage,
            settings,
            title=title,
            description=description,
            language=language,
            original_name=media.filename,
            stream=media.file,
        )
    except (InvalidMediaError, UploadTooLargeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Не удалось сохранить встречу.") from exc

    try:
        enqueue(job.stage, meeting.id, job.id)
    except Exception as exc:
        mark_enqueue_failed(db, meeting.id, job.id)
        raise HTTPException(
            status_code=503, detail="Не удалось поставить запись в очередь."
        ) from exc

    created = get_meeting(db, meeting.id)
    if created is None:
        raise HTTPException(status_code=500, detail="Встреча не найдена после создания.")
    return MeetingDetailOut.model_validate(created)


@router.get("/api/meetings/{meeting_id}", response_model=MeetingDetailOut)
def meetings_show(meeting_id: str, db: Session = Depends(get_db)) -> MeetingDetailOut:
    meeting = get_meeting(db, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена.")
    return MeetingDetailOut.model_validate(meeting)


@router.get("/api/meetings/{meeting_id}/export")
def meetings_export(
    meeting_id: str,
    format: str,
    db: Session = Depends(get_db),
) -> Response:
    meeting = get_meeting(db, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена.")
    try:
        document = build_meeting_export(meeting)
    except ExportUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if format == "json":
        content = render_json(document)
        media_type = "application/json"
        filename = export_filename(meeting.title, "json")
    elif format == "markdown":
        content = render_markdown(document)
        media_type = "text/markdown"
        filename = export_filename(meeting.title, "md")
    else:
        raise HTTPException(status_code=422, detail="Доступны форматы markdown и json.")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/api/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def meetings_delete(
    meeting_id: str,
    db: Session = Depends(get_db),
    storage: LocalStorage = Depends(get_storage),
) -> Response:
    meeting = get_meeting(db, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена.")
    try:
        delete_meeting(db, storage, meeting)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/api/meetings/{meeting_id}/retry", response_model=MeetingDetailOut)
def meetings_retry(
    meeting_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    enqueue: Callable[[str, str, str], None] = Depends(get_enqueue),
) -> MeetingDetailOut:
    meeting = get_meeting(db, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена.")
    if not make_stale_job_retryable(
        db,
        meeting,
        settings.transcription_timeout_seconds,
    ):
        raise HTTPException(status_code=409, detail="Повтор доступен только после ошибки.")
    job = create_retry_job(db, meeting)
    try:
        enqueue(job.stage, meeting.id, job.id)
    except Exception as exc:
        mark_enqueue_failed(db, meeting.id, job.id)
        raise HTTPException(
            status_code=503, detail="Не удалось поставить запись в очередь."
        ) from exc
    refreshed = get_meeting(db, meeting.id)
    if refreshed is None:
        raise HTTPException(status_code=500, detail="Встреча не найдена после повтора.")
    return MeetingDetailOut.model_validate(refreshed)


@router.post("/api/meetings/{meeting_id}/transcribe", response_model=MeetingDetailOut)
def meetings_transcribe(
    meeting_id: str,
    db: Session = Depends(get_db),
    enqueue: Callable[[str, str, str], None] = Depends(get_enqueue),
) -> MeetingDetailOut:
    meeting = get_meeting(db, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена.")
    if meeting.status != "ready":
        raise HTTPException(
            status_code=409,
            detail="Расшифровку можно запустить после подготовки аудио.",
        )
    job, should_enqueue = ensure_transcription_job(db, meeting)
    if should_enqueue:
        try:
            enqueue(job.stage, meeting.id, job.id)
        except Exception as exc:
            mark_enqueue_failed(db, meeting.id, job.id)
            raise HTTPException(
                status_code=503,
                detail="Не удалось поставить расшифровку в очередь.",
            ) from exc
    refreshed = get_meeting(db, meeting.id)
    if refreshed is None:
        raise HTTPException(status_code=500, detail="Встреча не найдена после запуска.")
    return MeetingDetailOut.model_validate(refreshed)


@router.post("/api/meetings/{meeting_id}/diarize", response_model=MeetingDetailOut)
def meetings_diarize(
    meeting_id: str,
    payload: DiarizationRequest,
    db: Session = Depends(get_db),
    enqueue: Callable[[str, str, str], None] = Depends(get_enqueue),
) -> MeetingDetailOut:
    meeting = get_meeting(db, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена.")
    if meeting.status not in ("transcribed", "diarized"):
        raise HTTPException(
            status_code=409,
            detail="Разделение участников доступно после расшифровки.",
        )
    meeting.speaker_count = payload.speaker_count
    db.commit()
    job, should_enqueue = ensure_diarization_job(db, meeting)
    if should_enqueue:
        try:
            enqueue(job.stage, meeting.id, job.id)
        except Exception as exc:
            mark_enqueue_failed(db, meeting.id, job.id)
            raise HTTPException(
                status_code=503,
                detail="Не удалось поставить диаризацию в очередь.",
            ) from exc
    refreshed = get_meeting(db, meeting.id)
    if refreshed is None:
        raise HTTPException(status_code=500, detail="Встреча не найдена после запуска.")
    return MeetingDetailOut.model_validate(refreshed)


@router.post("/api/meetings/{meeting_id}/analyze", response_model=MeetingDetailOut)
def meetings_analyze(
    meeting_id: str,
    db: Session = Depends(get_db),
    enqueue: Callable[[str, str, str], None] = Depends(get_enqueue),
) -> MeetingDetailOut:
    meeting = get_meeting(db, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="Встреча не найдена.")
    if meeting.status not in ("transcribed", "diarized", "analyzed"):
        raise HTTPException(status_code=409, detail="Протокол доступен после расшифровки.")
    job, should_enqueue = ensure_analysis_job(db, meeting)
    if should_enqueue:
        try:
            enqueue(job.stage, meeting.id, job.id)
        except Exception as exc:
            mark_enqueue_failed(db, meeting.id, job.id)
            raise HTTPException(
                status_code=503, detail="Не удалось поставить анализ в очередь."
            ) from exc
    refreshed = get_meeting(db, meeting.id)
    if refreshed is None:
        raise HTTPException(status_code=500, detail="Встреча не найдена после запуска.")
    return MeetingDetailOut.model_validate(refreshed)


@router.patch(
    "/api/transcript-segments/{segment_id}",
    response_model=TranscriptSegmentOut,
)
def transcript_segment_update(
    segment_id: str,
    payload: TranscriptSegmentUpdate,
    db: Session = Depends(get_db),
) -> TranscriptSegmentOut:
    try:
        segment = update_transcript_segment(db, segment_id, payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if segment is None:
        raise HTTPException(status_code=404, detail="Сегмент расшифровки не найден.")
    return TranscriptSegmentOut.model_validate(segment)


@router.patch("/api/speakers/{speaker_id}", response_model=SpeakerOut)
def speaker_update(
    speaker_id: str,
    payload: SpeakerUpdate,
    db: Session = Depends(get_db),
) -> SpeakerOut:
    try:
        speaker = update_speaker_name(db, speaker_id, payload.display_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if speaker is None:
        raise HTTPException(status_code=404, detail="Участник не найден.")
    return SpeakerOut.model_validate(speaker)


@router.patch("/api/findings/{finding_id}", response_model=FindingOut)
def finding_update(
    finding_id: str,
    payload: FindingUpdate,
    db: Session = Depends(get_db),
) -> FindingOut:
    try:
        finding = update_finding(db, finding_id, **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if finding is None:
        raise HTTPException(status_code=404, detail="Вывод не найден.")
    return FindingOut.model_validate(finding)


@router.get("/api/media/{asset_id}")
def media_download(
    asset_id: str,
    db: Session = Depends(get_db),
    storage: LocalStorage = Depends(get_storage),
) -> FileResponse:
    asset = db.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Файл не найден.")
    path = storage.path_for(asset.storage_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл отсутствует в хранилище.")
    download_name = asset.original_name or Path(asset.storage_key).name
    return FileResponse(path, media_type=asset.mime_type, filename=download_name)
