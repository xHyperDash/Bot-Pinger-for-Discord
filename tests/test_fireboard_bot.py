"""Integration-style tests for the fireboard sync flow."""

import asyncio
from datetime import datetime, timezone
import io
from types import SimpleNamespace
import unittest

import discord

from src.bot import WordCounterBot
from src.config import BotConfig
from src.database import WordCountDatabase


class _FakeBoardMessage:
    def __init__(self, message_id: int = 900) -> None:
        self.id = message_id
        self.edits = 0
        self.edit_kwargs: dict[str, object] = {}
        self.deleted = False

    async def edit(self, **kwargs: object) -> None:
        self.edits += 1
        self.edit_kwargs = kwargs

    async def delete(self) -> None:
        self.deleted = True


class _FakeAttachment:
    def __init__(
        self,
        filename: str = "clip.mp4",
        content_type: str | None = "video/mp4",
        size: int = 1024,
        attachment_id: int = 1,
    ) -> None:
        self.id = attachment_id
        self.filename = filename
        self.content_type = content_type
        self.size = size
        self.url = f"https://cdn.example/{filename}"
        self.to_file_calls = 0

    async def to_file(self) -> discord.File:
        self.to_file_calls += 1
        return discord.File(io.BytesIO(b"fake-video"), filename=self.filename)


class _FakeBoardChannel:
    def __init__(self) -> None:
        self.guild = SimpleNamespace(id=1, filesize_limit=10 * 1024 * 1024)
        self.sent: list[dict[str, object]] = []
        self.board_message = _FakeBoardMessage()

    async def send(self, **kwargs: object) -> _FakeBoardMessage:
        self.sent.append(kwargs)
        return self.board_message

    def get_partial_message(self, message_id: int) -> _FakeBoardMessage:
        return self.board_message


class _FakeSourceChannel(discord.TextChannel):
    """Minimal TextChannel stand-in that bypasses the real constructor."""

    def __init__(self, message: object) -> None:
        self.id = 2
        self.message = message
        self.guild = SimpleNamespace(id=1)

    def is_nsfw(self) -> bool:
        return False

    async def fetch_message(self, message_id: int) -> object:
        return self.message


def _make_message(
    count: int,
    content: str = "Mira esto https://youtu.be/abc",
    attachments: list[object] | None = None,
) -> SimpleNamespace:
    author = SimpleNamespace(
        bot=False,
        display_name="Autor",
        display_avatar=SimpleNamespace(url="https://cdn.example/a.png"),
    )
    channel = SimpleNamespace(mention="#general")
    return SimpleNamespace(
        id=100,
        content=content,
        jump_url="https://discord.com/channels/1/2/100",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        author=author,
        channel=channel,
        attachments=list(attachments or []),
        embeds=[],
        reactions=[SimpleNamespace(emoji="🔥", count=count)],
    )


class FireboardSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = WordCountDatabase(":memory:")
        self.bot = object.__new__(WordCounterBot)
        self.bot.db = self.db
        self.bot.config = BotConfig(
            discord_token="x",
            target_words=("test",),
            fireboard_channel_id=999,
            fireboard_threshold=4,
        )
        self.bot._fireboard_locks = {}
        self.bot._fireboard_channel_warned = False

        self.message = _make_message(4)
        self.source = _FakeSourceChannel(self.message)
        self.board = _FakeBoardChannel()

        async def get_board_channel() -> _FakeBoardChannel:
            return self.board

        self.bot._get_fireboard_channel = get_board_channel  # type: ignore[method-assign]
        self.bot.get_channel = (  # type: ignore[method-assign]
            lambda channel_id: self.source if channel_id == 2 else self.board
        )

    def tearDown(self) -> None:
        self.db.close()

    def _sync(self) -> None:
        asyncio.run(self.bot._sync_fireboard(100, 2, 1))

    def test_publishes_updates_and_removes(self) -> None:
        self._sync()

        post = self.db.get_fireboard_post(100)
        self.assertIsNotNone(post)
        assert post is not None
        self.assertEqual(post.reaction_count, 4)
        self.assertEqual(post.board_message_id, 900)
        self.assertEqual(len(self.board.sent), 1)
        published = self.board.sent[0]
        self.assertIn("🔥 **4**", published["content"])
        self.assertIn("https://youtu.be/abc", published["content"])
        self.assertIn("embed", published)

        self.message.reactions = [SimpleNamespace(emoji="🔥", count=7)]
        self._sync()

        self.assertEqual(self.board.board_message.edits, 1)
        edited = self.board.board_message.edit_kwargs
        self.assertIn("🔥 **7**", edited["content"])
        self.assertNotIn("embed", edited)
        self.assertNotIn("embeds", edited)
        updated = self.db.get_fireboard_post(100)
        assert updated is not None
        self.assertEqual(updated.reaction_count, 7)

        self.message.reactions = [SimpleNamespace(emoji="🔥", count=3)]
        self._sync()

        self.assertIsNone(self.db.get_fireboard_post(100))
        self.assertTrue(self.board.board_message.deleted)

    def test_ignores_non_fire_reactions(self) -> None:
        self.message.reactions = [SimpleNamespace(emoji="❤️", count=10)]
        self._sync()

        self.assertIsNone(self.db.get_fireboard_post(100))
        self.assertEqual(len(self.board.sent), 0)

    def test_content_without_links_only_has_the_count(self) -> None:
        self.message = _make_message(4, content="Hola mundo")
        self.source.message = self.message

        self._sync()

        self.assertEqual(self.board.sent[0]["content"], "🔥 **4**")

    def test_publishes_video_as_native_attachment(self) -> None:
        video = _FakeAttachment()
        self.message = _make_message(4, attachments=[video])
        self.source.message = self.message

        self._sync()

        sent = self.board.sent[0]
        uploaded = sent["file"]
        self.assertIsInstance(uploaded, discord.File)
        assert isinstance(uploaded, discord.File)
        self.assertEqual(uploaded.filename, "clip.mp4")
        self.assertEqual(video.to_file_calls, 1)
        fields = {field.name: field.value for field in sent["embed"].fields}
        self.assertNotIn("Adjuntos", fields)

        self.message.reactions = [SimpleNamespace(emoji="🔥", count=5)]
        self._sync()

        edited = self.board.board_message.edit_kwargs
        self.assertNotIn("file", edited)
        self.assertNotIn("embed", edited)
        self.assertEqual(video.to_file_calls, 1)

    def test_video_over_limit_is_listed_as_link_instead(self) -> None:
        video = _FakeAttachment(size=50 * 1024 * 1024)
        self.message = _make_message(4, attachments=[video])
        self.source.message = self.message

        self._sync()

        sent = self.board.sent[0]
        self.assertIsNone(sent["file"])
        self.assertEqual(video.to_file_calls, 0)
        fields = {field.name: field.value for field in sent["embed"].fields}
        self.assertIn("clip.mp4", fields["Adjuntos"])

    def test_video_disabled_with_zero_limit(self) -> None:
        self.bot.config = BotConfig(
            discord_token="x",
            target_words=("test",),
            fireboard_channel_id=999,
            fireboard_threshold=4,
            fireboard_max_video_mb=0,
        )
        video = _FakeAttachment()
        self.message = _make_message(4, attachments=[video])
        self.source.message = self.message

        self._sync()

        self.assertIsNone(self.board.sent[0]["file"])
        self.assertEqual(video.to_file_calls, 0)


if __name__ == "__main__":
    unittest.main()
