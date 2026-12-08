import datetime
import os
import tempfile
import unittest

from ledger.importer import Transaction, load_transactions


class LoadTransactions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_rows_become_transactions_in_file_order(self):
        path = os.path.join(self.tmp.name, "statement.csv")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("id,date,description,amount\nT1,2026-01-03,Salary,\"2,500.00\"\nT2,2026-01-04,Rent,(900.00)\n")
        self.assertEqual(load_transactions(path), [
            Transaction("T1", datetime.date(2026, 1, 3), "Salary", 250000),
            Transaction("T2", datetime.date(2026, 1, 4), "Rent", -90000),
        ])
