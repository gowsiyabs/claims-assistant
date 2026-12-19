"""Settings loaded from the environment (.env in development)."""

from __future__ import annotations

import os
from dataclasses import dataclass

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


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        glm_api_key=_require("GLM_API_KEY"),
        glm_base_url=_require("GLM_BASE_URL"),
        glm_model=_require("GLM_MODEL"),
        approval_threshold_usd=get_approval_threshold(),
    )
