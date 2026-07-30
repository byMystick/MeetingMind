import dramatiq
from dramatiq.brokers.redis import RedisBroker

from app.config import get_settings
from app.processing import run_preparation

broker = RedisBroker(url=get_settings().redis_url)  # type: ignore[no-untyped-call]
dramatiq.set_broker(broker)


@dramatiq.actor(max_retries=2, min_backoff=10_000, max_backoff=60_000)
def prepare_meeting(meeting_id: str, job_id: str) -> None:
    run_preparation(meeting_id, job_id)


def enqueue_preparation(meeting_id: str, job_id: str) -> None:
    prepare_meeting.send(meeting_id, job_id)
