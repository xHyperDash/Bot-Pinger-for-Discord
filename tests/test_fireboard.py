"""Unit tests for `src.fireboard` helpers."""

from datetime import datetime, timezone
from types import SimpleNamespace
import unittest

import discord

from src.fireboard import (
    build_fireboard_embed,
    build_fireboard_view,
    count_fire_reactions,
    is_fire_emoji,
    truncate,
)


class EmojiMatchingTests(unittest.TestCase):
    def test_standard_fire_matches(self) -> None:
        self.assertTrue(is_fire_emoji("🔥"))
        self.assertTrue(is_fire_emoji(discord.PartialEmoji(name="🔥")))

    def test_other_emoji_does_not_match(self) -> None:
        self.assertFalse(is_fire_emoji("❤️"))
        self.assertFalse(is_fire_emoji(discord.PartialEmoji(name="❤️")))

    def test_custom_emoji_matches_by_id(self) -> None:
        emoji = discord.PartialEmoji(name="fire", id=123)
        self.assertTrue(is_fire_emoji(emoji, "fire:123"))
        self.assertTrue(is_fire_emoji(emoji, "<:fire:123>"))
        self.assertTrue(is_fire_emoji(emoji, "<a:fire:123>"))

    def test_custom_emoji_does_not_match_standard_config(self) -> None:
        emoji = discord.PartialEmoji(name="fire", id=123)
        self.assertFalse(is_fire_emoji(emoji, "🔥"))

    def test_empty_config_never_matches(self) -> None:
        self.assertFalse(is_fire_emoji("🔥", ""))


class TruncateTests(unittest.TestCase):
    def test_short_text_is_unchanged(self) -> None:
        self.assertEqual(truncate("hola", 10), "hola")

    def test_long_text_is_trimmed(self) -> None:
        result = truncate("abcdefghij", 5)
        self.assertEqual(len(result), 5)
        self.assertTrue(result.endswith("…"))

    def test_strips_whitespace(self) -> None:
        self.assertEqual(truncate("  hola  ", 10), "hola")

    def test_zero_limit(self) -> None:
        self.assertEqual(truncate("hola", 0), "")


class CountReactionsTests(unittest.TestCase):
    def test_sums_only_fire_reactions(self) -> None:
        message = SimpleNamespace(
            reactions=[
                SimpleNamespace(emoji="🔥", count=4),
                SimpleNamespace(emoji="❤️", count=10),
                SimpleNamespace(emoji=discord.PartialEmoji(name="🔥"), count=2),
            ]
        )
        self.assertEqual(count_fire_reactions(message), 6)

    def test_no_reactions(self) -> None:
        self.assertEqual(count_fire_reactions(SimpleNamespace(reactions=[])), 0)


class EmbedTests(unittest.TestCase):
    def _message(self, **overrides: object) -> SimpleNamespace:
        author = SimpleNamespace(
            display_name="Autor",
            display_avatar=SimpleNamespace(url="https://cdn.example/avatar.png"),
        )
        channel = SimpleNamespace(mention="#general")
        base: dict[str, object] = {
            "content": "Hola mundo",
            "jump_url": "https://discord.com/channels/1/2/3",
            "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
            "author": author,
            "channel": channel,
            "attachments": [],
        }
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_basic_embed(self) -> None:
        embed = build_fireboard_embed(self._message(), 7)  # type: ignore[arg-type]
        self.assertEqual(embed.description, "Hola mundo")
        self.assertEqual(embed.url, "https://discord.com/channels/1/2/3")
        self.assertEqual(embed.author.name, "Autor")
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields["🔥 Reacciones"], "7")
        self.assertEqual(fields["Canal"], "#general")

    def test_empty_content_uses_placeholder(self) -> None:
        embed = build_fireboard_embed(  # type: ignore[arg-type]
            self._message(content="   "), 4
        )
        self.assertEqual(embed.description, "*(mensaje sin texto)*")

    def test_first_image_and_extra_links(self) -> None:
        image = SimpleNamespace(
            url="https://cdn.example/img.png",
            content_type="image/png",
            filename="img.png",
        )
        pdf = SimpleNamespace(
            url="https://cdn.example/doc.pdf",
            content_type="application/pdf",
            filename="doc.pdf",
        )
        second_image = SimpleNamespace(
            url="https://cdn.example/img2.jpg",
            content_type="image/jpeg",
            filename="img2.jpg",
        )
        embed = build_fireboard_embed(  # type: ignore[arg-type]
            self._message(attachments=[image, pdf, second_image]), 4
        )
        self.assertEqual(embed.image.url, "https://cdn.example/img.png")
        fields = {field.name: field.value for field in embed.fields}
        self.assertIn("doc.pdf", fields["Adjuntos"])
        self.assertIn("img2.jpg", fields["Adjuntos"])

    def test_custom_emoji_field_name(self) -> None:
        embed = build_fireboard_embed(  # type: ignore[arg-type]
            self._message(), 4, emoji="fire:123"
        )
        self.assertIn("Reacciones", embed.fields[0].name)


class ViewTests(unittest.TestCase):
    def test_view_has_link_button(self) -> None:
        view = build_fireboard_view("https://discord.com/channels/1/2/3")
        self.assertEqual(len(view.children), 1)
        button = view.children[0]
        self.assertIsInstance(button, discord.ui.Button)
        self.assertEqual(button.url, "https://discord.com/channels/1/2/3")


if __name__ == "__main__":
    unittest.main()
