"""Unit tests for `src.config`."""

import os
import unittest
from unittest.mock import patch

from src.config import load_config


class ConfigTests(unittest.TestCase):
    def test_parses_multiple_target_words_and_announce_every(self) -> None:
        env = {
            "DISCORD_TOKEN": "token-de-prueba",
            "TARGET_WORD": "chamba, chambear , , chambita ",
            "ANNOUNCE_EVERY": "100",
        }
        with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            config = load_config()

        self.assertEqual(config.target_words, ("chamba", "chambear", "chambita"))
        self.assertEqual(config.announce_every, 100)

    def test_rejects_empty_target_words_list(self) -> None:
        env = {
            "DISCORD_TOKEN": "token-de-prueba",
            "TARGET_WORD": " , , ",
        }
        with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError):
                load_config()

    def test_parses_ping_allowed_ids(self) -> None:
        env = {
            "DISCORD_TOKEN": "token-de-prueba",
            "TARGET_WORD": "chamba",
            "OWNER_IDS": "111, 222",
            "PING_ALLOWED": "333, 444 ,, 333",
        }
        with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            config = load_config()

        self.assertEqual(config.owner_ids, frozenset({111, 222}))
        self.assertEqual(config.ping_allowed_ids, frozenset({333, 444}))

    def test_parses_fireboard_settings(self) -> None:
        env = {
            "DISCORD_TOKEN": "token-de-prueba",
            "TARGET_WORD": "chamba",
            "FIREBOARD_CHANNEL_ID": "1582603665342992516",
            "FIREBOARD_THRESHOLD": "7",
            "FIREBOARD_EMOJI": "🔥",
        }
        with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            config = load_config()

        self.assertEqual(config.fireboard_channel_id, 1582603665342992516)
        self.assertEqual(config.fireboard_threshold, 7)
        self.assertEqual(config.fireboard_emoji, "🔥")

    def test_parses_fireboard_video_limit(self) -> None:
        env = {
            "DISCORD_TOKEN": "token-de-prueba",
            "TARGET_WORD": "chamba",
            "FIREBOARD_MAX_VIDEO_MB": "25",
        }
        with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            config = load_config()

        self.assertEqual(config.fireboard_max_video_mb, 25)

    def test_fireboard_video_limit_defaults_and_can_be_disabled(self) -> None:
        base = {
            "DISCORD_TOKEN": "token-de-prueba",
            "TARGET_WORD": "chamba",
        }
        with patch("src.config.load_dotenv"), patch.dict(os.environ, base, clear=True):
            self.assertEqual(load_config().fireboard_max_video_mb, 10)

        env = dict(base, FIREBOARD_MAX_VIDEO_MB="0")
        with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            self.assertEqual(load_config().fireboard_max_video_mb, 0)

    def test_rejects_invalid_fireboard_video_limit(self) -> None:
        for value in ("-1", "abc"):
            with self.subTest(value=value):
                env = {
                    "DISCORD_TOKEN": "token-de-prueba",
                    "TARGET_WORD": "chamba",
                    "FIREBOARD_MAX_VIDEO_MB": value,
                }
                with patch("src.config.load_dotenv"), patch.dict(
                    os.environ, env, clear=True
                ):
                    with self.assertRaises(ValueError):
                        load_config()

    def test_fireboard_is_disabled_by_default(self) -> None:
        env = {
            "DISCORD_TOKEN": "token-de-prueba",
            "TARGET_WORD": "chamba",
        }
        with patch("src.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            config = load_config()

        self.assertIsNone(config.fireboard_channel_id)
        self.assertEqual(config.fireboard_threshold, 4)
        self.assertEqual(config.fireboard_emoji, "🔥")

    def test_rejects_invalid_fireboard_threshold(self) -> None:
        for value in ("0", "-3", "abc"):
            with self.subTest(value=value):
                env = {
                    "DISCORD_TOKEN": "token-de-prueba",
                    "TARGET_WORD": "chamba",
                    "FIREBOARD_THRESHOLD": value,
                }
                with patch("src.config.load_dotenv"), patch.dict(
                    os.environ, env, clear=True
                ):
                    with self.assertRaises(ValueError):
                        load_config()


if __name__ == "__main__":
    unittest.main()
