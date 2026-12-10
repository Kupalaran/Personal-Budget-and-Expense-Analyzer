"""Runs the stages in order and saves the run log.

Syllabus topics: CLASSES, LISTS, LOOPS, FILE I/O (log file), EXCEPTIONS
"""
import logging
import os
import time

import db
from config import LOG_DIR
from pipeline.acquire import AcquireStage
from pipeline.base import PipelineContext, PipelineStage
from pipeline.clean import CleanStage
from pipeline.process import ProcessStage
from pipeline.report import ReportStage
from pipeline.store import StoreStage
from pipeline.validate import ValidateStage

log = logging.getLogger("pipeline")


def _setup_file_log():
    """Append pipeline messages to logs/pipeline.log (once per process)."""
    if any(isinstance(h, logging.FileHandler) for h in log.handlers):
        return
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        handler = logging.FileHandler(os.path.join(LOG_DIR, "pipeline.log"), encoding="utf-8")
    except OSError:
        return  # read-only disk: keep running without a log file
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def default_stages():
    return [AcquireStage(), ValidateStage(), CleanStage(), ProcessStage(), StoreStage(), ReportStage()]


class Pipeline:
    def __init__(self, stages=None):
        self.stages = stages if stages is not None else default_stages()

    def run(self, context, save_log=True):
        """Run every stage in order. Returns a dict with the run summary and stage results."""
        _setup_file_log()
        started = time.perf_counter()
        results = []
        failed = None
        for stage in self.stages:
            if failed:
                results.append(PipelineStage.skipped(stage.name))
                continue
            result = stage.execute(context)
            results.append(result)
            log.info("run %s | %-8s | %-7s | in %d out %d errors %d | %.1f ms | %s", context.source,
                     result.stage, result.status, result.records_in, result.records_out, result.errors,
                     result.duration_ms, result.message)
            if result.status == "failed":
                failed = result

        context.rejected.sort(key=lambda r: (r["line"] is None, r["line"] or 0))
        if failed:
            status, message = "failed", f"{failed.stage} failed: {failed.message}"
        elif context.rejected:
            status, message = "partial", f"Saved {len(context.stored_ids)} row(s); rejected {len(context.rejected)}."
        else:
            status, message = "success", f"Saved {len(context.stored_ids)} row(s)."

        summary = {
            "source": context.source,
            "status": status,
            "records_in": context.records_read,
            "records_out": len(context.stored_ids),
            "rejected": len(context.rejected),
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "message": message,
            "report_path": context.report_path,
        }
        stages = [r.to_dict() for r in results]
        run_id = None
        if save_log:
            run_id = db.save_pipeline_run(context.conn, context.user_id, summary, stages, context.rejected)
        log.info("run %s finished: %s", context.source, message)
        return {**summary, "id": run_id, "stages": stages, "rejects": list(context.rejected),
                "totals": dict(context.summary)}


def run_import(conn, user_id, source, text=None, path=None, rate_provider=None, write_report=True,
               report_dir=None):
    """Convenience wrapper used by the web page, the API, the CLI and the seed script."""
    context = PipelineContext(conn, user_id, source, text=text, path=path, rate_provider=rate_provider,
                              write_report=write_report, report_dir=report_dir)
    return Pipeline().run(context)
