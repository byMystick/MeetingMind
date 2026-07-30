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
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
