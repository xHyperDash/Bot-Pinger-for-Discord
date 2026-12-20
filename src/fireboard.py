"""Helpers for the fireboard: messages highlighted with fire reactions."""

from __future__ import annotations

from collections.abc import Sequence
import re

import discord

DEFAULT_FIRE_EMOJI = "🔥"
_MAX_DESCRIPTION = 2000
_MAX_ATTACHMENT_LINKS = 5
_MAX_PREVIEW_URLS = 3
_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

_URL_RE = re.compile(r"https?://[^\s<>\"']+")
_SUPPRESSED_URL_RE = re.compile(r"<https?://[^>]+>")
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_URL_TRAILING_CHARS = ").,;:!?*_~]}\"'"
_NO_TEXT_PLACEHOLDER = "*(mensaje sin texto)*"

_PLAYABLE_VIDEO_TYPES = ("video/mp4", "video/webm", "video/quicktime")
_PLAYABLE_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".m4v")


def _normalize_configured_emoji(value: str) -> str:
    """Normalize ``<:name:id>`` / ``<a:name:id>`` into ``name:id``."""
    value = (value or "").strip()
    if value.startswith("<") and value.endswith(">"):
        parts = value[1:-1].split(":")
        if len(parts) == 3:
            _, name, emoji_id = parts
            return f"{name}:{emoji_id}"
    return value


def _display_emoji(configured: str) -> str:
    normalized = _normalize_configured_emoji(configured)
    if ":" in normalized:
        name, emoji_id = normalized.rsplit(":", 1)
        return f"<:{name}:{emoji_id}>"
    return normalized or DEFAULT_FIRE_EMOJI


def is_fire_emoji(
    emoji: str | discord.PartialEmoji | discord.Emoji,
    configured: str = DEFAULT_FIRE_EMOJI,
) -> bool:
    """Return True when a reaction emoji matches the configured fire emoji."""
    configured = _normalize_configured_emoji(configured)
    if not configured:
        return False

    if isinstance(emoji, str):
        return emoji == configured

    name = getattr(emoji, "name", None)
    if name is None:
        return False
    emoji_id = getattr(emoji, "id", None)
    if emoji_id is not None:
        return configured == f"{name}:{emoji_id}"
    return name == configured


def count_fire_reactions(
    message: discord.Message,
    configured: str = DEFAULT_FIRE_EMOJI,
) -> int:
    """Return the total fire reactions currently on a message."""
    return sum(
        reaction.count
        for reaction in message.reactions
        if is_fire_emoji(reaction.emoji, configured)
    )


def truncate(text: str, limit: int) -> str:
    """Trim text to ``limit`` characters, appending an ellipsis when cut."""
    text = (text or "").strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _clean_url(url: str) -> str:
    """Drop trailing punctuation that usually belongs to the sentence."""
    cleaned = url.strip()
    while cleaned and cleaned[-1] in _URL_TRAILING_CHARS:
        cleaned = cleaned[:-1]
    return cleaned


def _strip_no_preview_regions(text: str) -> str:
    """Remove code blocks and angle-bracket links, which Discord ignores."""
    text = _SUPPRESSED_URL_RE.sub(" ", text)
    text = _FENCED_CODE_RE.sub(" ", text)
    return _INLINE_CODE_RE.sub(" ", text)


def extract_preview_urls(
    message: discord.Message, limit: int = _MAX_PREVIEW_URLS
) -> list[str]:
    """Return the links of a message that Discord should unfurl.

    Links wrapped in ``<...>`` or inside code blocks are skipped because
    Discord does not generate previews for them. Embed URLs are included so
    links that were auto-embedded but are not in the text still count.
    """
    if limit <= 0:
        return []

    jump_url = getattr(message, "jump_url", None)
    candidates: list[str] = []

    content = getattr(message, "content", "") or ""
    for match in _URL_RE.finditer(_strip_no_preview_regions(content)):
        candidates.append(match.group(0))

    for embed in getattr(message, "embeds", None) or []:
        embed_url = getattr(embed, "url", None)
        if embed_url:
            candidates.append(str(embed_url))

    urls: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        url = _clean_url(candidate)
        if not url or url == jump_url:
            continue
        scheme, _, rest = url.partition("://")
        if scheme not in {"http", "https"} or not rest:
            continue
        key = url[:-1] if url.endswith("/") else url
        if key in seen:
            continue
        seen.add(key)
        urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def build_fireboard_content(
    reaction_count: int,
    urls: Sequence[str] = (),
    *,
    emoji: str = DEFAULT_FIRE_EMOJI,
) -> str:
    """Build the message text that carries the count and the links to unfurl."""
    header = f"{_display_emoji(emoji)} **{reaction_count}**"
    parts: list[str] = []
    total = len(header)
    for index, url in enumerate(urls):
        piece = f" · {url}" if index == 0 else f"\n{url}"
        if total + len(piece) > _MAX_DESCRIPTION:
            break
        parts.append(piece)
        total += len(piece)
    return header + "".join(parts)


def _is_image(attachment: discord.Attachment) -> bool:
    content_type = attachment.content_type or ""
    if content_type.startswith("image/"):
        return True
    return attachment.filename.lower().endswith(_IMAGE_EXTENSIONS)


def _is_playable_video(attachment: discord.Attachment) -> bool:
    content_type = (attachment.content_type or "").split(";")[0].strip().lower()
    if content_type in _PLAYABLE_VIDEO_TYPES:
        return True
    return attachment.filename.lower().endswith(_PLAYABLE_VIDEO_EXTENSIONS)


def select_video_attachment(
    message: discord.Message, max_bytes: int
) -> discord.Attachment | None:
    """Return the first video attachment that Discord can play and upload.

    ``max_bytes`` of 0 disables the feature. The first video is the one that
    is re-uploaded to the fireboard so Discord renders its native player.
    """
    if max_bytes <= 0:
        return None
    for attachment in getattr(message, "attachments", None) or []:
        if not _is_playable_video(attachment):
            continue
        if attachment.size > max_bytes:
            continue
        return attachment
    return None


def _build_description(message: discord.Message) -> str:
    """Return the quoted text, using a placeholder when only links remain."""
    raw = (getattr(message, "content", "") or "").strip()
    if not raw:
        return _NO_TEXT_PLACEHOLDER
    without_links = _URL_RE.sub(
        " ", _SUPPRESSED_URL_RE.sub(" ", raw)
    ).strip()
    if not without_links:
        return _NO_TEXT_PLACEHOLDER
    return truncate(raw, _MAX_DESCRIPTION)


def build_fireboard_embed(
    message: discord.Message,
    *,
    emoji: str = DEFAULT_FIRE_EMOJI,
    skip_attachment: discord.Attachment | None = None,
) -> discord.Embed:
    """Build the embed published in the fireboard for a source message.

    The reaction count lives in the message content, not in the embed, so
    updating it never replaces the embed list and Discord keeps the native
    link preview (the playable video card) alive.

    ``skip_attachment`` is left out of the embed, used for the video that is
    re-uploaded as a real file so it is not also listed as a link.
    """
    embed = discord.Embed(
        title=f"{_display_emoji(emoji)} Mensaje destacado",
        url=message.jump_url,
        description=_build_description(message),
        color=discord.Color.orange(),
        timestamp=message.created_at,
    )
    embed.set_author(
        name=message.author.display_name,
        icon_url=message.author.display_avatar.url,
    )
    embed.add_field(
        name="Canal",
        value=getattr(message.channel, "mention", "#canal"),
        inline=True,
    )

    attachments = [
        item
        for item in message.attachments
        if skip_attachment is None or item.id != skip_attachment.id
    ]
    images = [item for item in attachments if _is_image(item)]
    first_image = images[0] if images else None
    if first_image is not None:
        embed.set_image(url=first_image.url)

    extra_links = [
        item for item in attachments if item is not first_image
    ][:_MAX_ATTACHMENT_LINKS]
    if extra_links:
        embed.add_field(
            name="Adjuntos",
            value="\n".join(
                f"[{truncate(item.filename, 50)}]({item.url})"
                for item in extra_links
            ),
            inline=False,
        )

    embed.set_footer(text="Fireboard")
    return embed


def build_fireboard_view(jump_url: str) -> discord.ui.View:
    """Return a view with a link button to the original message."""
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            style=discord.ButtonStyle.link,
            label="Ir al mensaje",
            url=jump_url,
        )
    )
    return view
