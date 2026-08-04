from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MM_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./meetingmind.db"
    redis_url: str = "redis://localhost:6379/0"
    storage_root: Path = Path("./data")
    max_upload_bytes: int = Field(default=2 * 1024 * 1024 * 1024, gt=0)
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    whisper_bin: str = "whisper-cli"
    whisper_model_path: Path = Path("/models/ggml-small.bin")
    whisper_threads: int = Field(default=4, gt=0)
    transcription_timeout_seconds: int = Field(default=4 * 60 * 60, gt=0)
    diarization_segmentation_model_path: Path = Path("/diarization-models/segmentation/model.onnx")
    diarization_embedding_model_path: Path = Path("/diarization-models/embedding/model.onnx")
    diarization_threads: int = Field(default=4, gt=0)
    diarization_num_speakers: int = Field(default=-1, ge=-1)
    diarization_cluster_threshold: float = Field(default=0.9, gt=0, le=1)
    diarization_timeout_seconds: int = Field(default=2 * 60 * 60, gt=0)
    analysis_base_url: str = "http://host.docker.internal:11434"
    analysis_model: str = "qwen2.5-coder:7b"
    analysis_context_tokens: int = Field(default=32_768, ge=4_096)
    analysis_timeout_seconds: int = Field(default=30 * 60, gt=0)
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
