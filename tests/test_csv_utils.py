"""CSV export and reading, including malformed files."""
import csv
import io
import os
import unittest

import csv_utils
import db
from errors import CSVImportError
from tests.helpers import DBTestCase, make_tx

GOOD_CSV = (
    "date,type,category,amount,note\n"
    "2026-12-01,income,Salary/Allowance,8000,Allowance\n"
    "2026-12-02,expense,Food,145.50,Lunch\n"
)


class ExportTests(DBTestCase):
    def test_export_roundtrip_escapes_commas_and_quotes(self):
        db.add_transaction(self.conn, self.user_id, make_tx(note='Comma, and "quotes"'))
        text = csv_utils.transactions_to_csv_string(db.list_transactions(self.conn, self.user_id))
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(rows[0]["note"], 'Comma, and "quotes"')
        self.assertEqual(rows[0]["amount"], "150.00")
        self.assertEqual(list(rows[0]), ["date", "type", "category", "amount", "note", "currency"])

    def test_write_and_read_file(self):
        db.add_transaction(self.conn, self.user_id, make_tx())
        db.add_transaction(self.conn, self.user_id, make_tx(type="income", category="Salary/Allowance", amount=9000))
        path = os.path.join(self.tmp, "export.csv")
        self.assertEqual(csv_utils.write_transactions_csv(db.list_transactions(self.conn, self.user_id), path), 2)
        parsed = csv_utils.read_csv_rows(csv_utils.read_text_file(path))
        self.assertEqual((len(parsed["rows"]), parsed["errors"]), (2, []))

    def test_write_to_bad_folder_raises(self):
        with self.assertRaises(CSVImportError):
            csv_utils.write_transactions_csv([], os.path.join(self.tmp, "missing", "x.csv"))

    def test_normalize_excel_date_and_excel_export(self):
        self.assertEqual(csv_utils.normalize_excel_date("12/1/2026"), "2026-12-01")
        self.assertEqual(csv_utils.normalize_excel_date('="12/05/26"'), "2026-12-05")
        self.assertEqual(csv_utils.normalize_excel_date("2026/12/05"), "2026-12-05")
        self.assertEqual(csv_utils.normalize_excel_date("08-Dec-2026"), "2026-12-08")
        self.assertEqual(csv_utils.normalize_excel_date("25/12/2026"), "2026-12-25")
        self.assertEqual(csv_utils.normalize_excel_date("2026-13-40"), "2026-13-40")

        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-12-05", note="Excel test"))
        excel_csv = csv_utils.transactions_to_csv_string(db.list_transactions(self.conn, self.user_id), excel=True)
        self.assertTrue(excel_csv.startswith("\ufeffdate,type,category,amount,note,currency"))
        self.assertIn('"=""12/05/26""",expense,Food,150.00,Excel test,PHP', excel_csv)
        parsed = csv_utils.read_csv_rows(csv_utils.decode_upload(excel_csv.encode("utf-8")))
        self.assertEqual(csv_utils.normalize_excel_date(parsed["rows"][0][1]["date"]), "2026-12-05")


class ReadTests(unittest.TestCase):
    def test_read_missing_file_raises(self):
        with self.assertRaisesRegex(CSVImportError, "not found"):
            csv_utils.read_text_file("does/not/exist.csv")

    def test_bom_and_messy_headers(self):
        text = csv_utils.decode_upload("﻿ Date ,TYPE,Category,Amount\n2026-12-01,expense,food,10\n".encode("utf-8"))
        parsed = csv_utils.read_csv_rows(text)
        self.assertEqual(parsed["rows"], [(2, {"date": "2026-12-01", "type": "expense", "category": "food",
                                               "amount": "10"})])

    def test_structural_errors_reported_with_line_numbers(self):
        parsed = csv_utils.read_csv_rows(GOOD_CSV + "2026-12-06,expense,Food,10,note,EXTRA\n2026-12-07,expense\n")
        self.assertEqual(parsed["total_rows"], 4)
        self.assertEqual(len(parsed["rows"]), 2)
        self.assertEqual([(e["line"], e["message"]) for e in parsed["errors"]],
                         [(4, "Too many values in this row."), (5, "Row is missing values.")])

    def test_malformed_files_raise(self):
        cases = [("", "empty"), ("   \n", "empty"),
                 ("date,type,amount\n2026-12-01,expense,5\n", "Missing required column.*category"),
                 ("foo,bar\n1,2\n", "Missing required column"),
                 ("date,type,category,amount\n", "no data rows")]
        for text, pattern in cases:
            with self.subTest(text=text), self.assertRaisesRegex(CSVImportError, pattern):
                csv_utils.read_csv_rows(text)

    def test_decode_rejects_binary_and_empty(self):
        with self.assertRaises(CSVImportError):
            csv_utils.decode_upload(b"")
        with self.assertRaisesRegex(CSVImportError, "UTF-8"):
            csv_utils.decode_upload(b"\xff\xfe\x00\x81binary")


if __name__ == "__main__":
    unittest.main()
