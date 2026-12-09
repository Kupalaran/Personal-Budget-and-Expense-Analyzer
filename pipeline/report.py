"""Stage 6 - Report: write a JSON report of the run to data/processed/.

Input: stored transactions. Output: the same records, plus a report file.
The REST API (/api/pipeline/runs) and the Pipeline page then serve the result
(stage 7, "Serve and visualize").
"""
import json
import os
from datetime import datetime

from config import BASE_DIR, DATA_PROCESSED_DIR
from pipeline.base import PipelineStage


def display_path(path):
    """Path relative to the project folder when possible (shorter, hides the server's folders)."""
    try:
        relative = os.path.relpath(path, BASE_DIR)
    except ValueError:  # different drive on Windows
        return os.path.basename(path)
    return os.path.basename(path) if relative.startswith("..") else relative.replace(os.sep, "/")


class ReportStage(PipelineStage):
    name = "Report"
    description = "Write a JSON report to data/processed/ (file output)."

    def run(self, context):
        if not context.write_report:
            return "Report file not requested."
        folder = context.report_dir or DATA_PROCESSED_DIR
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = os.path.join(folder, f"import-user{context.user_id}-{stamp}.json")
        report = {
            "source": context.source,
            "user_id": context.user_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "rows_read": context.records_read,
            "saved": len(context.records),
            "rejected": context.rejected,
            "rates": context.rates,
            "totals": context.summary,
            "transactions": [t.to_dict() for t in context.records],
        }
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=2)
        except OSError as exc:
            # A missing report must not undo an import that already succeeded.
            return f"Could not write the report file: {exc}"
        context.report_path = display_path(path)   # stored in the run log and shown by the API
        return f"Report written to {context.report_path}."
