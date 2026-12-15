"""Stage 1 - Acquire: read the CSV (upload or file) and fetch exchange rates.

Input: CSV text or a file path. Output: raw row dicts with their line numbers.
External API: Frankfurter rates for every foreign currency found in the file.
"""
import csv_utils
from config import SUPPORTED_CURRENCIES
from errors import CSVImportError, CurrencyServiceError, PipelineError
from pipeline.base import PipelineStage
from services import currency


class AcquireStage(PipelineStage):
    name = "Acquire"
    description = "Read the CSV upload or file; fetch exchange rates from Frankfurter."

    def count_input(self, context, records_before):
        return context.records_read  # rows found in the file, not records already in memory

    def run(self, context):
        try:
            if context.text is None:
                context.text = csv_utils.read_text_file(context.path)
            parsed = csv_utils.read_csv_rows(context.text)
        except CSVImportError as exc:
            raise PipelineError(str(exc), stage=self.name) from exc

        context.records_read = parsed["total_rows"]
        for error in parsed["errors"]:
            self.reject(context, error["line"], error["message"])
        context.records = []
        for line, row in parsed["rows"]:
            row = dict(row)
            if "date" in row:
                row["date"] = csv_utils.normalize_excel_date(row["date"])
            context.records.append({"line": line, "raw": row})

        # Set comprehension: each foreign currency is fetched once, however many rows use it.
        needed = {(r["raw"].get("currency") or "").strip().upper() for r in context.records}
        needed = (needed & SUPPORTED_CURRENCIES) - {context.home_currency}
        provider = context.rate_provider or currency.get_provider()
        for code in sorted(needed):
            try:
                context.rates[code] = provider.get_rate(code, context.home_currency)
            except CurrencyServiceError as exc:
                context.rate_errors[code] = str(exc)

        message = f"Read {parsed['total_rows']} row(s) from {context.source}."
        if context.rates:
            message += f" Rates from {provider.name}: " + ", ".join(
                f"1 {code} = {info['rate']:.4f} PHP" for code, info in context.rates.items()) + "."
        if context.rate_errors:
            message += " No rate for: " + ", ".join(context.rate_errors) + "."
        return message
