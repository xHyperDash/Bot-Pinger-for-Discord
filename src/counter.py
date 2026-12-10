"""Pure word-matching and occurrence counting logic."""

import re
import unicodedata

# Strip Discord custom emojis (<:name:123>, <a:name:123>) and mentions (<@123>, <#123>, <@&123>)
# so emoji names or IDs never count as spoken words.
_DISCORD_TOKEN_PATTERN = re.compile(r"<a?:[^:>]+:\d+>|<[@#][!&]?\d+>")


def normalize_text(text: str, ignore_accents: bool = True) -> str:
    """Normalize text for case-insensitive (and optionally accent-insensitive) matching."""
    if ignore_accents:
        decomposed = unicodedata.normalize("NFD", text)
        text = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return text.casefold()


class WordCounter:
    """Counts exact whole-word occurrences of a fixed target word in text."""

    def __init__(self, target_word: str, ignore_accents: bool = True) -> None:
        cleaned = target_word.strip()
        if not cleaned:
            raise ValueError("La palabra objetivo (TARGET_WORD) no puede estar vacía.")

        self.raw_word = cleaned
        self.ignore_accents = ignore_accents
        self.normalized_word = normalize_text(cleaned, ignore_accents=ignore_accents)
        self._pattern = re.compile(
            rf"(?<!\w){re.escape(self.normalized_word)}(?!\w)",
            re.UNICODE,
        )

    def count_occurrences(self, text: str) -> int:
        """Return how many times the target word appears as a standalone word in `text`."""
        if not text:
            return 0
        cleaned_text = _DISCORD_TOKEN_PATTERN.sub(" ", text)
        normalized_text = normalize_text(cleaned_text, ignore_accents=self.ignore_accents)
        return len(self._pattern.findall(normalized_text))
