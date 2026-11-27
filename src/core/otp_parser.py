"""
core/otp_parser.py — Local, deterministic + heuristic OTP extraction engine
=============================================================================
Supports 4–8 digit numeric codes and common alphanumeric formats.
Applies multiple false-positive filters to discard:
  - Calendar dates (20/11/2024, 2024-11-20)
  - Years (1900–2099)
  - Phone numbers (10+ digit sequences)
  - Long order/tracking IDs
  - Prices and quantities with surrounding context

The parser is 100% local — no data leaves the machine.
"""

from __future__ import annotations
import re
import logging
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class OTPResult:
    """Represents a detected OTP code with metadata."""
    code: str
    confidence: float          # 0.0 – 1.0
    source_phrase: str = ""    # Surrounding text snippet for debugging
    is_alphanumeric: bool = False
    expiry_hint_seconds: Optional[int] = None  # From "expires in X minutes"


# ---------------------------------------------------------------------------
# HTML stripping helper
# ---------------------------------------------------------------------------

class _HTMLStripper(HTMLParser):
    def __init__(self):
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_text(self) -> str:
        return " ".join(self._parts)


def _strip_html(html: str) -> str:
    """Convert HTML email body to plain text."""
    stripper = _HTMLStripper()
    try:
        stripper.feed(html)
        return stripper.get_text()
    except Exception:
        # Fallback: brute-force tag removal
        return re.sub(r'<[^>]+>', ' ', html)


# ---------------------------------------------------------------------------
# OTP trigger phrases (localised to English)
# ---------------------------------------------------------------------------

_TRIGGER_PHRASES = [
    r'otp',
    r'one[- ]time[- ](?:password|passcode|code|pin)',
    r'one\s+time\s+(?:password|passcode|code|pin)',
    r'verification[- \s]code',
    r'verify(?:ing|ication)?[- \s]code',
    r'security[- \s]code',
    r'(?:your|the)[- \s]code(?:[- \s]is)?',
    r'login[- \s]code',
    r'sign[- \s]in[- \s]code',
    r'authentication[- \s]code',
    r'access[- \s]code',
    r'confirmation[- \s]code',
    r'(?:use|enter|provide)[- \s](?:this[- \s])?code',
    r'token',
    r'passcode',
    r'2fa',
    r'two[- \s]factor',
    r'password\s+is',
    r'code\s+is',
    r'your\s+(?:otp|code|password)',
]

_TRIGGER_RE = re.compile(
    r'(?:' + '|'.join(_TRIGGER_PHRASES) + r')',
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# OTP candidate patterns
# ---------------------------------------------------------------------------

# Primary: digit-only 4–8 characters surrounded by non-digit boundaries
_DIGIT_OTP_RE = re.compile(r'(?<!\d)(\d{4,8})(?!\d)')

# Secondary: alphanumeric codes (letters + digits, 4–8 chars)
_ALPHANUM_OTP_RE = re.compile(r'(?<![A-Za-z0-9])([A-Z0-9]{4,8})(?![A-Za-z0-9])')

# ---------------------------------------------------------------------------
# False-positive rejection patterns
# ---------------------------------------------------------------------------

# Full date patterns: 2024-11-20, 20/11/2024, Nov 20 2024, 20241120 (compact ISO)
_DATE_RE = re.compile(
    r'\b(?:\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}|\d{4}[/\-\.]\d{1,2}[/\-\.]\d{1,2}|(?:19|20)\d{6})\b'
)

# 4-digit years 1900–2099
_YEAR_RE = re.compile(r'\b(?:19|20)\d{2}\b')

# Phone-like: 10+ consecutive digits
_PHONE_RE = re.compile(r'\b\d{10,}\b')

# Price/currency context: $, €, £, ¥ before or after the number
_PRICE_RE = re.compile(r'[\$€£¥]\s*\d+|\d+\s*[\$€£¥]')

# Expiry hint extractor: "expires in X minutes/seconds", "valid for X minutes"
_EXPIRY_RE = re.compile(
    r'(?:valid\s+for|expires?\s+in|expiry\s+in|expiring\s+in)[^\d]{0,20}(\d{1,3})\s*(?:min(?:ute)?s?|seconds?|sec)',
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Context window for scoring
# ---------------------------------------------------------------------------

_CONTEXT_WINDOW = 120  # characters around the candidate to examine


class OTPParser:
    """
    Extracts OTP codes from raw email text.

    Thread-safe: all methods are stateless and can be called from any thread.
    """

    def extract(self, subject: str, body_html: str = "", body_plain: str = "") -> Optional[OTPResult]:
        """
        Main entry point. Returns the best OTP candidate or None.

        Args:
            subject:    Email subject line.
            body_html:  HTML version of the email body (preferred).
            body_plain: Plain-text version of the email body (fallback).
        """
        # Build a single text corpus to search
        # Priority: body_plain > strip(body_html) > ""
        if body_plain:
            plain_body = body_plain
        elif body_html:
            plain_body = _strip_html(body_html)
        else:
            plain_body = ""
        full_text = f"{subject}\n{plain_body}"

        candidates = self._find_candidates(full_text)
        if not candidates:
            logger.debug("OTP parser: no candidates found")
            return None

        # Sort by confidence descending, return the best
        candidates.sort(key=lambda r: r.confidence, reverse=True)
        best = candidates[0]
        logger.info(
            "OTP detected — confidence=%.2f, length=%d",
            best.confidence, len(best.code)
        )
        return best

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _find_candidates(self, text: str) -> list[OTPResult]:
        """Find all OTP candidates in text and score each one."""
        results: list[OTPResult] = []

        # Remove known false-positive regions before searching
        cleaned = self._pre_clean(text)

        # Global trigger check: if no trigger phrase anywhere in the full text,
        # apply a strong global penalty to ALL candidates.
        global_trigger_present = bool(_TRIGGER_RE.search(text))

        # --- Numeric candidates ---
        for match in _DIGIT_OTP_RE.finditer(cleaned):
            code = match.group(1)
            context = self._extract_context(cleaned, match.start(), match.end())
            confidence = self._score_candidate(code, context, is_alpha=False)
            # If no OTP trigger phrase exists anywhere in the full text,
            # halve confidence — this number is likely an order/reference ID
            if not global_trigger_present:
                confidence *= 0.5
            if confidence > 0.0:
                results.append(OTPResult(
                    code=code,
                    confidence=confidence,
                    source_phrase=context,
                    is_alphanumeric=False,
                    expiry_hint_seconds=self._extract_expiry(text),
                ))

        # --- Alphanumeric candidates (only if trigger phrase present) ---
        if _TRIGGER_RE.search(text):
            for match in _ALPHANUM_OTP_RE.finditer(cleaned):
                code = match.group(1)
                if code.isdigit():
                    continue  # Already handled above
                context = self._extract_context(cleaned, match.start(), match.end())
                confidence = self._score_candidate(code, context, is_alpha=True)
                if confidence > 0.1:
                    results.append(OTPResult(
                        code=code,
                        confidence=confidence,
                        source_phrase=context,
                        is_alphanumeric=True,
                        expiry_hint_seconds=self._extract_expiry(text),
                    ))

        return results

    def _pre_clean(self, text: str) -> str:
        """Remove known false-positive sequences before candidate search."""
        # Remove full dates
        text = _DATE_RE.sub(" ", text)
        # Remove years
        text = _YEAR_RE.sub(" ", text)
        # Remove long phone-like sequences
        text = _PHONE_RE.sub(" ", text)
        # Remove price/currency contexts
        text = _PRICE_RE.sub(" ", text)
        return text

    def _score_candidate(self, code: str, context: str, is_alpha: bool) -> float:
        """
        Assign a confidence score 0.0–1.0 to a candidate.
        Higher = more likely to be a real OTP.
        """
        score = 0.0

        # Base score from length preference (6-digit is most common)
        length_scores = {4: 0.5, 5: 0.55, 6: 0.70, 7: 0.60, 8: 0.55}
        score += length_scores.get(len(code), 0.4)

        # Strong boost: trigger phrase in nearby context
        if _TRIGGER_RE.search(context):
            score += 0.35

        # Moderate boost: code appears in a prominent position (early in text)
        # (Already factored in by context extraction ordering)

        # Penalty: code looks like a year (already cleaned, but sanity check)
        if _YEAR_RE.fullmatch(code):
            return 0.0

        # Penalty: all same digit (e.g., 111111) — unlikely real OTP
        if len(set(code)) == 1:
            score -= 0.3

        # Penalty: sequential digits (123456, 654321) — common false trigger
        digits = "0123456789"
        if code in digits or code[::-1] in digits:
            score -= 0.4

        # Alphanumeric codes need a trigger phrase nearby to avoid FP
        if is_alpha and not _TRIGGER_RE.search(context):
            return 0.0

        return max(0.0, min(1.0, score))

    def _extract_context(self, text: str, start: int, end: int) -> str:
        """Return up to _CONTEXT_WINDOW characters around the match."""
        ctx_start = max(0, start - _CONTEXT_WINDOW // 2)
        ctx_end = min(len(text), end + _CONTEXT_WINDOW // 2)
        return text[ctx_start:ctx_end]

    def _extract_expiry(self, text: str) -> Optional[int]:
        """Extract an expiry hint (seconds) from the email body if present."""
        match = _EXPIRY_RE.search(text)
        if match:
            value = int(match.group(1))
            unit = match.group(0).lower()
            if "min" in unit:
                return value * 60
            return value  # seconds
        return None
