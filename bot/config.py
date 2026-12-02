"""Environment configuration and strict allowlist parsing."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Config:
    bot_token: str
    allowed_user_ids: frozenset[int]
    user_labels: dict[int, str]
    notify_mode: str
    db_path: Path
    webapp_url: str = ""
    webapp_port: int = 8080
    cloudflared_metrics_url: str = "http://cloudflared:20241/quicktunnel"
    sheets_webhook_url: str = ""
    sheets_webhook_secret: str = ""


def parse_allowed_user_ids(raw: str) -> frozenset[int]:
    """Parse comma-separated Telegram user IDs into a non-empty frozenset."""
    ids: set[int] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            uid = int(cleaned)
        except ValueError as exc:
            raise ValueError(f"Invalid Telegram user ID in ALLOWED_USER_IDS: {cleaned!r}") from exc
        if uid <= 0:
            raise ValueError(f"Telegram user ID must be positive: {uid}")
        ids.add(uid)
    if not ids:
        raise ValueError("ALLOWED_USER_IDS must contain at least one Telegram user ID")
    return frozenset(ids)


def parse_user_labels(raw: str) -> dict[int, str]:
    """Parse optional 'id:name,id:name' mapping."""
    labels: dict[int, str] = {}
    for entry in raw.split(","):
        cleaned = entry.strip()
        if not cleaned or ":" not in cleaned:
            continue
        uid_str, name = cleaned.split(":", 1)
        uid_str = uid_str.strip()
        name = name.strip()
        if not uid_str or not name:
            continue
        try:
            labels[int(uid_str)] = name[:32]
        except ValueError:
            continue
    return labels


def _default_db_path() -> Path:
    env_path = os.getenv("DB_PATH", "").strip()
    if env_path:
        return Path(env_path)
    app_data = Path("/app/data")
    if app_data.exists():
        return app_data / "filmbot.db"
    return Path("data") / "filmbot.db"


def load_config() -> Config:
    """Load and validate configuration from environment variables."""
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token:
        raise ValueError("BOT_TOKEN environment variable is required")

    allowed_user_ids = parse_allowed_user_ids(os.getenv("ALLOWED_USER_IDS", ""))
    user_labels = parse_user_labels(os.getenv("USER_LABELS", ""))
    notify_raw = os.getenv("NOTIFY_MODE", "none").strip().lower()
    notify_mode = "add" if notify_raw == "add" else "none"

    webapp_url = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
    port_raw = os.getenv("WEBAPP_PORT", "8080").strip()
    try:
        webapp_port = int(port_raw) if port_raw else 8080
    except ValueError:
        webapp_port = 8080
    metrics_url = os.getenv("CLOUDFLARED_METRICS_URL", "http://cloudflared:20241/quicktunnel").strip()
    sheets_webhook_url = os.getenv("SHEETS_WEBHOOK_URL", "").strip()
    sheets_webhook_secret = os.getenv("SHEETS_WEBHOOK_SECRET", "").strip()

    return Config(
        bot_token=bot_token,
        allowed_user_ids=allowed_user_ids,
        user_labels=user_labels,
        notify_mode=notify_mode,
        db_path=_default_db_path(),
        webapp_url=webapp_url,
        webapp_port=webapp_port,
        cloudflared_metrics_url=metrics_url,
        sheets_webhook_url=sheets_webhook_url,
        sheets_webhook_secret=sheets_webhook_secret,
    )
