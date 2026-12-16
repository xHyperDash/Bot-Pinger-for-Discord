"""SQLite persistence layer for word counts."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
from threading import Lock


@dataclass(frozen=True)
class FireboardPost:
    """A message that has been published to the fireboard."""

    source_message_id: int
    guild_id: int
    source_channel_id: int
    board_message_id: int
    reaction_count: int


class WordCountDatabase:
    """Thread-safe SQLite store for per-guild, per-user word counts."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._lock = Lock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=5.0,
        )
        self._configure_connection()
        self._init_schema()

    def _configure_connection(self) -> None:
        with self._lock:
            if str(self.db_path) != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS word_counts (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    word TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, user_id, word)
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_word_counts_ranking
                ON word_counts (guild_id, word, count DESC);
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_sync_state (
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    word TEXT NOT NULL,
                    backfill_upper_bound_id INTEGER NOT NULL,
                    upper_inclusive INTEGER NOT NULL DEFAULT 0,
                    oldest_scanned_id INTEGER,
                    backfill_completed INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, channel_id, word)
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS fireboard_posts (
                    source_message_id INTEGER PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    source_channel_id INTEGER NOT NULL,
                    board_message_id INTEGER NOT NULL,
                    reaction_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_fireboard_board_message
                ON fireboard_posts (board_message_id);
                """
            )

    def _upsert_increment(self, guild_id: int, user_id: int, word: str, amount: int) -> None:
        self._conn.execute(
            """
            INSERT INTO word_counts (guild_id, user_id, word, count, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(guild_id, user_id, word) DO UPDATE SET
                count = word_counts.count + excluded.count,
                updated_at = CURRENT_TIMESTAMP;
            """,
            (guild_id, user_id, word, amount),
        )

    def increment(self, guild_id: int, user_id: int, word: str, amount: int = 1) -> int:
        """Increment a user's count by `amount` and return their updated total."""
        if amount <= 0:
            raise ValueError("amount debe ser mayor que 0.")

        with self._lock, self._conn:
            self._upsert_increment(guild_id, user_id, word, amount)
            row = self._conn.execute(
                """
                SELECT count
                FROM word_counts
                WHERE guild_id = ? AND user_id = ? AND word = ?;
                """,
                (guild_id, user_id, word),
            ).fetchone()
            return int(row[0]) if row else amount

    def record_live_occurrence(
        self,
        guild_id: int,
        channel_id: int,
        user_id: int,
        word: str,
        amount: int,
        message_id: int,
    ) -> int | None:
        """Record a live message occurrence without overlapping historical backfill.

        Returns the updated guild total count if counted, or None if the message
        belongs to an already-claimed historical backfill range.
        """
        if amount <= 0:
            raise ValueError("amount debe ser mayor que 0.")

        with self._lock, self._conn:
            row = self._conn.execute(
                """
                SELECT backfill_upper_bound_id, upper_inclusive
                FROM channel_sync_state
                WHERE guild_id = ? AND channel_id = ? AND word = ?;
                """,
                (guild_id, channel_id, word),
            ).fetchone()

            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO channel_sync_state (
                        guild_id, channel_id, word,
                        backfill_upper_bound_id, upper_inclusive,
                        oldest_scanned_id, backfill_completed, updated_at
                    )
                    VALUES (?, ?, ?, ?, 0, NULL, 0, CURRENT_TIMESTAMP);
                    """,
                    (guild_id, channel_id, word, message_id),
                )
            else:
                upper_bound = int(row[0])
                if message_id <= upper_bound:
                    return None

            self._upsert_increment(guild_id, user_id, word, amount)
            total_row = self._conn.execute(
                """
                SELECT COALESCE(SUM(count), 0)
                FROM word_counts
                WHERE guild_id = ? AND word = ?;
                """,
                (guild_id, word),
            ).fetchone()
            return int(total_row[0]) if total_row else amount

    def prepare_channel_backfill(
        self,
        guild_id: int,
        channel_id: int,
        word: str,
        default_anchor_id: int,
    ) -> tuple[bool, int, int]:
        """Return `(should_scan, before_message_id, progress_upper_id)`.

        `progress_upper_id` is the exclusive upper message id of the original
        scan, so resumed scans can keep reporting overall channel progress.
        """
        with self._lock, self._conn:
            row = self._conn.execute(
                """
                SELECT backfill_upper_bound_id, upper_inclusive, oldest_scanned_id, backfill_completed
                FROM channel_sync_state
                WHERE guild_id = ? AND channel_id = ? AND word = ?;
                """,
                (guild_id, channel_id, word),
            ).fetchone()

            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO channel_sync_state (
                        guild_id, channel_id, word,
                        backfill_upper_bound_id, upper_inclusive,
                        oldest_scanned_id, backfill_completed, updated_at
                    )
                    VALUES (?, ?, ?, ?, 1, NULL, 0, CURRENT_TIMESTAMP);
                    """,
                    (guild_id, channel_id, word, default_anchor_id),
                )
                return True, default_anchor_id + 1, default_anchor_id + 1

            upper_bound, upper_inclusive, oldest_scanned_id, backfill_completed = row
            if int(backfill_completed) == 1:
                return False, 0, 0

            progress_upper_id = int(upper_bound) + (1 if int(upper_inclusive) else 0)
            if oldest_scanned_id is not None:
                return True, int(oldest_scanned_id), progress_upper_id

            return True, progress_upper_id, progress_upper_id

    def commit_backfill_batch(
        self,
        guild_id: int,
        channel_id: int,
        word: str,
        user_counts: dict[int, int],
        oldest_message_id: int | None,
        completed: bool,
    ) -> None:
        """Atomically persist a batch of historical counts and advance the channel cursor."""
        with self._lock, self._conn:
            for user_id, count in user_counts.items():
                if count > 0:
                    self._upsert_increment(guild_id, user_id, word, count)

            self._conn.execute(
                """
                UPDATE channel_sync_state
                SET oldest_scanned_id = COALESCE(?, oldest_scanned_id),
                    backfill_completed = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE guild_id = ? AND channel_id = ? AND word = ?;
                """,
                (
                    oldest_message_id,
                    1 if completed else 0,
                    guild_id,
                    channel_id,
                    word,
                ),
            )

    def get_user_count(self, guild_id: int, user_id: int, word: str) -> int:
        """Return the total count for a specific user in a guild."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT count
                FROM word_counts
                WHERE guild_id = ? AND user_id = ? AND word = ?;
                """,
                (guild_id, user_id, word),
            ).fetchone()
            return int(row[0]) if row else 0

    def get_total_count(self, guild_id: int, word: str) -> int:
        """Return the combined word count across all users in a guild."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COALESCE(SUM(count), 0)
                FROM word_counts
                WHERE guild_id = ? AND word = ?;
                """,
                (guild_id, word),
            ).fetchone()
            return int(row[0]) if row else 0

    def get_unique_speakers_count(self, guild_id: int, word: str) -> int:
        """Return the number of distinct users who have said the word in a guild."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*)
                FROM word_counts
                WHERE guild_id = ? AND word = ? AND count > 0;
                """,
                (guild_id, word),
            ).fetchone()
            return int(row[0]) if row else 0

    def get_top_users(self, guild_id: int, word: str, limit: int = 10) -> list[tuple[int, int]]:
        """Return `(user_id, count)` pairs ordered from highest to lowest count."""
        if limit <= 0:
            raise ValueError("limit debe ser mayor que 0.")

        with self._lock:
            rows = self._conn.execute(
                """
                SELECT user_id, count
                FROM word_counts
                WHERE guild_id = ? AND word = ? AND count > 0
                ORDER BY count DESC, updated_at ASC
                LIMIT ?;
                """,
                (guild_id, word, limit),
            ).fetchall()
            return [(int(user_id), int(count)) for user_id, count in rows]

    def get_fireboard_post(self, source_message_id: int) -> FireboardPost | None:
        """Return the fireboard entry for a source message, if it exists."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT source_message_id, guild_id, source_channel_id,
                       board_message_id, reaction_count
                FROM fireboard_posts
                WHERE source_message_id = ?;
                """,
                (source_message_id,),
            ).fetchone()
        if row is None:
            return None
        return FireboardPost(*(int(value) for value in row))

    def get_fireboard_post_by_board_message(
        self, board_message_id: int
    ) -> FireboardPost | None:
        """Return the fireboard entry that points to a board message."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT source_message_id, guild_id, source_channel_id,
                       board_message_id, reaction_count
                FROM fireboard_posts
                WHERE board_message_id = ?;
                """,
                (board_message_id,),
            ).fetchone()
        if row is None:
            return None
        return FireboardPost(*(int(value) for value in row))

    def save_fireboard_post(
        self,
        source_message_id: int,
        guild_id: int,
        source_channel_id: int,
        board_message_id: int,
        reaction_count: int,
    ) -> None:
        """Insert or update the fireboard entry for a source message."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO fireboard_posts (
                    source_message_id, guild_id, source_channel_id,
                    board_message_id, reaction_count, updated_at
                )
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(source_message_id) DO UPDATE SET
                    guild_id = excluded.guild_id,
                    source_channel_id = excluded.source_channel_id,
                    board_message_id = excluded.board_message_id,
                    reaction_count = excluded.reaction_count,
                    updated_at = CURRENT_TIMESTAMP;
                """,
                (
                    source_message_id,
                    guild_id,
                    source_channel_id,
                    board_message_id,
                    reaction_count,
                ),
            )

    def update_fireboard_count(
        self, source_message_id: int, reaction_count: int
    ) -> None:
        """Update the stored reaction count for a fireboard entry."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE fireboard_posts
                SET reaction_count = ?, updated_at = CURRENT_TIMESTAMP
                WHERE source_message_id = ?;
                """,
                (reaction_count, source_message_id),
            )

    def delete_fireboard_post(self, source_message_id: int) -> None:
        """Remove the fireboard entry for a source message."""
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM fireboard_posts WHERE source_message_id = ?;",
                (source_message_id,),
            )

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()
