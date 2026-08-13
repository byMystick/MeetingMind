from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO


class InvalidMediaError(ValueError):
    pass


class UploadTooLargeError(ValueError):
    pass


@dataclass(frozen=True)
class DetectedMedia:
    mime_type: str
    suffix: str


@dataclass(frozen=True)
class StoredUpload:
    storage_key: str
    mime_type: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class QuarantinedMeeting:
    original_path: Path
    quarantine_path: Path


def detect_media(header: bytes) -> DetectedMedia:
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return DetectedMedia("audio/wav", ".wav")
    if header.startswith(b"\x1aE\xdf\xa3"):
        return DetectedMedia("video/webm", ".webm")
    if header.startswith(b"OggS"):
        return DetectedMedia("audio/ogg", ".ogg")
    if header.startswith(b"ID3") or (
        len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0
    ):
        return DetectedMedia("audio/mpeg", ".mp3")
    if len(header) >= 12 and header[4:8] == b"ftyp":
        brand = header[8:12]
        if brand in {b"M4A ", b"M4B "}:
            return DetectedMedia("audio/mp4", ".m4a")
        return DetectedMedia("video/mp4", ".mp4")
    raise InvalidMediaError(
        "Формат файла не распознан. Поддерживаются MP3, WAV, M4A, OGG, MP4 и WebM."
    )


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, storage_key: str) -> Path:
        candidate = (self.root / storage_key).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("Storage key escapes configured root")
        return candidate

    def save_upload(
        self,
        stream: BinaryIO,
        *,
        meeting_id: str,
        max_bytes: int,
        chunk_size: int = 1024 * 1024,
    ) -> StoredUpload:
        staging_key = f"meetings/{meeting_id}/original.part"
        staging_path = self.path_for(staging_key)
        staging_path.parent.mkdir(parents=True, exist_ok=True)

        digest = hashlib.sha256()
        size = 0
        header = bytearray()

        try:
            with staging_path.open("wb") as destination:
                while chunk := stream.read(chunk_size):
                    size += len(chunk)
                    if size > max_bytes:
                        raise UploadTooLargeError(
                            f"Файл превышает лимит {max_bytes // (1024 * 1024)} МБ."
                        )
                    if len(header) < 64:
                        header.extend(chunk[: 64 - len(header)])
                    digest.update(chunk)
                    destination.write(chunk)

            detected = detect_media(bytes(header))
            storage_key = f"meetings/{meeting_id}/original{detected.suffix}"
            final_path = self.path_for(storage_key)
            os.replace(staging_path, final_path)
            return StoredUpload(
                storage_key=storage_key,
                mime_type=detected.mime_type,
                size_bytes=size,
                sha256=digest.hexdigest(),
            )
        except Exception:
            staging_path.unlink(missing_ok=True)
            raise

    def delete(self, storage_key: str) -> None:
        self.path_for(storage_key).unlink(missing_ok=True)

    def quarantine_meeting(self, meeting_id: str) -> QuarantinedMeeting | None:
        original = self.path_for(f"meetings/{meeting_id}")
        if not original.exists():
            return None
        quarantine = self.path_for(f".trash/{meeting_id}-{uuid.uuid4()}")
        quarantine.parent.mkdir(parents=True, exist_ok=True)
        os.replace(original, quarantine)
        return QuarantinedMeeting(original_path=original, quarantine_path=quarantine)

    def restore_meeting(self, quarantined: QuarantinedMeeting) -> None:
        quarantined.original_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(quarantined.quarantine_path, quarantined.original_path)

    def purge_meeting(self, quarantined: QuarantinedMeeting) -> None:
        shutil.rmtree(quarantined.quarantine_path)


def get_storage() -> LocalStorage:
    from app.config import get_settings

    return LocalStorage(get_settings().storage_root)
