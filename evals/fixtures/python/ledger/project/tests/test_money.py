import unittest

from ledger.money import format_cents, parse_amount


class ParseAmount(unittest.TestCase):
    def test_plain_and_grouped_amounts(self):
        self.assertEqual(parse_amount("12.30"), 1230)
        self.assertEqual(parse_amount("1,234.5"), 123450)

    def test_parentheses_make_an_amount_negative(self):
        self.assertEqual(parse_amount("(12.30)"), -1230)

    def test_three_decimals_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_amount("1.005")


class FormatCents(unittest.TestCase):
    def test_cents_are_printed_with_two_decimals(self):
        self.assertEqual(format_cents(123450), "1234.50")
        self.assertEqual(format_cents(-5), "-0.05")
