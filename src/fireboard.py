"""Helpers for the fireboard: messages highlighted with fire reactions."""

from __future__ import annotations

import discord

DEFAULT_FIRE_EMOJI = "🔥"
_MAX_DESCRIPTION = 2000
_MAX_ATTACHMENT_LINKS = 5
_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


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


def _is_image(attachment: discord.Attachment) -> bool:
    content_type = attachment.content_type or ""
    if content_type.startswith("image/"):
        return True
    return attachment.filename.lower().endswith(_IMAGE_EXTENSIONS)


def build_fireboard_embed(
    message: discord.Message,
    reaction_count: int,
    *,
    emoji: str = DEFAULT_FIRE_EMOJI,
) -> discord.Embed:
    """Build the embed published in the fireboard for a source message."""
    description = truncate(message.content or "", _MAX_DESCRIPTION)
    if not description:
        description = "*(mensaje sin texto)*"

    embed = discord.Embed(
        title="🔥 Mensaje destacado",
        url=message.jump_url,
        description=description,
        color=discord.Color.orange(),
        timestamp=message.created_at,
    )
    embed.set_author(
        name=message.author.display_name,
        icon_url=message.author.display_avatar.url,
    )
    embed.add_field(
        name=f"{_display_emoji(emoji)} Reacciones",
        value=str(reaction_count),
        inline=True,
    )
    embed.add_field(
        name="Canal",
        value=getattr(message.channel, "mention", "#canal"),
        inline=True,
    )

    attachments = list(message.attachments)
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
