"""Externalized configuration loader combining `.env` settings and YAML policy files."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = Field(default="Enterprise Ops Agent")
    app_env: str = Field(default="production")
    agent_runtime_mode: str = Field(default="live", description="live | demo")
    app_host: str = Field(default="0.0.0.0")
    app_port: int = Field(default=8000)
    uvicorn_workers: int = Field(default=1)
    log_level: str = Field(default="INFO")
    nginx_port: int = Field(default=8080)

    # LLM settings (OpenAI-compatible)
    llm_api_key: str = Field(default="")
    llm_base_url: str = Field(default="https://api.deepseek.com/v1")
    llm_model: str = Field(default="deepseek-chat")
    llm_temperature: float = Field(default=0.1)
    llm_timeout_seconds: int = Field(default=120)

    # Embedding settings
    embedding_provider: str = Field(default="openai_compatible")
    embedding_api_key: str = Field(default="")
    embedding_base_url: str = Field(default="https://dashscope.aliyuncs.com/compatible-mode/v1")
    embedding_model: str = Field(default="text-embedding-v3")

    # Storage & vector store
    chroma_persist_dir: str = Field(default="./data/chroma")
    chroma_collection_name: str = Field(default="enterprise_knowledge")
    chroma_host: str = Field(default="")
    chroma_port: int = Field(default=8000)

    database_url: str = Field(default="sqlite:///./data/db/enterprise_mock.db")
    config_dir: str = Field(default="./configs")

    # Security & CORS
    api_access_token: str = Field(default="")
    cors_origins: str = Field(
        default="http://localhost:8080,http://127.0.0.1:8080,http://localhost:8000"
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def has_real_llm_key(self) -> bool:
        key = (self.llm_api_key or "").strip()
        placeholders = {"", "your_llm_api_key_here", "changeme", "replace_with_your_api_key"}
        return key not in placeholders and not key.startswith("your_")

    @property
    def effective_embedding_key(self) -> str:
        return (self.embedding_api_key or self.llm_api_key or "").strip()

    @property
    def config_path(self) -> Path:
        return Path(self.config_dir)

    def load_prompts(self) -> dict[str, Any]:
        return _read_yaml(self.config_path / "prompts.yaml")

    def load_policy(self) -> dict[str, Any]:
        return _read_yaml(self.config_path / "agent_policy.yaml")

    def masked_summary(self) -> dict[str, Any]:
        """Return non-sensitive runtime config snapshot for health/status endpoints."""
        policy = self.load_policy()
        return {
            "app_name": self.app_name,
            "app_env": self.app_env,
            "agent_runtime_mode": self.agent_runtime_mode,
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            "llm_key_configured": self.has_real_llm_key,
            "embedding_provider": self.embedding_provider,
            "embedding_model": self.embedding_model,
            "chroma_mode": "http" if self.chroma_host else "persistent",
            "chroma_collection": self.chroma_collection_name,
            "auth_enabled": bool(self.api_access_token.strip()),
            "rbac_roles": {
                role: meta.get("display_name", role)
                for role, meta in policy.get("rbac", {}).get("roles", {}).items()
            },
        }


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
