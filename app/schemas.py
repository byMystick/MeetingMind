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
    speaker_id: str | None
    updated_at: datetime


class TranscriptSegmentUpdate(BaseModel):
    text: str | None = Field(default=None, max_length=10_000)


class SpeakerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    label: str
    display_name: str | None
    sort_order: int
    updated_at: datetime


class SpeakerUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=100)


class FindingEvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    segment_id: str


class FindingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    title: str | None
    text: str
    assignee: str | None
    due_date: str | None
    review_status: str
    confidence: float | None
    edited_by_user: bool
    sort_order: int
    evidence: list[FindingEvidenceOut]


class AnalysisRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    provider: str
    model: str
    prompt_version: str
    input_revision: str
    status: str
    is_stale: bool = False
    created_at: datetime
    finished_at: datetime | None
    findings: list[FindingOut]


class FindingUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=240)
    text: str | None = Field(default=None, min_length=1, max_length=5000)
    assignee: str | None = Field(default=None, max_length=160)
    due_date: str | None = Field(default=None, max_length=40)
    review_status: str | None = None


class DiarizationRequest(BaseModel):
    speaker_count: int = Field(ge=1, le=20)


class MeetingSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str | None
    language: str
    status: str
    current_stage: str
    duration_ms: int | None
    speaker_count: int | None
    error_code: str | None
    safe_error_message: str | None
    created_at: datetime
    updated_at: datetime


class MeetingDetailOut(MeetingSummaryOut):
    media_assets: list[MediaAssetOut]
    jobs: list[ProcessingJobOut]
    transcript_segments: list[TranscriptSegmentOut]
    speakers: list[SpeakerOut]
    analysis_runs: list[AnalysisRunOut]


class HealthOut(BaseModel):
    status: str
