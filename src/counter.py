"""Pure word-matching and occurrence counting logic."""

from __future__ import annotations

from collections.abc import Sequence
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
    """Counts occurrences of one or more target words anywhere in text, even inside other words."""

    def __init__(
        self,
        target_words: str | Sequence[str],
        ignore_accents: bool = True,
    ) -> None:
        raw_items = (
            [part.strip() for part in target_words.split(",")]
            if isinstance(target_words, str)
            else [part.strip() for part in target_words]
        )
        cleaned_words = [word for word in raw_items if word]
        if not cleaned_words:
            raise ValueError("La palabra objetivo (TARGET_WORD) no puede estar vacía.")

        self.ignore_accents = ignore_accents
        seen_normalized: set[str] = set()
        unique_raw: list[str] = []
        unique_normalized: list[str] = []

        for word in cleaned_words:
            norm = normalize_text(word, ignore_accents=ignore_accents)
            if norm not in seen_normalized:
                seen_normalized.add(norm)
                unique_raw.append(word)
                unique_normalized.append(norm)

        self.raw_words: tuple[str, ...] = tuple(unique_raw)
        self.normalized_words: tuple[str, ...] = tuple(unique_normalized)
        self.raw_word: str = ", ".join(unique_raw)
        # Keep the primary word as the storage key so existing single-word DB rows remain intact.
        self.normalized_word: str = unique_normalized[0]

        # Match longer phrases before shorter substrings when multiple variants exist.
        ordered_for_regex = sorted(unique_normalized, key=len, reverse=True)
        alternatives = "|".join(re.escape(word) for word in ordered_for_regex)
        # No word boundaries: the target word must also match when glued to other
        # text (e.g. "chamba" inside "michamba" or "chamba123").
        self._pattern = re.compile(
            rf"(?:{alternatives})",
            re.UNICODE,
        )

    def count_occurrences(self, text: str) -> int:
        """Return how many times any target word appears in `text`, even inside other words."""
        if not text:
            return 0
        cleaned_text = _DISCORD_TOKEN_PATTERN.sub(" ", text)
        normalized_text = normalize_text(cleaned_text, ignore_accents=self.ignore_accents)
        return len(self._pattern.findall(normalized_text))


def crossed_milestone(previous_total: int, new_total: int, step: int) -> int | None:
    """Return the milestone multiple of `step` crossed between `previous_total` and `new_total`."""
    if step <= 0 or new_total <= previous_total or new_total < step:
        return None
    prev_bucket = previous_total // step
    new_bucket = new_total // step
    if new_bucket > prev_bucket:
        return new_bucket * step
    return None
