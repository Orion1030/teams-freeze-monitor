import unittest

from app.core.pattern_matcher import PatternMatcher, normalize_ocr_text
from app.models.app_config import DetectionPattern


class PatternMatcherTests(unittest.TestCase):
    def test_normalizes_case_spacing_and_punctuation(self):
        text = "You're\u00a0experiencing\nnetwork   issues\u2026"
        self.assertEqual(normalize_ocr_text(text), "you're experiencing network issues...")

    def test_plain_text_match_is_case_insensitive(self):
        matcher = PatternMatcher([DetectionPattern("Connection lost")], [])
        result = matcher.find_disconnection("teams says CONNECTION LOST")
        self.assertIsNotNone(result)
        self.assertEqual(result.pattern.text, "Connection lost")

    def test_regex_match(self):
        matcher = PatternMatcher([DetectionPattern(r"trying\s+to\s+reconnect", is_regex=True)], [])
        result = matcher.find_disconnection("Trying   to reconnect")
        self.assertIsNotNone(result)

    def test_disabled_pattern_is_ignored(self):
        matcher = PatternMatcher([DetectionPattern("Connection lost", enabled=False)], [])
        self.assertIsNone(matcher.find_disconnection("Connection lost"))

    def test_invalid_regex_does_not_crash(self):
        matcher = PatternMatcher([DetectionPattern("[", is_regex=True)], [])
        self.assertIsNone(matcher.find_disconnection("anything"))


if __name__ == "__main__":
    unittest.main()

