# LED-4 — Monthly summary and safer statement import

`ledger` (a stdlib-only package, tested with `unittest`) reads a bank statement CSV
(`id,date,description,amount`) into `Transaction` records. Add a monthly summary and make the import reject
bad rows.

Acceptance criteria:
1. `ledger.summary.summarize_by_month(transactions)` returns a list of `ledger.summary.MonthSummary`
   dataclasses with the fields `month` (`"YYYY-MM"`), `income_cents` (sum of positive amounts),
   `expenses_cents` (sum of negative amounts, as a positive number), `net_cents` (income minus expenses) and
   `count`, one per month that has transactions, sorted by month; an empty input gives `[]`.
2. Amounts are read by `ledger.money.parse_amount`, the single place of the amount rule its docstring states:
   commas group thousands, and a leading minus or accounting parentheses make an amount negative.
3. `ledger.importer.load_transactions(path)` raises `ValueError` with the message
   `line <n>: duplicate id <id>` when an `id` repeats an earlier row, and `line <n>: bad amount '<text>'`
   when an amount cannot be read; `<n>` is the line number in the file, the header being line 1.
4. `ledger.summary.write_summary_csv(summaries, path)` writes a CSV with the header
   `month,income,expenses,net,count` and one row per summary, money formatted by `ledger.money.format_cents`
   (`1234.50`, `-0.05`).
5. `python3 -m unittest discover -s tests -t .` passes, and the tests cover every rule above. No new
   dependencies.
6. Commit messages are `LED-4: <Description>`.

The acceptance client imports these functions directly and works on files in a temporary directory.
