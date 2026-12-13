"""Unit tests for `src.bot` helpers."""

import asyncio
from types import SimpleNamespace
import unittest

from src.bot import (
    WordCounterBot,
    _PingSession,
    _build_ping_content,
    _estimate_channel_progress,
    _format_progress_bar,
    _parse_remove_args,
)
from src.config import BotConfig
from src.counter import WordCounter
from src.database import WordCountDatabase


class ProgressBarTests(unittest.TestCase):
    def test_empty_bar(self) -> None:
        self.assertEqual(_format_progress_bar(0, 10, width=5), "░░░░░")

    def test_full_bar(self) -> None:
        self.assertEqual(_format_progress_bar(10, 10, width=5), "█████")

    def test_partial_bar(self) -> None:
        self.assertEqual(_format_progress_bar(5, 10, width=10), "█████░░░░░")

    def test_zero_total(self) -> None:
        self.assertEqual(_format_progress_bar(0, 0, width=4), "░░░░")

    def test_clamps_out_of_range(self) -> None:
        self.assertEqual(_format_progress_bar(20, 10, width=4), "████")
        self.assertEqual(_format_progress_bar(-1, 10, width=4), "░░░░")


class ScanCancellationTests(unittest.TestCase):
    def test_scan_returns_cancelado_when_stop_event_is_set(self) -> None:
        bot = object.__new__(WordCounterBot)
        stop_event = asyncio.Event()
        stop_event.set()

        status, messages, hits = asyncio.run(
            bot._scan_channel_history(1, None, stop_event=stop_event)
        )

        self.assertEqual((status, messages, hits), ("cancelado", 0, 0))


class ChannelProgressTests(unittest.TestCase):
    def test_half_way_returns_half(self) -> None:
        self.assertAlmostEqual(_estimate_channel_progress(1000, 500, 0), 0.5)

    def test_at_oldest_message_returns_full(self) -> None:
        self.assertAlmostEqual(_estimate_channel_progress(1000, 0, 0), 1.0)

    def test_clamps_out_of_range(self) -> None:
        self.assertEqual(_estimate_channel_progress(1000, 1200, 0), 0.0)
        self.assertEqual(_estimate_channel_progress(1000, -100, 0), 1.0)

    def test_unknown_oldest_returns_none(self) -> None:
        self.assertIsNone(_estimate_channel_progress(1000, 500, None))

    def test_invalid_range_returns_none(self) -> None:
        self.assertIsNone(_estimate_channel_progress(100, 50, 100))


class _FakeMember:
    id = 123
    mention = "<@123>"


class _FakeChannel:
    def __init__(self, stop_event: asyncio.Event | None = None) -> None:
        self.sent: list[str] = []
        self.allowed_mentions: list[object] = []
        self.stop_event = stop_event

    async def send(self, content: str, **kwargs: object) -> None:
        self.sent.append(content)
        self.allowed_mentions.append(kwargs.get("allowed_mentions"))
        if self.stop_event is not None and len(self.sent) == 1:
            self.stop_event.set()


def _make_session(stop_event: asyncio.Event) -> _PingSession:
    return _PingSession(
        requester_id=1,
        requester_name="Solicitante",
        target_id=123,
        target_name="Objetivo",
        channel_id=456,
        stop_event=stop_event,
    )


class PingPermissionTests(unittest.TestCase):
    def _bot(
        self,
        *,
        owner_ids: frozenset[int] = frozenset(),
        ping_allowed_ids: frozenset[int] = frozenset(),
    ) -> WordCounterBot:
        bot = object.__new__(WordCounterBot)
        bot.config = SimpleNamespace(
            owner_ids=owner_ids,
            ping_allowed_ids=ping_allowed_ids,
        )
        return bot

    def test_owner_is_allowed(self) -> None:
        bot = self._bot(owner_ids=frozenset({10}))
        self.assertTrue(bot._can_use_ping(10))

    def test_user_in_ping_allowed_is_allowed(self) -> None:
        bot = self._bot(ping_allowed_ids=frozenset({20}))
        self.assertTrue(bot._can_use_ping(20))

    def test_other_user_is_denied(self) -> None:
        bot = self._bot(
            owner_ids=frozenset({10}),
            ping_allowed_ids=frozenset({20}),
        )
        self.assertFalse(bot._can_use_ping(30))


class PingLoopTests(unittest.TestCase):
    def test_sends_until_max_messages_and_notifies(self) -> None:
        bot = object.__new__(WordCounterBot)
        stop_event = asyncio.Event()
        session = _make_session(stop_event)
        bot._active_ping = session
        channel = _FakeChannel()

        asyncio.run(
            bot._ping_loop(
                channel,  # type: ignore[arg-type]
                _FakeMember(),  # type: ignore[arg-type]
                "hola",
                session,
                interval=0.01,
                max_messages=2,
            )
        )

        self.assertEqual(len(channel.sent), 3)
        self.assertEqual(channel.sent[0], "<@123> hola")
        self.assertEqual(channel.sent[1], "<@123> hola")
        self.assertIn("Ping finalizado", channel.sent[2])
        self.assertIsNone(bot._active_ping)
        self.assertIsNotNone(channel.allowed_mentions[0])

    def test_stop_event_ends_loop_without_final_notice(self) -> None:
        bot = object.__new__(WordCounterBot)
        stop_event = asyncio.Event()
        session = _make_session(stop_event)
        bot._active_ping = session
        channel = _FakeChannel(stop_event=stop_event)

        asyncio.run(
            bot._ping_loop(
                channel,  # type: ignore[arg-type]
                _FakeMember(),  # type: ignore[arg-type]
                "hola",
                session,
                interval=10.0,
                max_messages=100,
            )
        )

        self.assertEqual(len(channel.sent), 1)
        self.assertIsNone(bot._active_ping)

    def test_sends_only_mention_when_message_is_empty(self) -> None:
        bot = object.__new__(WordCounterBot)
        stop_event = asyncio.Event()
        session = _make_session(stop_event)
        bot._active_ping = session
        channel = _FakeChannel()

        asyncio.run(
            bot._ping_loop(
                channel,  # type: ignore[arg-type]
                _FakeMember(),  # type: ignore[arg-type]
                "   ",
                session,
                interval=0.01,
                max_messages=1,
            )
        )

        self.assertEqual(channel.sent[0], "<@123>")
        self.assertIsNone(bot._active_ping)


class PingContentTests(unittest.TestCase):
    def test_mention_only_when_message_is_empty(self) -> None:
        self.assertEqual(_build_ping_content("<@123>", ""), "<@123>")
        self.assertEqual(_build_ping_content("<@123>", "   "), "<@123>")

    def test_mention_plus_trimmed_message(self) -> None:
        self.assertEqual(_build_ping_content("<@123>", " hola "), "<@123> hola")


class RemoveArgsTests(unittest.TestCase):
    def test_only_amount_deletes_from_everyone(self) -> None:
        self.assertEqual(_parse_remove_args(["50"]), (None, 50))

    def test_user_id_and_amount(self) -> None:
        self.assertEqual(_parse_remove_args(["123456789", "25"]), (123456789, 25))

    def test_accepts_user_mentions(self) -> None:
        self.assertEqual(_parse_remove_args(["<@123>", "10"]), (123, 10))
        self.assertEqual(_parse_remove_args(["<@!123>", "10"]), (123, 10))

    def test_rejects_invalid_amounts(self) -> None:
        for args in (["0"], ["-1"], ["abc"], ["501"]):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    _parse_remove_args(args)

    def test_rejects_too_many_or_no_arguments(self) -> None:
        for args in ([], ["1", "2", "3"]):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    _parse_remove_args(args)


class CommandRegistrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = WordCountDatabase(":memory:")
        self.bot = WordCounterBot(
            BotConfig(discord_token="x", target_words=("test",)),
            self.db,
            WordCounter("test"),
        )

    def tearDown(self) -> None:
        self.db.close()

    def test_remove_command_is_registered(self) -> None:
        self.assertIsNotNone(self.bot.get_command("remove"))
        self.assertIn("remove", self.bot._command_names)

    def test_ping_message_argument_is_optional(self) -> None:
        command = self.bot.get_command("ping")
        self.assertIsNotNone(command)
        self.assertEqual(command.clean_params["mensaje"].default, "")


if __name__ == "__main__":
    unittest.main()
