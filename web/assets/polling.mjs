const PROCESSING_STATUSES = new Set(["queued", "preparing"]);

export function shouldRefreshSelected(previousStatus, currentStatus) {
  return (
    PROCESSING_STATUSES.has(previousStatus) ||
    PROCESSING_STATUSES.has(currentStatus)
  );
}
