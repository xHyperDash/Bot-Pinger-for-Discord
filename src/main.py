"""Entrypoint for running the Discord word counter bot."""

import logging
import sys

from src.bot import WordCounterBot
from src.config import load_config
from src.counter import WordCounter
from src.database import WordCountDatabase


def configure_logging() -> None:
    """Configure application logging to stdout."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


def main() -> None:
    """Load configuration, initialize SQLite storage, and run the bot."""
    configure_logging()
    config = load_config()
    counter = WordCounter(
        target_words=config.target_words,
        ignore_accents=config.ignore_accents,
    )
    db = WordCountDatabase(config.db_path)
    bot = WordCounterBot(config=config, db=db, counter=counter)

    try:
        bot.run(config.discord_token, log_handler=None)
    finally:
        db.close()


if __name__ == "__main__":
    main()
