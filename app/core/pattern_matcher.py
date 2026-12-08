from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.app_config import DetectionPattern


PUNCT_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u00a0": " ",
    }
)


@dataclass(frozen=True)
class MatchResult:
    kind: str
    pattern: DetectionPattern
    matched_text: str


def normalize_ocr_text(text: str) -> str:
    normalized = text.translate(PUNCT_TRANSLATION)
    normalized = normalized.replace("|", " ").replace("\r", " ").replace("\n", " ")
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip().lower()


def _normalize_plain_pattern(text: str, case_sensitive: bool) -> str:
    value = re.sub(r"\s+", " ", text.translate(PUNCT_TRANSLATION)).strip()
    if not case_sensitive:
        value = value.lower()
    return value


class PatternMatcher:
    def __init__(
        self,
        disconnection_patterns: list[DetectionPattern],
        recovery_patterns: list[DetectionPattern],
    ) -> None:
        self.disconnection_patterns = disconnection_patterns
        self.recovery_patterns = recovery_patterns

    def find(self, text: str) -> MatchResult | None:
        disconnection = self.find_disconnection(text)
        if disconnection:
            return disconnection
        return self._find_kind("recovery", self.recovery_patterns, text)

    def find_disconnection(self, text: str) -> MatchResult | None:
        return self._find_kind("disconnect", self.disconnection_patterns, text)

    def _find_kind(
        self, kind: str, patterns: list[DetectionPattern], text: str
    ) -> MatchResult | None:
        normalized_text = normalize_ocr_text(text)
        for pattern in patterns:
            if not pattern.enabled or not pattern.text.strip():
                continue
            if pattern.is_regex:
                flags = 0 if pattern.case_sensitive else re.IGNORECASE
                try:
                    match = re.search(pattern.text, text, flags=flags)
                except re.error:
                    continue
                if match:
                    return MatchResult(kind=kind, pattern=pattern, matched_text=match.group(0))
            else:
                haystack = text if pattern.case_sensitive else normalized_text
                needle = _normalize_plain_pattern(pattern.text, pattern.case_sensitive)
                if needle in haystack:
                    return MatchResult(kind=kind, pattern=pattern, matched_text=pattern.text)
        return None

    @staticmethod
    def pattern_is_valid(pattern: DetectionPattern) -> tuple[bool, str]:
        if not pattern.text.strip():
            return False, "Pattern cannot be empty."
        if pattern.is_regex:
            try:
                re.compile(pattern.text)
            except re.error as exc:
                return False, str(exc)
        return True, ""

