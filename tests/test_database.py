"""Unit tests for `src.database`."""

import tempfile
from pathlib import Path
import unittest

from src.database import WordCountDatabase


class WordCountDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_counts.db"
        self.db = WordCountDatabase(self.db_path)

    def tearDown(self) -> None:
        self.db.close()
        self.tmp_dir.cleanup()

    def test_increment_and_totals(self) -> None:
        self.assertEqual(self.db.increment(guild_id=1, user_id=10, word="hola", amount=2), 2)
        self.assertEqual(self.db.increment(guild_id=1, user_id=10, word="hola", amount=3), 5)
        self.assertEqual(self.db.increment(guild_id=1, user_id=20, word="hola", amount=4), 4)

        self.assertEqual(self.db.get_user_count(1, 10, "hola"), 5)
        self.assertEqual(self.db.get_user_count(1, 99, "hola"), 0)
        self.assertEqual(self.db.get_total_count(1, "hola"), 9)
        self.assertEqual(self.db.get_unique_speakers_count(1, "hola"), 2)

    def test_top_users_ordering_and_guild_isolation(self) -> None:
        self.db.increment(1, 100, "pan", 3)
        self.db.increment(1, 200, "pan", 7)
        self.db.increment(1, 300, "pan", 5)
        self.db.increment(2, 999, "pan", 50)

        top = self.db.get_top_users(guild_id=1, word="pan", limit=2)
        self.assertEqual(top, [(200, 7), (300, 5)])
        self.assertEqual(self.db.get_total_count(2, "pan"), 50)

    def test_live_before_backfill_prevents_overlap(self) -> None:
        self.assertEqual(self.db.record_live_occurrence(1, 50, 10, "pan", 2, message_id=1000), 2)
        self.assertIsNone(self.db.record_live_occurrence(1, 50, 10, "pan", 2, message_id=1000))
        self.assertEqual(self.db.record_live_occurrence(1, 50, 10, "pan", 1, message_id=1050), 3)

        should_scan, before_id, progress_upper = self.db.prepare_channel_backfill(
            1, 50, "pan", default_anchor_id=2000
        )
        self.assertTrue(should_scan)
        self.assertEqual(before_id, 1000)
        self.assertEqual(progress_upper, 1000)

        self.db.commit_backfill_batch(1, 50, "pan", {10: 4, 20: 3}, oldest_message_id=500, completed=False)
        should_scan_resume, resume_before, resume_upper = self.db.prepare_channel_backfill(
            1, 50, "pan", default_anchor_id=2000
        )
        self.assertTrue(should_scan_resume)
        self.assertEqual(resume_before, 500)
        self.assertEqual(resume_upper, 1000)

        self.db.commit_backfill_batch(1, 50, "pan", {20: 2}, oldest_message_id=100, completed=True)
        should_scan_again, _, _ = self.db.prepare_channel_backfill(1, 50, "pan", default_anchor_id=3000)
        self.assertFalse(should_scan_again)

        self.assertEqual(self.db.get_user_count(1, 10, "pan"), 7)
        self.assertEqual(self.db.get_user_count(1, 20, "pan"), 5)

    def test_backfill_anchor_skips_live_inside_anchor_range(self) -> None:
        should_scan, before_id, progress_upper = self.db.prepare_channel_backfill(
            1, 77, "pan", default_anchor_id=5000
        )
        self.assertTrue(should_scan)
        self.assertEqual(before_id, 5001)
        self.assertEqual(progress_upper, 5001)

        self.assertIsNone(self.db.record_live_occurrence(1, 77, 10, "pan", 3, message_id=5000))
        self.assertEqual(self.db.record_live_occurrence(1, 77, 10, "pan", 2, message_id=5001), 2)
        self.assertEqual(self.db.get_user_count(1, 10, "pan"), 2)

    def test_fireboard_posts_crud(self) -> None:
        self.assertIsNone(self.db.get_fireboard_post(100))

        self.db.save_fireboard_post(
            source_message_id=100,
            guild_id=1,
            source_channel_id=50,
            board_message_id=900,
            reaction_count=4,
        )
        post = self.db.get_fireboard_post(100)
        self.assertIsNotNone(post)
        assert post is not None
        self.assertEqual(post.guild_id, 1)
        self.assertEqual(post.source_channel_id, 50)
        self.assertEqual(post.board_message_id, 900)
        self.assertEqual(post.reaction_count, 4)

        self.db.update_fireboard_count(100, 7)
        updated = self.db.get_fireboard_post(100)
        assert updated is not None
        self.assertEqual(updated.reaction_count, 7)

        by_board = self.db.get_fireboard_post_by_board_message(900)
        assert by_board is not None
        self.assertEqual(by_board.source_message_id, 100)

        self.db.save_fireboard_post(
            source_message_id=100,
            guild_id=1,
            source_channel_id=50,
            board_message_id=901,
            reaction_count=8,
        )
        replaced = self.db.get_fireboard_post(100)
        assert replaced is not None
        self.assertEqual(replaced.board_message_id, 901)
        self.assertEqual(replaced.reaction_count, 8)
        self.assertIsNone(self.db.get_fireboard_post_by_board_message(900))

        self.db.delete_fireboard_post(100)
        self.assertIsNone(self.db.get_fireboard_post(100))


if __name__ == "__main__":
    unittest.main()
