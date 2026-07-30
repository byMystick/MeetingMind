from collections.abc import Generator
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.api import get_enqueue
from app.config import Settings, get_settings
from app.db import get_db
from app.main import app
from app.media import LocalStorage, get_storage
from app.models import Base, Meeting


def test_upload_creates_meeting_and_enqueues_job(tmp_path: Path) -> None:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'api.db'}", connect_args={"check_same_thread": False}
    )
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    storage = LocalStorage(tmp_path / "storage")
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        storage_root=storage.root,
        max_upload_bytes=1024 * 1024,
    )
    queued: list[tuple[str, str]] = []

    def override_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_enqueue] = lambda: lambda meeting_id, job_id: queued.append(
        (meeting_id, job_id)
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/meetings",
            data={"title": "Демо-встреча", "language": "ru"},
            files={
                "media": (
                    "meeting.wav",
                    b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 64,
                    "audio/wav",
                )
            },
        )

        assert response.status_code == 201
        body = response.json()
        assert body["title"] == "Демо-встреча"
        assert body["status"] == "queued"
        assert body["media_assets"][0]["kind"] == "original"
        assert len(queued) == 1

        index = client.get("/api/meetings")
        assert index.status_code == 200
        assert [meeting["id"] for meeting in index.json()] == [body["id"]]

        with session_factory() as db:
            meeting = db.get(Meeting, body["id"])
            assert meeting is not None
            meeting.status = "failed"
            meeting.error_code = "test_failure"
            meeting.safe_error_message = "Проверочная ошибка."
            db.commit()

        retry = client.post(f"/api/meetings/{body['id']}/retry")
        assert retry.status_code == 200
        retry_body = retry.json()
        assert retry_body["status"] == "queued"
        assert max(job["attempt"] for job in retry_body["jobs"]) == 2
        assert len(queued) == 2
    finally:
        app.dependency_overrides.clear()
