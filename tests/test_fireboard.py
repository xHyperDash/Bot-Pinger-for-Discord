"""Unit tests for `src.fireboard` helpers."""

from datetime import datetime, timezone
from types import SimpleNamespace
import unittest

import discord

from src.fireboard import (
    build_fireboard_content,
    build_fireboard_embed,
    build_fireboard_view,
    count_fire_reactions,
    extract_preview_urls,
    is_fire_emoji,
    select_video_attachment,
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


class ExtractPreviewUrlsTests(unittest.TestCase):
    def _message(self, content: str = "", embeds: list[object] | None = None):
        return SimpleNamespace(
            content=content,
            embeds=embeds or [],
            jump_url="https://discord.com/channels/1/2/3",
        )

    def test_extracts_content_urls_in_order(self) -> None:
        urls = extract_preview_urls(
            self._message("Mira https://youtu.be/abc y https://example.com/x")
        )
        self.assertEqual(
            urls, ["https://youtu.be/abc", "https://example.com/x"]
        )

    def test_skips_angle_bracket_urls(self) -> None:
        self.assertEqual(
            extract_preview_urls(self._message("<https://youtu.be/abc>")), []
        )

    def test_skips_fenced_code_blocks(self) -> None:
        self.assertEqual(
            extract_preview_urls(
                self._message("```\nhttps://youtu.be/abc\n```")
            ),
            [],
        )

    def test_skips_inline_code(self) -> None:
        self.assertEqual(
            extract_preview_urls(self._message("`https://youtu.be/abc`")), []
        )

    def test_markdown_masked_link(self) -> None:
        self.assertEqual(
            extract_preview_urls(
                self._message("[video](https://youtu.be/abc)")
            ),
            ["https://youtu.be/abc"],
        )

    def test_strips_trailing_punctuation(self) -> None:
        self.assertEqual(
            extract_preview_urls(self._message("Mira https://example.com/x.")),
            ["https://example.com/x"],
        )

    def test_deduplicates_and_limits(self) -> None:
        content = (
            "https://a.com/1 https://a.com/2 https://a.com/3 https://a.com/4"
        )
        self.assertEqual(
            extract_preview_urls(self._message(content)),
            ["https://a.com/1", "https://a.com/2", "https://a.com/3"],
        )
        self.assertEqual(
            len(extract_preview_urls(self._message(content), limit=4)), 4
        )

    def test_ignores_jump_url(self) -> None:
        self.assertEqual(
            extract_preview_urls(
                self._message("https://discord.com/channels/1/2/3")
            ),
            [],
        )

    def test_includes_embed_urls(self) -> None:
        embed = SimpleNamespace(url="https://youtu.be/abc")
        self.assertEqual(
            extract_preview_urls(self._message("Hola", embeds=[embed])),
            ["https://youtu.be/abc"],
        )

    def test_no_links(self) -> None:
        self.assertEqual(extract_preview_urls(self._message("Hola")), [])

    def test_zero_limit(self) -> None:
        self.assertEqual(
            extract_preview_urls(self._message("https://a.com"), limit=0), []
        )


class VideoAttachmentTests(unittest.TestCase):
    def _attachment(
        self,
        filename: str,
        content_type: str | None,
        size: int = 1024,
        attachment_id: int = 1,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            id=attachment_id,
            filename=filename,
            content_type=content_type,
            size=size,
            url=f"https://cdn.example/{filename}",
        )

    def _message(self, *attachments: object) -> SimpleNamespace:
        return SimpleNamespace(attachments=list(attachments))

    def test_selects_video_by_content_type(self) -> None:
        video = self._attachment("clip.bin", "video/mp4")
        self.assertIs(
            select_video_attachment(self._message(video), 10_000_000), video
        )

    def test_selects_video_by_extension_without_content_type(self) -> None:
        for filename in ("clip.mp4", "clip.WEBM", "clip.mov", "clip.m4v"):
            with self.subTest(filename=filename):
                video = self._attachment(filename, None)
                self.assertIs(
                    select_video_attachment(self._message(video), 10_000_000),
                    video,
                )

    def test_ignores_images_and_documents(self) -> None:
        image = self._attachment("foto.png", "image/png", attachment_id=1)
        pdf = self._attachment("doc.pdf", "application/pdf", attachment_id=2)
        self.assertIsNone(
            select_video_attachment(self._message(image, pdf), 10_000_000)
        )

    def test_ignores_videos_that_are_too_big(self) -> None:
        video = self._attachment("clip.mp4", "video/mp4", size=20_000_000)
        self.assertIsNone(select_video_attachment(self._message(video), 10_000_000))
        self.assertIs(
            select_video_attachment(self._message(video), 20_000_000), video
        )

    def test_zero_limit_disables_video(self) -> None:
        video = self._attachment("clip.mp4", "video/mp4")
        self.assertIsNone(select_video_attachment(self._message(video), 0))

    def test_returns_first_eligible_video(self) -> None:
        small = self._attachment("small.mp4", "video/mp4", size=100, attachment_id=1)
        big = self._attachment(
            "big.mp4", "video/mp4", size=50_000_000, attachment_id=2
        )
        other = self._attachment("other.webm", "video/webm", size=200, attachment_id=3)
        self.assertIs(
            select_video_attachment(self._message(small, big, other), 10_000_000),
            small,
        )
        self.assertIs(
            select_video_attachment(self._message(big, other), 10_000_000), other
        )

    def test_no_attachments(self) -> None:
        self.assertIsNone(select_video_attachment(self._message(), 10_000_000))


class ContentTests(unittest.TestCase):
    def test_count_only(self) -> None:
        self.assertEqual(build_fireboard_content(7), "🔥 **7**")

    def test_count_and_one_link(self) -> None:
        self.assertEqual(
            build_fireboard_content(4, ["https://youtu.be/abc"]),
            "🔥 **4** · https://youtu.be/abc",
        )

    def test_count_and_several_links(self) -> None:
        self.assertEqual(
            build_fireboard_content(
                5, ["https://a.com/1", "https://a.com/2"]
            ),
            "🔥 **5** · https://a.com/1\nhttps://a.com/2",
        )

    def test_custom_emoji(self) -> None:
        self.assertEqual(
            build_fireboard_content(4, emoji="fire:123"), "<:fire:123> **4**"
        )

    def test_drops_links_that_do_not_fit(self) -> None:
        huge = "https://example.com/" + "a" * 2100
        self.assertEqual(build_fireboard_content(4, [huge]), "🔥 **4**")
        self.assertEqual(
            build_fireboard_content(4, ["https://a.com", huge]),
            "🔥 **4** · https://a.com",
        )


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
        embed = build_fireboard_embed(self._message())  # type: ignore[arg-type]
        self.assertEqual(embed.description, "Hola mundo")
        self.assertEqual(embed.url, "https://discord.com/channels/1/2/3")
        self.assertEqual(embed.author.name, "Autor")
        self.assertEqual(embed.title, "🔥 Mensaje destacado")
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields, {"Canal": "#general"})

    def test_empty_content_uses_placeholder(self) -> None:
        embed = build_fireboard_embed(  # type: ignore[arg-type]
            self._message(content="   ")
        )
        self.assertEqual(embed.description, "*(mensaje sin texto)*")

    def test_link_only_content_uses_placeholder(self) -> None:
        embed = build_fireboard_embed(  # type: ignore[arg-type]
            self._message(content="https://youtu.be/abc")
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
            self._message(attachments=[image, pdf, second_image])
        )
        self.assertEqual(embed.image.url, "https://cdn.example/img.png")
        fields = {field.name: field.value for field in embed.fields}
        self.assertIn("doc.pdf", fields["Adjuntos"])
        self.assertIn("img2.jpg", fields["Adjuntos"])

    def test_skip_attachment_is_not_listed_as_link(self) -> None:
        video = SimpleNamespace(
            id=9,
            url="https://cdn.example/clip.mp4",
            content_type="video/mp4",
            filename="clip.mp4",
        )
        pdf = SimpleNamespace(
            id=10,
            url="https://cdn.example/doc.pdf",
            content_type="application/pdf",
            filename="doc.pdf",
        )
        embed = build_fireboard_embed(  # type: ignore[arg-type]
            self._message(attachments=[video, pdf]),
            skip_attachment=video,
        )
        fields = {field.name: field.value for field in embed.fields}
        self.assertNotIn("clip.mp4", fields["Adjuntos"])
        self.assertIn("doc.pdf", fields["Adjuntos"])

    def test_custom_emoji_in_title(self) -> None:
        embed = build_fireboard_embed(  # type: ignore[arg-type]
            self._message(), emoji="fire:123"
        )
        self.assertTrue(embed.title.startswith("<:fire:123>"))


class ViewTests(unittest.TestCase):
    def test_view_has_link_button(self) -> None:
        view = build_fireboard_view("https://discord.com/channels/1/2/3")
        self.assertEqual(len(view.children), 1)
        button = view.children[0]
        self.assertIsInstance(button, discord.ui.Button)
        self.assertEqual(button.url, "https://discord.com/channels/1/2/3")


if __name__ == "__main__":
    unittest.main()
