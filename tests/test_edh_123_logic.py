import datetime as dt
import unittest

from src.features.edh_123_customer_contract.logic import is_active


class IsActiveTest(unittest.TestCase):
    def test_open_ended_contract(self):
        self.assertTrue(is_active(dt.date(2026, 1, 1), None, dt.date(2026, 6, 1)))

    def test_before_start(self):
        self.assertFalse(is_active(dt.date(2026, 1, 1), None, dt.date(2025, 12, 31)))

    def test_end_date_inclusive(self):
        self.assertTrue(is_active(dt.date(2026, 1, 1), dt.date(2026, 3, 31), dt.date(2026, 3, 31)))
        self.assertFalse(is_active(dt.date(2026, 1, 1), dt.date(2026, 3, 31), dt.date(2026, 4, 1)))


if __name__ == "__main__":
    unittest.main()
