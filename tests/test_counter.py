"""Unit tests for `src.counter`."""

import unittest

from src.counter import WordCounter


class WordCounterTests(unittest.TestCase):
    def test_counts_exact_whole_word_case_insensitive(self) -> None:
        counter = WordCounter("chamba")
        self.assertEqual(counter.count_occurrences("hora de chamba, CHAMBA y Chamba!"), 3)

    def test_does_not_match_substrings(self) -> None:
        counter = WordCounter("sol")
        self.assertEqual(counter.count_occurrences("soldado resolviendo parasol"), 0)
        self.assertEqual(counter.count_occurrences("¡sol! (sol) sol."), 3)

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


if __name__ == "__main__":
    unittest.main()
