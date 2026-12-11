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


if __name__ == "__main__":
    unittest.main()
