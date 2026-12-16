"""Tests for the pairing security state machine and code normalization."""

import importlib.util
from pathlib import Path
import unittest

path = (
    Path(__file__).resolve().parents[1]
    / "custom_components/home_control_center/security.py"
)
spec = importlib.util.spec_from_file_location("bridge_security", path)
security = importlib.util.module_from_spec(spec)
spec.loader.exec_module(security)


class PairingTests(unittest.TestCase):
    """Verify pairing code format, single-use semantics, TTL expiry, and rate limiting."""

    def setUp(self) -> None:
        self.now = 1000.0
        self.pairing = security.Pairing(lambda: self.now)

    def test_code_format_and_normalization(self) -> None:
        code = self.pairing.issue()
        self.assertEqual(len(code), 9)
        self.assertEqual(code[4], "-")
        # Lowercase without hyphen should be accepted.
        session = self.pairing.exchange(code.replace("-", "").lower())
        self.assertIsNotNone(session)
        self.assertTrue(self.pairing.valid_session(session))

    def test_single_use_and_session(self) -> None:
        code = self.pairing.issue()
        session = self.pairing.exchange(code)
        self.assertTrue(self.pairing.valid_session(session))
        self.assertIsNone(self.pairing.exchange(code))
        self.pairing.consume(session)
        self.assertFalse(self.pairing.valid_session(session))

    def test_expiry_and_reissue(self) -> None:
        code = self.pairing.issue()
        self.now += 300.0
        self.assertIsNone(self.pairing.exchange(code))
        session = self.pairing.exchange(self.pairing.issue())
        self.assertIsNotNone(session)
        self.pairing.issue()
        self.assertFalse(self.pairing.valid_session(session))

    def test_global_throttle(self) -> None:
        code = self.pairing.issue()
        for _ in range(20):
            self.assertIsNone(self.pairing.exchange("AAAA-AAAA"))
        self.assertIsNone(self.pairing.exchange(code))
        self.now += 60.0
        self.assertIsNotNone(self.pairing.exchange(code))


if __name__ == "__main__":
    unittest.main()
