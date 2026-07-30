from io import BytesIO
from pathlib import Path

import pytest

from app.media import (
    InvalidMediaError,
    LocalStorage,
    UploadTooLargeError,
    detect_media,
)


def test_detects_supported_container_signatures() -> None:
    assert detect_media(b"RIFF\x00\x00\x00\x00WAVE").mime_type == "audio/wav"
    assert detect_media(b"\x1aE\xdf\xa3" + b"\x00" * 20).mime_type == "video/webm"
    assert detect_media(b"ID3" + b"\x00" * 20).mime_type == "audio/mpeg"
    assert detect_media(b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 12).mime_type == "audio/mp4"


def test_rejects_unknown_file() -> None:
    with pytest.raises(InvalidMediaError):
        detect_media(b"definitely not media")


def test_storage_streams_upload_and_uses_generated_key(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    content = b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 80

    result = storage.save_upload(BytesIO(content), meeting_id="meeting-1", max_bytes=1024)

    assert result.mime_type == "audio/wav"
    assert result.storage_key == "meetings/meeting-1/original.wav"
    assert storage.path_for(result.storage_key).read_bytes() == content
    assert len(result.sha256) == 64


def test_storage_removes_partial_file_when_limit_is_exceeded(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)

    with pytest.raises(UploadTooLargeError):
        storage.save_upload(
            BytesIO(b"RIFF\x00\x00\x00\x00WAVE" + b"x" * 100),
            meeting_id="meeting-2",
            max_bytes=20,
            chunk_size=8,
        )

    assert not storage.path_for("meetings/meeting-2/original.part").exists()


def test_storage_key_cannot_escape_root(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)

    with pytest.raises(ValueError, match="escapes"):
        storage.path_for("../outside")
