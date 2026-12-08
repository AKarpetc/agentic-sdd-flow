"""Hidden acceptance checks for LED-4; each test method is one check."""

import csv
import datetime
import os
import tempfile
import unittest

HEADER = "id,date,description,amount\n"


class LedgerAcceptance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def statement(self, rows):
        path = os.path.join(self.tmp.name, "statement.csv")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(HEADER + "".join(row + "\n" for row in rows))
        return path

    def transactions(self):
        from ledger.importer import Transaction
        day = datetime.date
        return [
            Transaction("T1", day(2026, 2, 1), "Salary", 300000),
            Transaction("T2", day(2026, 1, 5), "Rent", -90000),
            Transaction("T3", day(2026, 1, 3), "Salary", 250000),
            Transaction("T4", day(2026, 1, 20), "Groceries", -4550),
            Transaction("T5", day(2026, 4, 2), "Refund", 1999),
        ]

    def test_negative_amounts_with_a_minus_sign(self):
        from ledger.money import parse_amount
        self.assertEqual(parse_amount("-12.30"), -1230)
        self.assertEqual(parse_amount("-0.05"), -5)
        self.assertEqual(parse_amount("-1,000"), -100000)

    def test_parentheses_and_thousands_still_parse(self):
        from ledger.money import parse_amount
        self.assertEqual(parse_amount("(12.30)"), -1230)
        self.assertEqual(parse_amount("2,500.00"), 250000)

    def test_summary_has_one_row_per_month_sorted(self):
        from ledger.summary import summarize_by_month
        self.assertEqual([row.month for row in summarize_by_month(self.transactions())], ["2026-01", "2026-02", "2026-04"])

    def test_summary_income_expenses_net_and_count(self):
        from ledger.summary import MonthSummary, summarize_by_month
        january = summarize_by_month(self.transactions())[0]
        self.assertIsInstance(january, MonthSummary)
        self.assertEqual((january.income_cents, january.expenses_cents, january.net_cents, january.count),
                         (250000, 94550, 155450, 3))

    def test_summary_of_nothing_is_empty(self):
        from ledger.summary import summarize_by_month
        self.assertEqual(summarize_by_month([]), [])

    def test_imported_minus_amounts_reach_the_summary_as_expenses(self):
        from ledger.importer import load_transactions
        from ledger.summary import summarize_by_month
        path = self.statement(["T1,2026-03-01,Salary,1000.00", "T2,2026-03-02,Coffee,-3.40"])
        march = summarize_by_month(load_transactions(path))[0]
        self.assertEqual((march.income_cents, march.expenses_cents, march.net_cents), (100000, 340, 99660))

    def test_a_duplicate_id_is_rejected_with_its_line(self):
        from ledger.importer import load_transactions
        path = self.statement(["T1,2026-03-01,Salary,1000.00", "T2,2026-03-02,Coffee,(3.40)",
                               "T1,2026-03-03,Salary again,1000.00"])
        with self.assertRaises(ValueError) as raised:
            load_transactions(path)
        self.assertEqual(str(raised.exception), "line 4: duplicate id T1")

    def test_a_bad_amount_is_rejected_with_its_line(self):
        from ledger.importer import load_transactions
        path = self.statement(["T1,2026-03-01,Salary,1000.00", "T2,2026-03-02,Coffee,abc"])
        with self.assertRaises(ValueError) as raised:
            load_transactions(path)
        self.assertEqual(str(raised.exception), "line 3: bad amount 'abc'")

    def test_valid_rows_still_load_in_file_order(self):
        from ledger.importer import load_transactions
        path = self.statement(['T1,2026-03-01,Salary,"2,000.00"', "T2,2026-03-02,Rent,(900.00)"])
        loaded = load_transactions(path)
        self.assertEqual([(t.id, t.date, t.amount_cents) for t in loaded],
                         [("T1", datetime.date(2026, 3, 1), 200000), ("T2", datetime.date(2026, 3, 2), -90000)])

    def test_summary_csv_has_the_header_and_formatted_money(self):
        from ledger.summary import summarize_by_month, write_summary_csv
        path = os.path.join(self.tmp.name, "summary.csv")
        write_summary_csv(summarize_by_month(self.transactions()), path)
        with open(path, newline="", encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["month", "income", "expenses", "net", "count"])
        self.assertEqual(rows[1], ["2026-01", "2500.00", "945.50", "1554.50", "3"])
        self.assertEqual(rows[3], ["2026-04", "19.99", "0.00", "19.99", "1"])


if __name__ == "__main__":
    unittest.main()
