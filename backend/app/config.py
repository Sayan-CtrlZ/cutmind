"""Application configuration for the CutMind backend."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-backed runtime settings for CutMind."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    google_api_key: str = Field(default="", alias="GOOGLE_API_KEY")

    gemini_indexer_model: str = Field(
        default="gemini-3.8-flash",
        alias="GEMINI_INDEXER_MODEL",
    )
    gemini_director_model: str = Field(
        default="gemini-3.8-flash",
        alias="GEMINI_DIRECTOR_MODEL",
    )
    gemini_critic_model: str = Field(
        default="gemini-3.8-flash",
        alias="GEMINI_CRITIC_MODEL",
    )
    gemini_embedding_model: str = Field(
        default="gemini-embedding-2",
        alias="GEMINI_EMBEDDING_MODEL",
    )

    data_dir: Path = Field(
        default=Path(__file__).resolve().parent.parent / "data",
        alias="CUTMIND_DATA_DIR",
    )
    cors_origins_raw: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        alias="CUTMIND_CORS_ORIGINS",
    )
    max_agent_steps: int = Field(default=14, alias="CUTMIND_MAX_AGENT_STEPS")
    auto_simulate_if_no_key: bool = Field(
        default=True,
        alias="CUTMIND_AUTO_SIMULATE_IF_NO_KEY",
    )

    @property
    def effective_gemini_key(self) -> str:
        """Return whichever Gemini/Google API key is configured."""
        return (self.gemini_api_key or self.google_api_key or "").strip()

    @property
    def cors_origins(self) -> List[str]:
        """Parse comma-separated CORS origins cleanly."""
        return [o.strip() for o in self.cors_origins_raw.split(",") if o.strip()]

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def renders_dir(self) -> Path:
        return self.data_dir / "renders"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def samples_dir(self) -> Path:
        return self.data_dir / "samples"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "cutmind.db"

    def ensure_dirs(self) -> None:
        """Create required runtime directories idempotently."""
        for path in (
            self.data_dir,
            self.uploads_dir,
            self.renders_dir,
            self.cache_dir,
            self.samples_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton and ensure directories exist."""
    settings = Settings()
    settings.ensure_dirs()
    return settings
