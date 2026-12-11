"""Unit tests for `src.counter`."""

import unittest

from src.counter import WordCounter, crossed_milestone


class WordCounterTests(unittest.TestCase):
    def test_counts_exact_whole_word_case_insensitive(self) -> None:
        counter = WordCounter("chamba")
        self.assertEqual(counter.count_occurrences("hora de chamba, CHAMBA y Chamba!"), 3)

    def test_counts_word_glued_to_other_text(self) -> None:
        counter = WordCounter("chamba")
        self.assertEqual(counter.count_occurrences("vamos a michamba"), 1)
        self.assertEqual(counter.count_occurrences("chamba123"), 1)
        self.assertEqual(counter.count_occurrences("chambachamba"), 2)

    def test_counts_word_with_punctuation(self) -> None:
        counter = WordCounter("sol")
        self.assertEqual(counter.count_occurrences("¡sol! (sol) sol."), 3)

    def test_short_word_matches_inside_longer_words(self) -> None:
        counter = WordCounter("sol")
        self.assertEqual(counter.count_occurrences("soldado consola"), 2)

    def test_ignores_accents_by_default(self) -> None:
        counter = WordCounter("café")
        self.assertEqual(counter.count_occurrences("quiero cafe y un CAFÉ"), 2)

    def test_respects_accents_when_disabled(self) -> None:
        counter = WordCounter("café", ignore_accents=False)
        self.assertEqual(counter.count_occurrences("quiero cafe y un CAFÉ"), 1)

    def test_ignores_custom_emojis_and_mentions(self) -> None:
        counter = WordCounter("fuego")
        self.assertEqual(counter.count_occurrences("<:fuego:123456> <@98765> fuego"), 1)

    def test_rejects_empty_target_word(self) -> None:
        with self.assertRaises(ValueError):
            WordCounter("   ")

    def test_counts_multiple_target_words_and_deduplicates(self) -> None:
        counter = WordCounter("chamba, chambear, CHAMBA, chamba loca")
        self.assertEqual(counter.raw_words, ("chamba", "chambear", "chamba loca"))
        self.assertEqual(counter.normalized_word, "chamba")
        self.assertEqual(
            counter.count_occurrences("toca chamba, luego chambear y chamba loca!"),
            3,
        )

    def test_crossed_milestone_every_hundred(self) -> None:
        self.assertIsNone(crossed_milestone(98, 99, 100))
        self.assertEqual(crossed_milestone(99, 100, 100), 100)
        self.assertIsNone(crossed_milestone(100, 101, 100))
        self.assertEqual(crossed_milestone(1099, 1100, 100), 1100)
        self.assertEqual(crossed_milestone(1198, 1201, 100), 1200)
        self.assertIsNone(crossed_milestone(99, 100, 0))


if __name__ == "__main__":
    unittest.main()
