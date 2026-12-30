from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

FORBIDDEN_PREFIXES = frozenset({"botrem"})


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: tuple[int, ...]
    redis_url: str | None
    redis_key_prefix: str
    archive_chat_id: int | None
    timezone_name: str
    timezone: ZoneInfo
    access_password: str | None
    port: int = 10000
    local_storage_path: Path = Path("data/local_storage.json")
    reminder_hour: int = 11

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admin_ids


def validate_redis_prefix(raw_prefix: str | None) -> str:
    """Validate REDIS_KEY_PREFIX so we never collide with sibling bots (e.g. botrem)."""
    if raw_prefix is None:
        return "boardgames"

    prefix = raw_prefix.strip()
    if not prefix:
        raise ValueError(
            "REDIS_KEY_PREFIX не может быть пустым или состоять из пробелов. "
            "Задайте уникальный префикс, например REDIS_KEY_PREFIX=boardgames."
        )

    if any(ch.isspace() for ch in prefix) or ":" in prefix:
        raise ValueError(
            f"REDIS_KEY_PREFIX={prefix!r} не должен содержать пробелы или двоеточия."
        )

    if prefix.lower() in FORBIDDEN_PREFIXES:
        raise ValueError(
            f"REDIS_KEY_PREFIX={prefix!r} запрещён, так как используется другим ботом "
            f"в общем Redis. Задайте отдельный префикс (например, boardgames)."
        )

    return prefix


def _build_redis_url() -> str | None:
    redis_url = os.getenv("REDIS_URL", "").strip()
    if redis_url:
        return redis_url

    host = os.getenv("REDIS_HOST", "").strip()
    if not host:
        return None

    port = os.getenv("REDIS_PORT", "6379").strip() or "6379"
    password = os.getenv("REDIS_PASSWORD", "").strip()
    if password:
        encoded_pw = quote(password, safe="")
        return f"redis://default:{encoded_pw}@{host}:{port}"
    return f"redis://{host}:{port}"


def _parse_admin_ids(raw: str) -> tuple[int, ...]:
    ids: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError as exc:
            raise ValueError(f"Invalid ADMIN_IDS entry: {part!r}") from exc
    return tuple(dict.fromkeys(ids))


def load_config(env_path: str | Path | None = None) -> Config:
    """Load and validate bot configuration from environment variables."""
    if env_path is not None:
        load_dotenv(dotenv_path=env_path)
    else:
        load_dotenv()

    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token:
        raise ValueError("BOT_TOKEN is required in environment or .env")

    admin_ids = _parse_admin_ids(os.getenv("ADMIN_IDS", ""))
    if not admin_ids:
        raise ValueError("ADMIN_IDS must contain at least one Telegram user ID")

    # Enforce strict prefix validation before any Redis connection attempt
    raw_prefix = os.environ.get("REDIS_KEY_PREFIX")
    redis_key_prefix = validate_redis_prefix(raw_prefix)

    redis_url = _build_redis_url()

    raw_archive = os.getenv("ARCHIVE_CHAT_ID", "").strip()
    archive_chat_id: int | None = None
    if raw_archive:
        try:
            archive_chat_id = int(raw_archive)
        except ValueError as exc:
            raise ValueError(f"Invalid ARCHIVE_CHAT_ID: {raw_archive!r}") from exc

    tz_name = (
        os.getenv("DEFAULT_TIMEZONE", "").strip()
        or os.getenv("TIMEZONE", "").strip()
        or "Asia/Yekaterinburg"
    )
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown DEFAULT_TIMEZONE: {tz_name!r}") from exc

    raw_password = os.getenv("ACCESS_PASSWORD", "").strip()
    access_password = raw_password if raw_password else None

    raw_port = os.getenv("PORT", "10000").strip() or "10000"
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ValueError(f"Invalid PORT: {raw_port!r}") from exc

    local_path = Path(
        os.getenv("LOCAL_STORAGE_PATH", "data/local_storage.json").strip()
        or "data/local_storage.json"
    )

    return Config(
        bot_token=bot_token,
        admin_ids=admin_ids,
        redis_url=redis_url,
        redis_key_prefix=redis_key_prefix,
        archive_chat_id=archive_chat_id,
        timezone_name=tz_name,
        timezone=tz,
        access_password=access_password,
        port=port,
        local_storage_path=local_path,
    )
