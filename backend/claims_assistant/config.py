"""Settings loaded from the environment (.env in development)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    """Raised when a required setting is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    glm_api_key: str
    glm_base_url: str
    glm_model: str
    approval_threshold_usd: float


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


def get_approval_threshold() -> float:
    """Loss amount above which a person must approve (decisions.md, decision 4)."""
    load_dotenv()
    raw = os.getenv("APPROVAL_THRESHOLD_USD", "5000").strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"APPROVAL_THRESHOLD_USD must be a number, got {raw!r}") from exc
    if value <= 0:
        raise ConfigError("APPROVAL_THRESHOLD_USD must be positive")
    return value


def get_database_url() -> str | None:
    """Neon Postgres connection string. Unset or empty means use in-memory data
    (tests and offline demos)."""
    load_dotenv()
    return os.getenv("DATABASE_URL", "").strip() or None


# Next.js dev server (npm run dev) on both spellings of localhost.
DEFAULT_FRONTEND_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"


def get_frontend_origins() -> list[str]:
    """Browser origins allowed to call the API (CORS). Comma-separated."""
    load_dotenv()
    raw = os.getenv("FRONTEND_ORIGINS", "").strip() or DEFAULT_FRONTEND_ORIGINS
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def get_jwt_secret() -> str:
    """Key that signs login tokens. Anyone who has it can sign in as anyone,
    so it lives only in .env / the Render dashboard."""
    load_dotenv()
    secret = os.getenv("JWT_SECRET", "").strip()
    if len(secret) < 32:
        raise ConfigError(
            "JWT_SECRET is not set or shorter than 32 characters. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    return secret


def get_token_minutes() -> int:
    """How long a login lasts before the user must sign in again."""
    load_dotenv()
    raw = os.getenv("JWT_EXPIRE_MINUTES", "480").strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"JWT_EXPIRE_MINUTES must be a whole number, got {raw!r}") from exc
    if value <= 0:
        raise ConfigError("JWT_EXPIRE_MINUTES must be positive")
    return value


def get_policy_docs_dir() -> Path:
    """Folder with the policy documents and seed_forms_endorsements.json.

    POLICY_DOCS_DIR wins. Otherwise the repo's policy_docs/ folder: found from
    this file when running from source, or from the working directory
    (backend/) after `pip install .`, as on Render.
    """
    load_dotenv()
    raw = os.getenv("POLICY_DOCS_DIR", "").strip()
    if raw:
        return Path(raw)
    candidates = [
        Path(__file__).resolve().parents[2] / "policy_docs",
        Path.cwd().parent / "policy_docs",
        Path.cwd() / "policy_docs",
    ]
    for path in candidates:
        if path.is_dir():
            return path
    raise ConfigError("policy_docs/ folder not found. Set POLICY_DOCS_DIR to its path.")


def get_embedding_cache_dir() -> Path:
    """Where fastembed keeps the downloaded model (about 70 MB). The default
    temp folder is cleared now and then, which forces a new download."""
    load_dotenv()
    raw = os.getenv("EMBEDDING_CACHE_DIR", "").strip()
    return Path(raw) if raw else Path.home() / ".cache" / "fastembed"


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        glm_api_key=_require("GLM_API_KEY"),
        glm_base_url=_require("GLM_BASE_URL"),
        glm_model=_require("GLM_MODEL"),
        approval_threshold_usd=get_approval_threshold(),
    )
