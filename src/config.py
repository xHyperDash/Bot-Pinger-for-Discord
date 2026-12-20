"""Application configuration loaded from environment variables."""

from __future__ import annotations

from dataclasses import dataclass
import os
from dotenv import load_dotenv


def _parse_bool(raw_value: str | None, default: bool) -> bool:
    if raw_value is None or not raw_value.strip():
        return default
    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "si", "sí", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Valor booleano inválido: {raw_value!r}")


def _parse_int_set(raw_value: str | None) -> frozenset[int]:
    if raw_value is None or not raw_value.strip():
        return frozenset()
    result: set[int] = set()
    for part in raw_value.split(","):
        cleaned = part.strip()
        if cleaned:
            result.add(int(cleaned))
    return frozenset(result)


def _parse_positive_int(raw_value: str | None, default: int, name: str) -> int:
    if raw_value is None or not raw_value.strip():
        return default
    value = int(raw_value.strip())
    if value <= 0:
        raise ValueError(f"{name} debe ser un entero positivo, recibido: {value}")
    return value


def _parse_optional_int(raw_value: str | None) -> int | None:
    if raw_value is None or not raw_value.strip():
        return None
    return int(raw_value.strip())


def _parse_non_negative_int(raw_value: str | None, default: int, name: str) -> int:
    if raw_value is None or not raw_value.strip():
        return default
    value = int(raw_value.strip())
    if value < 0:
        raise ValueError(f"{name} debe ser mayor o igual a 0, recibido: {value}")
    return value


def _parse_target_words(raw_value: str | None) -> tuple[str, ...]:
    if raw_value is None or not raw_value.strip():
        raise ValueError("Falta la variable de entorno obligatoria TARGET_WORD.")
    words: list[str] = []
    for part in raw_value.split(","):
        cleaned = part.strip()
        if cleaned:
            words.append(cleaned)
    if not words:
        raise ValueError("TARGET_WORD debe contener al menos una palabra válida.")
    return tuple(words)


@dataclass(frozen=True)
class BotConfig:
    """Immutable configuration for the word counter Discord bot."""

    discord_token: str
    target_words: tuple[str, ...]
    command_prefix: str = "!"
    db_path: str = "data/word_counts.db"
    ignore_accents: bool = True
    top_limit: int = 10
    announce_every: int = 100
    allowed_channel_ids: frozenset[int] = frozenset()
    owner_ids: frozenset[int] = frozenset()
    ping_allowed_ids: frozenset[int] = frozenset()
    fireboard_channel_id: int | None = None
    fireboard_threshold: int = 4
    fireboard_emoji: str = "🔥"
    fireboard_max_video_mb: int = 10


def load_config() -> BotConfig:
    """Load and validate configuration from `.env` and environment variables."""
    load_dotenv()

    discord_token = (os.getenv("DISCORD_TOKEN") or "").strip()
    if not discord_token:
        raise ValueError("Falta la variable de entorno obligatoria DISCORD_TOKEN.")

    target_words = _parse_target_words(os.getenv("TARGET_WORD"))

    command_prefix = (os.getenv("COMMAND_PREFIX") or "!").strip()
    if not command_prefix:
        command_prefix = "!"

    db_path = (os.getenv("DB_PATH") or "data/word_counts.db").strip()
    ignore_accents = _parse_bool(os.getenv("IGNORE_ACCENTS"), default=True)
    top_limit = _parse_positive_int(os.getenv("TOP_LIMIT"), default=10, name="TOP_LIMIT")
    announce_every = _parse_non_negative_int(
        os.getenv("ANNOUNCE_EVERY"),
        default=100,
        name="ANNOUNCE_EVERY",
    )
    allowed_channel_ids = _parse_int_set(os.getenv("ALLOWED_CHANNEL_IDS"))
    owner_ids = _parse_int_set(os.getenv("OWNER_IDS"))
    ping_allowed_ids = _parse_int_set(os.getenv("PING_ALLOWED"))
    fireboard_channel_id = _parse_optional_int(os.getenv("FIREBOARD_CHANNEL_ID"))
    fireboard_threshold = _parse_positive_int(
        os.getenv("FIREBOARD_THRESHOLD"),
        default=4,
        name="FIREBOARD_THRESHOLD",
    )
    fireboard_emoji = (os.getenv("FIREBOARD_EMOJI") or "🔥").strip() or "🔥"
    fireboard_max_video_mb = _parse_non_negative_int(
        os.getenv("FIREBOARD_MAX_VIDEO_MB"),
        default=10,
        name="FIREBOARD_MAX_VIDEO_MB",
    )

    return BotConfig(
        discord_token=discord_token,
        target_words=target_words,
        command_prefix=command_prefix,
        db_path=db_path,
        ignore_accents=ignore_accents,
        top_limit=top_limit,
        announce_every=announce_every,
        allowed_channel_ids=allowed_channel_ids,
        owner_ids=owner_ids,
        ping_allowed_ids=ping_allowed_ids,
        fireboard_channel_id=fireboard_channel_id,
        fireboard_threshold=fireboard_threshold,
        fireboard_emoji=fireboard_emoji,
        fireboard_max_video_mb=fireboard_max_video_mb,
    )
