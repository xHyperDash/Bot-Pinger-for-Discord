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


@dataclass(frozen=True)
class BotConfig:
    """Immutable configuration for the word counter Discord bot."""

    discord_token: str
    target_word: str
    command_prefix: str = "!"
    db_path: str = "data/word_counts.db"
    ignore_accents: bool = True
    top_limit: int = 10
    allowed_channel_ids: frozenset[int] = frozenset()
    owner_ids: frozenset[int] = frozenset()


def load_config() -> BotConfig:
    """Load and validate configuration from `.env` and environment variables."""
    load_dotenv()

    discord_token = (os.getenv("DISCORD_TOKEN") or "").strip()
    if not discord_token:
        raise ValueError("Falta la variable de entorno obligatoria DISCORD_TOKEN.")

    target_word = (os.getenv("TARGET_WORD") or "").strip()
    if not target_word:
        raise ValueError("Falta la variable de entorno obligatoria TARGET_WORD.")

    command_prefix = (os.getenv("COMMAND_PREFIX") or "!").strip()
    if not command_prefix:
        command_prefix = "!"

    db_path = (os.getenv("DB_PATH") or "data/word_counts.db").strip()
    ignore_accents = _parse_bool(os.getenv("IGNORE_ACCENTS"), default=True)
    top_limit = _parse_positive_int(os.getenv("TOP_LIMIT"), default=10, name="TOP_LIMIT")
    allowed_channel_ids = _parse_int_set(os.getenv("ALLOWED_CHANNEL_IDS"))
    owner_ids = _parse_int_set(os.getenv("OWNER_IDS"))

    return BotConfig(
        discord_token=discord_token,
        target_word=target_word,
        command_prefix=command_prefix,
        db_path=db_path,
        ignore_accents=ignore_accents,
        top_limit=top_limit,
        allowed_channel_ids=allowed_channel_ids,
        owner_ids=owner_ids,
    )
