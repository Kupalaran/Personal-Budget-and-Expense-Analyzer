"""Stage 5 - Store: insert the transactions in one database transaction.

Input: Transaction objects. Output: the same objects, now with ids.
All-or-nothing: if any insert fails, everything from this run is rolled back.
"""
import db
from errors import DatabaseError, PipelineError
from pipeline.base import PipelineStage


class StoreStage(PipelineStage):
    name = "Store"
    description = "Insert into SQLite in one transaction (rollback on any error)."

    def run(self, context):
        ids = []
        try:
            for transaction in context.records:
                transaction.id = db.add_transaction(context.conn, context.user_id, transaction.to_dict(),
                                                    commit=False)
                ids.append(transaction.id)
            context.conn.commit()
        except DatabaseError as exc:
            context.conn.rollback()
            raise PipelineError(f"Nothing was saved: {exc}", stage=self.name) from exc
        context.stored_ids = ids
        return f"Saved {len(ids)} transaction(s)."
