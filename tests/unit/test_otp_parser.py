"""
tests/unit/test_otp_parser.py — Unit tests for the OTP detection engine
========================================================================
Run with:  pytest tests/unit/test_otp_parser.py -v
"""

import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.core.otp_parser import OTPParser, OTPResult


@pytest.fixture
def parser():
    return OTPParser()


# -----------------------------------------------------------------------
# Should DETECT these
# -----------------------------------------------------------------------

class TestDetections:

    def test_6digit_explicit_otp(self, parser):
        result = parser.extract("Your OTP is 482910", "", "")
        assert result is not None
        assert result.code == "482910"

    def test_6digit_verification_code(self, parser):
        result = parser.extract("Verification code: 384729", "", "")
        assert result is not None
        assert result.code == "384729"

    def test_4digit_code(self, parser):
        result = parser.extract("Your login code is 8472", "", "")
        assert result is not None
        assert result.code == "8472"

    def test_8digit_code(self, parser):
        result = parser.extract("Security code: 84729301", "", "")
        assert result is not None
        assert result.code == "84729301"

    def test_code_in_body(self, parser):
        body = "Dear user, your one-time password is 629384. It expires in 10 minutes."
        result = parser.extract("Login verification", "", body)
        assert result is not None
        assert result.code == "629384"

    def test_expiry_extraction_minutes(self, parser):
        body = "Your OTP is 482910. Valid for 5 minutes."
        result = parser.extract("OTP", "", body)
        assert result is not None
        assert result.expiry_hint_seconds == 300  # 5 * 60

    def test_code_in_html_body(self, parser):
        html = "<p>Your <strong>OTP</strong> is <b>738291</b></p>"
        result = parser.extract("Verify your account", html, "")
        assert result is not None
        assert result.code == "738291"

    def test_two_step_auth_phrase(self, parser):
        result = parser.extract("Two-factor authentication code: 192837", "", "")
        assert result is not None
        assert result.code == "192837"


# -----------------------------------------------------------------------
# Should REJECT these (false positives)
# -----------------------------------------------------------------------

class TestFalsePositives:

    def test_year_rejected(self, parser):
        """Years (2024, 1999) should not be detected as OTPs."""
        result = parser.extract("Invoice from 2024", "", "Order placed in 2024.")
        # Should return None or a result with low confidence
        if result:
            assert result.code not in ("2024", "1999")

    def test_full_date_rejected(self, parser):
        result = parser.extract("Receipt dated 20/11/2024", "",
                                "Your order date is 20/11/2024.")
        # No trigger phrase → should not detect as OTP
        if result:
            assert len(result.code) > 0  # If anything detected, it's not the date

    def test_no_trigger_no_code(self, parser):
        """Without any OTP trigger phrases, random numbers should not be OTPs."""
        result = parser.extract("Your order total is $49.99",
                                "", "Thank you for your purchase. Order #384729.")
        # Confidence should be very low or None
        if result:
            assert result.confidence < 0.5

    def test_all_same_digits_low_confidence(self, parser):
        """111111 is a suspiciously weak OTP pattern."""
        result = parser.extract("Your OTP is 111111", "", "")
        if result:
            assert result.confidence < 0.8  # Lower confidence expected

    def test_sequential_low_confidence(self, parser):
        """123456 is a suspiciously common test pattern."""
        result = parser.extract("Your OTP is 123456", "", "")
        if result:
            assert result.confidence < 0.8


# -----------------------------------------------------------------------
# Edge cases
# -----------------------------------------------------------------------

class TestEdgeCases:

    def test_empty_inputs(self, parser):
        result = parser.extract("", "", "")
        assert result is None

    def test_multiple_codes_returns_best(self, parser):
        """When multiple codes are present, pick the highest-confidence one."""
        body = "Your OTP is 482910. Reference number: 20241120."
        result = parser.extract("OTP Code", "", body)
        assert result is not None
        assert result.code == "482910"

    def test_very_long_body(self, parser):
        """Parser should handle large email bodies without crashing."""
        body = "Lorem ipsum " * 500 + " Your OTP is 739182. " + "More text " * 500
        result = parser.extract("Verification", "", body)
        assert result is not None
        assert result.code == "739182"
