"""Processing pipeline: every stage gets a positive, a negative and a boundary case,
plus the runner, the run log and the command-line entry point."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import date

import db
from config import DATA_RAW_DIR, SAMPLE_CSV_PATH
from errors import BudgetAppError, CurrencyServiceError, PipelineError, RowValidationError
from models import Expense, Income
from pipeline import Pipeline, PipelineContext, PipelineStage, run_import
from pipeline.acquire import AcquireStage
from pipeline.clean import CleanStage, fingerprint
from pipeline.process import ProcessStage
from pipeline.report import ReportStage
from pipeline.run import main as cli_main
from pipeline.store import StoreStage
from pipeline.validate import ValidateStage, validate_record
from services.currency import FixedRateProvider, RateProvider
from tests.helpers import DBTestCase, make_tx

HEADER = "date,type,category,amount,note,currency\n"


class FailingRates(RateProvider):
    name = "always down"

    def get_rates(self, base):
        raise CurrencyServiceError("Exchange rate unavailable: test outage.")


class StageTestCase(DBTestCase):
    def context(self, text=None, **kwargs):
        kwargs.setdefault("rate_provider", FixedRateProvider())
        kwargs.setdefault("report_dir", self.tmp)
        return PipelineContext(self.conn, self.user_id, "test.csv", text=text, **kwargs)

    def valid(self, **overrides):
        data = {"date": "2026-12-01", "type": "expense", "category": "Food", "amount": 100.0,
                "note": "Lunch", "currency": "PHP"}
        data.update(overrides)
        return {"line": 2, "data": data}


class AcquireTests(StageTestCase):
    def test_positive_reads_rows_and_fetches_rates_once(self):
        ctx = self.context(HEADER + "2026-12-01,expense,Food,10,a,USD\n2026-12-02,expense,Food,5,b,usd\n")
        result = AcquireStage().execute(ctx)
        self.assertEqual((result.status, result.records_in, result.records_out), ("done", 2, 2))
        self.assertEqual(list(ctx.rates), ["USD"])
        self.assertEqual(ctx.records[0]["line"], 2)

    def test_negative_missing_column_fails_stage(self):
        result = AcquireStage().execute(self.context("date,amount\n2026-12-01,5\n"))
        self.assertEqual(result.status, "failed")
        self.assertIn("Missing required column", result.message)

    def test_boundary_one_row_and_rate_outage(self):
        ctx = self.context(HEADER + "2026-12-01,expense,Food,10,a,EUR\n", rate_provider=FailingRates())
        result = AcquireStage().execute(ctx)
        self.assertEqual((result.status, result.records_out), ("done", 1))
        self.assertIn("EUR", ctx.rate_errors)

    def test_reads_file_from_disk(self):
        ctx = self.context(path=SAMPLE_CSV_PATH)
        AcquireStage().execute(ctx)
        self.assertGreaterEqual(ctx.records_read, 20)


class ValidateTests(StageTestCase):
    def raw(self, **overrides):
        row = {"date": "2026-12-01", "type": "expense", "category": "Food", "amount": "10", "note": "", "currency": ""}
        row.update(overrides)
        return {"line": 2, "raw": row}

    def test_positive(self):
        ctx = self.context()
        ctx.records = [self.raw()]
        ValidateStage().execute(ctx)
        self.assertEqual(ctx.records[0]["data"]["amount"], 10.0)
        self.assertEqual(ctx.records[0]["data"]["currency"], "PHP")

    def test_negative_rejects_with_reason(self):
        ctx = self.context()
        ctx.records = [self.raw(amount="-3"), self.raw(category="Crypto")]
        result = ValidateStage().execute(ctx)
        self.assertEqual((result.records_out, result.errors), (0, 2))
        self.assertIn("amount", ctx.rejected[0]["reason"])

    def test_boundary_dates(self):
        today = date(2026, 12, 6)
        self.assertEqual(validate_record(2, self.raw(date="2000-01-01")["raw"], today)["date"], "2000-01-01")
        self.assertEqual(validate_record(2, self.raw(date="2027-12-07")["raw"], today)["date"], "2027-12-07")
        for bad in ["1999-12-31", "2027-12-08"]:
            with self.subTest(bad=bad), self.assertRaises(RowValidationError) as caught:
                validate_record(9, self.raw(date=bad)["raw"], today)
            self.assertEqual(caught.exception.line, 9)
            self.assertIn("date", caught.exception.reasons)


class CleanTests(StageTestCase):
    def test_positive_keeps_unique_rows_and_fills_notes(self):
        ctx = self.context()
        ctx.records = [self.valid(note=""), self.valid(date="2026-12-02")]
        CleanStage().execute(ctx)
        self.assertEqual(len(ctx.records), 2)
        self.assertEqual(ctx.records[0]["data"]["note"], "Imported food")

    def test_negative_drops_duplicates_in_file_and_database(self):
        db.add_transaction(self.conn, self.user_id, make_tx(date="2026-12-01", amount=100, note="Lunch"))
        ctx = self.context()
        ctx.records = [self.valid(), self.valid(date="2026-12-02"), self.valid(date="2026-12-02")]
        result = CleanStage().execute(ctx)
        self.assertEqual((result.records_out, result.errors), (1, 2))
        reasons = [r["reason"] for r in ctx.rejected]
        self.assertTrue(any("already saved" in r for r in reasons) and any("earlier in the file" in r for r in reasons))

    def test_boundary_foreign_rows_compare_original_amount(self):
        stored = {"date": "2026-12-01", "type": "expense", "category": "Food", "amount": 640.8, "note": "Lunch",
                  "currency": "USD", "original_amount": 10.0}
        self.assertEqual(fingerprint(stored), fingerprint(self.valid(amount=10.0, currency="USD")["data"]))
        self.assertNotEqual(fingerprint(stored), fingerprint(self.valid(amount=10.01, currency="USD")["data"]))


class ProcessTests(StageTestCase):
    def test_positive_converts_and_builds_objects(self):
        ctx = self.context()
        ctx.rates = {"USD": {"rate": 64.08, "date": "x", "stale": False}}
        ctx.records = [self.valid(amount=10.0, currency="USD"),
                       self.valid(type="income", category="Salary/Allowance", amount=1000.0)]
        ProcessStage().execute(ctx)
        expense, income = ctx.records
        self.assertIsInstance(expense, Expense)
        self.assertIsInstance(income, Income)
        self.assertEqual((expense.amount, expense.original_amount), (640.8, 10.0))
        self.assertEqual(ctx.summary, {"income": 1000.0, "expense": 640.8, "net": 359.2, "converted": 1})

    def test_negative_missing_rate_rejects_row(self):
        ctx = self.context()
        ctx.rate_errors = {"EUR": "Exchange rate unavailable: test outage."}
        ctx.records = [self.valid(currency="EUR")]
        result = ProcessStage().execute(ctx)
        self.assertEqual((result.records_out, result.errors), (0, 1))
        self.assertIn("test outage", ctx.rejected[0]["reason"])

    def test_boundary_amount_too_small_after_conversion(self):
        ctx = self.context()
        ctx.rates = {"KRW": {"rate": 0.0486, "date": "x", "stale": False}}
        ctx.records = [self.valid(amount=0.01, currency="KRW")]
        ProcessStage().execute(ctx)
        self.assertEqual(len(ctx.records), 0)
        self.assertIn("greater than zero", ctx.rejected[0]["reason"])


class StoreAndReportTests(StageTestCase):
    def processed(self, *amounts):
        return [Expense("2026-12-01", "Food", amount, note=f"n{i}") for i, amount in enumerate(amounts)]

    def test_store_positive(self):
        ctx = self.context()
        ctx.records = self.processed(10, 20)
        StoreStage().execute(ctx)
        self.assertEqual(len(ctx.stored_ids), 2)
        self.assertEqual(db.count_transactions(self.conn, self.user_id), 2)

    def test_store_negative_rolls_back_everything(self):
        ctx = PipelineContext(self.conn, 999, "x.csv")  # user 999 does not exist -> foreign key error
        ctx.records = self.processed(10, 20)
        result = StoreStage().execute(ctx)
        self.assertEqual(result.status, "failed")
        self.assertIn("Nothing was saved", result.message)
        self.assertEqual(db.count_transactions(self.conn), 0)

    def test_store_boundary_nothing_to_save(self):
        result = StoreStage().execute(self.context())
        self.assertEqual((result.status, result.records_out), ("done", 0))

    def test_report_writes_json_file(self):
        ctx = self.context()
        ctx.records = self.processed(10)
        ReportStage().execute(ctx)
        written = [name for name in os.listdir(self.tmp) if name.endswith(".json")]
        self.assertEqual(len(written), 1)
        with open(os.path.join(self.tmp, written[0]), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["saved"], 1)

    def test_report_can_be_switched_off(self):
        ctx = self.context(write_report=False)
        self.assertIn("not requested", ReportStage().execute(ctx).message)
        self.assertIsNone(ctx.report_path)


class RunnerTests(StageTestCase):
    def test_full_run_on_sample_file(self):
        result = run_import(self.conn, self.user_id, "sample", path=SAMPLE_CSV_PATH,
                            rate_provider=FixedRateProvider(), report_dir=self.tmp)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["records_in"], result["records_out"])
        self.assertEqual([s["stage"] for s in result["stages"]],
                         ["Acquire", "Validate", "Clean", "Process", "Store", "Report"])
        run = db.get_pipeline_run(self.conn, result["id"])
        self.assertEqual(len(run["stages"]), 6)
        again = run_import(self.conn, self.user_id, "sample", path=SAMPLE_CSV_PATH,
                           rate_provider=FixedRateProvider(), write_report=False)
        self.assertEqual((again["records_out"], again["status"]), (0, "partial"))  # all duplicates

    def test_malformed_file_rejects_rows_with_line_numbers(self):
        result = run_import(self.conn, self.user_id, "bad", path=os.path.join(DATA_RAW_DIR, "malformed_transactions.csv"),
                            rate_provider=FixedRateProvider(), write_report=False)
        self.assertEqual((result["status"], result["records_out"]), ("partial", 2))
        lines = [r["line"] for r in result["rejects"]]
        self.assertEqual(lines, sorted(lines))
        self.assertEqual(len(db.get_pipeline_run(self.conn, result["id"])["rejects"]), result["rejected"])

    def test_failed_stage_skips_the_rest(self):
        result = run_import(self.conn, self.user_id, "empty", text="", write_report=False)
        self.assertEqual(result["status"], "failed")
        self.assertEqual([s["status"] for s in result["stages"]], ["failed"] + ["skipped"] * 5)

    def test_stage_base_class_and_custom_exceptions(self):
        with self.assertRaises(NotImplementedError):
            PipelineStage().run(self.context())
        error = PipelineError("boom", stage="Store")
        self.assertIsInstance(error, BudgetAppError)
        self.assertEqual(error.stage, "Store")
        self.assertEqual(str(RowValidationError(3, {"amount": "bad"})), "Line 3: amount: bad")

    def test_custom_stage_list(self):
        class Upper(PipelineStage):
            name = "Upper"

            def run(self, context):
                context.records = [r.upper() for r in context.records]
                return "shouted"

        ctx = self.context()
        ctx.records = ["a", "b"]
        result = Pipeline([Upper()]).run(ctx, save_log=False)
        self.assertEqual((ctx.records, result["stages"][0]["message"], result["id"]), (["A", "B"], "shouted", None))


class CommandLineTests(StageTestCase):
    def test_cli_runs_for_existing_user(self):
        self.conn.commit()
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli_main(["--db", self.db_path, "--user", "alice", "--offline", "--no-report"])
        self.assertEqual(code, 0)
        self.assertIn("SUCCESS", out.getvalue())

    def test_cli_unknown_user(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli_main(["--db", self.db_path, "--user", "nobody", "--offline"])
        self.assertEqual(code, 1)
        self.assertIn("No user called", out.getvalue())


if __name__ == "__main__":
    unittest.main()
