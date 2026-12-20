"""Central configuration for standalone VERITAS Skydive."""

from pathlib import Path
import sys
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
    BACKEND_DIR = PROJECT_ROOT
else:
    BACKEND_DIR = Path(__file__).resolve().parent.parent
    PROJECT_ROOT = BACKEND_DIR.parent
ENV_FILE = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE) if ENV_FILE.exists() else None,
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # Core Vision & Live Voice Credentials (all optional if using local Ollama!)
    gemini_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = ""
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = ""
    ai_provider: str = "auto"
    overlay_hotkey: str = Field(
        default="alt+space",
        validation_alias=AliasChoices("SKYDIVE_OVERLAY_HOTKEY", "OVERLAY_HOTKEY"),
    )

    # Storage & Server
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'data' / 'skydive.db').as_posix()}"
    backend_host: str = "127.0.0.1"
    backend_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url.startswith("sqlite:///./"):
            rel = self.database_url.removeprefix("sqlite:///./")
            return f"sqlite:///{(BACKEND_DIR / rel).as_posix()}"
        return self.database_url

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
