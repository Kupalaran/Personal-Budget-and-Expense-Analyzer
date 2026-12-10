"""Base classes shared by every pipeline stage.

Syllabus topics: CLASSES, CONSTRUCTORS, INSTANCE VARIABLES, INHERITANCE,
POLYMORPHISM, EXCEPTIONS (try/except/else/finally)
``PipelineStage.execute()`` is a template method: it times the stage, counts
records in and out and turns a ``PipelineError`` into a "failed" result.
Subclasses only write ``run()``.
"""
import time

from config import HOME_CURRENCY
from errors import BudgetAppError, PipelineError


class PipelineContext:
    """Everything the stages share during one run."""

    def __init__(self, conn, user_id, source, text=None, path=None, rate_provider=None,
                 write_report=True, report_dir=None):
        self.conn = conn
        self.user_id = user_id
        self.source = source              # file name shown in the run log
        self.text = text                  # CSV text (uploads) ...
        self.path = path                  # ... or a path on disk (CLI, sample run)
        self.rate_provider = rate_provider
        self.write_report = write_report
        self.report_dir = report_dir
        self.home_currency = HOME_CURRENCY

        self.records = []                 # what flows from one stage to the next
        self.rejected = []                # {"line", "stage", "reason"}
        self.rates = {}                   # currency -> {"rate", "date", "stale"}
        self.rate_errors = {}             # currency -> friendly error message
        self.summary = {}                 # totals computed by the Process stage
        self.stored_ids = []              # ids of inserted transactions
        self.report_path = None
        self.records_read = 0             # rows found in the file


class StageResult:
    """What one stage did. Saved to the database as one log row."""

    def __init__(self, stage, status, records_in=0, records_out=0, errors=0, duration_ms=0.0, message=""):
        self.stage = stage
        self.status = status
        self.records_in = records_in
        self.records_out = records_out
        self.errors = errors
        self.duration_ms = duration_ms
        self.message = message

    def to_dict(self):
        return {"stage": self.stage, "status": self.status, "records_in": self.records_in,
                "records_out": self.records_out, "errors": self.errors,
                "duration_ms": round(self.duration_ms, 2), "message": self.message}

    def __repr__(self):
        return f"<StageResult {self.stage} {self.status} {self.records_in}->{self.records_out}>"


class PipelineStage:
    """One step of the pipeline. Subclasses set ``name`` and override ``run()``."""

    name = "Stage"
    description = ""

    def run(self, context):
        """Read ``context.records``, replace them with this stage's output.

        May return a message string for the log. Raise PipelineError to stop the run.
        """
        raise NotImplementedError(f"{type(self).__name__} must implement run()")

    def count_input(self, context, records_before):
        """How many records came in. Acquire overrides this (its input is the file)."""
        return records_before

    def reject(self, context, line, reason):
        """Drop one record and remember why (shown on the Pipeline page)."""
        context.rejected.append({"line": line, "stage": self.name, "reason": reason})

    def execute(self, context):
        """Run the stage and measure it. Never raises: failures become a 'failed' result."""
        records_in = len(context.records)
        rejected_before = len(context.rejected)
        started = time.perf_counter()
        status, message = "done", ""
        try:
            message = self.run(context) or ""
        except PipelineError as exc:
            status, message = "failed", str(exc)
        except BudgetAppError as exc:          # e.g. DatabaseError raised inside a stage
            status, message = "failed", str(exc)
        else:
            records_in = self.count_input(context, records_in)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
        return StageResult(self.name, status, records_in, len(context.records) if status == "done" else 0,
                           len(context.rejected) - rejected_before, duration_ms, message)

    @staticmethod
    def skipped(name):
        return StageResult(name, "skipped", message="Not run because an earlier stage failed.")
