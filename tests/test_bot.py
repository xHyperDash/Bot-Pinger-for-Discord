"""Unit tests for the progress bar helper in `src.bot`."""

import unittest

from src.bot import _format_progress_bar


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


if __name__ == "__main__":
    unittest.main()
