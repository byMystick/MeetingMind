from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class MediaAssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    original_name: str | None
    mime_type: str
    size_bytes: int
    duration_ms: int | None
    created_at: datetime


class ProcessingJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    stage: str
    status: str
    attempt: int
    error_code: str | None
    safe_error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class TranscriptSegmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sequence: int
    start_ms: int
    end_ms: int
    original_text: str
    edited_text: str | None
    confidence: float | None
    updated_at: datetime


class TranscriptSegmentUpdate(BaseModel):
    text: str | None = Field(default=None, max_length=10_000)


class MeetingSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str | None
    language: str
    status: str
    current_stage: str
    duration_ms: int | None
    error_code: str | None
    safe_error_message: str | None
    created_at: datetime
    updated_at: datetime


class MeetingDetailOut(MeetingSummaryOut):
    media_assets: list[MediaAssetOut]
    jobs: list[ProcessingJobOut]
    transcript_segments: list[TranscriptSegmentOut]


class HealthOut(BaseModel):
    status: str
