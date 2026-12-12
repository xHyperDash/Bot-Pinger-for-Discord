"""Unit tests for `src.bot` helpers."""

import asyncio
import unittest

from src.bot import WordCounterBot, _estimate_channel_progress, _format_progress_bar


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


if __name__ == "__main__":
    unittest.main()
