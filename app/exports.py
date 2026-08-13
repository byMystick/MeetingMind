from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Literal, cast

from pydantic import BaseModel

from app.models import AnalysisRun, Meeting, TranscriptSegment

EXPORT_SCHEMA_VERSION = "meetingmind-export-v1"
FindingKind = Literal["summary", "decision", "action_item", "risk", "open_question"]
ReviewStatus = Literal["proposed", "confirmed"]


class ExportEvidence(BaseModel):
    segment_id: str
    sequence: int
    start_ms: int
    end_ms: int
    speaker: str
    text: str


class ExportFinding(BaseModel):
    kind: FindingKind
    title: str | None
    text: str
    assignee: str | None
    due_date: str | None
    review_status: ReviewStatus
    evidence: list[ExportEvidence]


class ExportTranscriptSegment(BaseModel):
    id: str
    sequence: int
    start_ms: int
    end_ms: int
    speaker: str
    text: str
    edited: bool


class ExportAnalysis(BaseModel):
    provider: str
    model: str
    prompt_version: str
    input_revision: str
    created_at: datetime
    confirmed: list[ExportFinding]
    proposed: list[ExportFinding]


class MeetingExport(BaseModel):
    schema_version: Literal["meetingmind-export-v1"] = "meetingmind-export-v1"
    meeting_id: str
    title: str
    description: str | None
    language: str
    duration_ms: int | None
    created_at: datetime
    analysis: ExportAnalysis
    transcript: list[ExportTranscriptSegment]


class ExportUnavailableError(ValueError):
    pass


def latest_exportable_analysis(meeting: Meeting) -> AnalysisRun:
    completed = sorted(
        (run for run in meeting.analysis_runs if run.status == "succeeded"),
        key=lambda run: run.created_at,
        reverse=True,
    )
    if not completed:
        raise ExportUnavailableError("Сначала составьте протокол встречи.")
    analysis = completed[0]
    if analysis.is_stale:
        raise ExportUnavailableError(
            "Протокол устарел после изменения текста или участников. Составьте его заново."
        )
    return analysis


def build_meeting_export(meeting: Meeting) -> MeetingExport:
    analysis = latest_exportable_analysis(meeting)
    speakers: dict[str | None, str] = {
        speaker.id: (speaker.display_name or speaker.label.replace("SPEAKER_", "Участник "))
        for speaker in meeting.speakers
    }
    segments = {segment.id: segment for segment in meeting.transcript_segments}

    def segment_text(segment: TranscriptSegment) -> str:
        return segment.edited_text if segment.edited_text is not None else segment.original_text

    def speaker_name(segment: TranscriptSegment) -> str:
        return speakers.get(segment.speaker_id, "Участник не определён")

    findings: list[ExportFinding] = []
    for finding in analysis.findings:
        if finding.review_status == "rejected":
            continue
        evidence = []
        for reference in finding.evidence:
            segment = segments.get(reference.segment_id)
            if segment is None:
                raise ExportUnavailableError(
                    "Протокол содержит недоступную ссылку на расшифровку. Составьте его заново."
                )
            evidence.append(
                ExportEvidence(
                    segment_id=segment.id,
                    sequence=segment.sequence,
                    start_ms=segment.start_ms,
                    end_ms=segment.end_ms,
                    speaker=speaker_name(segment),
                    text=segment_text(segment),
                )
            )
        if not evidence:
            raise ExportUnavailableError(
                "Протокол содержит вывод без подтверждающей реплики. Составьте его заново."
            )
        findings.append(
            ExportFinding(
                kind=cast(FindingKind, finding.kind),
                title=finding.title,
                text=finding.text,
                assignee=finding.assignee,
                due_date=finding.due_date,
                review_status=cast(ReviewStatus, finding.review_status),
                evidence=evidence,
            )
        )

    transcript = [
        ExportTranscriptSegment(
            id=segment.id,
            sequence=segment.sequence,
            start_ms=segment.start_ms,
            end_ms=segment.end_ms,
            speaker=speaker_name(segment),
            text=segment_text(segment),
            edited=segment.edited_text is not None,
        )
        for segment in meeting.transcript_segments
    ]
    return MeetingExport(
        meeting_id=meeting.id,
        title=meeting.title,
        description=meeting.description,
        language=meeting.language,
        duration_ms=meeting.duration_ms,
        created_at=meeting.created_at,
        analysis=ExportAnalysis(
            provider=analysis.provider,
            model=analysis.model,
            prompt_version=analysis.prompt_version,
            input_revision=analysis.input_revision,
            created_at=analysis.created_at,
            confirmed=[item for item in findings if item.review_status == "confirmed"],
            proposed=[item for item in findings if item.review_status == "proposed"],
        ),
        transcript=transcript,
    )


def render_json(document: MeetingExport) -> bytes:
    return json.dumps(
        document.model_dump(mode="json"), ensure_ascii=False, indent=2
    ).encode("utf-8")


def render_markdown(document: MeetingExport) -> bytes:
    labels = {
        "summary": "Кратко",
        "decision": "Решения",
        "action_item": "Задачи",
        "risk": "Риски",
        "open_question": "Открытые вопросы",
    }
    lines = [
        f"# {document.title}",
        "",
        document.description or "Описание не добавлено.",
        "",
        f"- Дата: {document.created_at.isoformat()}",
        f"- Язык: {document.language}",
        f"- Версия экспорта: `{document.schema_version}`",
        "",
        (
            "> Выводы в разделе «Предложено» не подтверждены пользователем "
            "и не являются установленными фактами."
        ),
    ]
    for heading, findings in (
        ("Подтверждено", document.analysis.confirmed),
        ("Предложено — требует проверки", document.analysis.proposed),
    ):
        lines.extend(["", f"## {heading}"])
        if not findings:
            lines.extend(["", "Нет выводов."])
            continue
        for kind, label in labels.items():
            grouped = [finding for finding in findings if finding.kind == kind]
            if not grouped:
                continue
            lines.extend(["", f"### {label}"])
            for finding in grouped:
                title = f"**{finding.title}.** " if finding.title else ""
                details = " · ".join(
                    value for value in (finding.assignee, finding.due_date) if value
                )
                lines.extend(["", f"- {title}{finding.text}"])
                if details:
                    lines.append(f"  - Ответственный / срок: {details}")
                evidence = ", ".join(
                    f"[{format_timestamp(item.start_ms)}](#segment-{item.sequence + 1})"
                    for item in finding.evidence
                )
                lines.append(f"  - Основание: {evidence}")

    lines.extend(["", "## Расшифровка"])
    for segment in document.transcript:
        lines.extend(
            [
                "",
                f'<a id="segment-{segment.sequence + 1}"></a>',
                f"**{format_timestamp(segment.start_ms)} · {segment.speaker}**",
                "",
                segment.text,
            ]
        )
    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def export_filename(title: str, extension: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", title.strip()).strip("-_")
    return f"{stem[:80] or 'meeting'}.{extension}"


def format_timestamp(milliseconds: int) -> str:
    seconds = max(0, milliseconds // 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"
