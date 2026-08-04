const PROCESSING_STATUSES = new Set([
  "queued",
  "preparing",
  "transcription_queued",
  "transcribing",
  "diarization_queued",
  "diarizing",
  "analysis_queued",
  "analyzing",
]);

export function shouldRefreshSelected(previousStatus, currentStatus) {
  return (
    previousStatus !== currentStatus &&
    (PROCESSING_STATUSES.has(previousStatus) ||
      PROCESSING_STATUSES.has(currentStatus))
  );
}
