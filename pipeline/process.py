"""Stage 4 - Process: convert foreign amounts to pesos and build Transaction objects.

Input: clean rows. Output: ``Income`` / ``Expense`` objects (models/transaction.py).
Business rules: amount_php = original amount x rate (rounded to centavos);
totals use the polymorphic ``signed_amount()`` (income +, expense -).
"""
from models import Transaction
from pipeline.base import PipelineStage


class ProcessStage(PipelineStage):
    name = "Process"
    description = "Convert foreign currency to PHP; build Income/Expense objects; compute totals."

    def run(self, context):
        transactions = []
        for record in context.records:
            data = record["data"]
            code = data["currency"]
            original_amount = None
            amount = data["amount"]
            if code != context.home_currency:
                if code not in context.rates:
                    reason = context.rate_errors.get(code, f"No exchange rate for {code}.")
                    self.reject(context, record["line"], reason)
                    continue
                original_amount = data["amount"]
                amount = round(original_amount * context.rates[code]["rate"], 2)
            try:
                transaction = Transaction.create(
                    data["type"], date=data["date"], category=data["category"], amount=amount,
                    note=data["note"], currency=code, original_amount=original_amount,
                    user_id=context.user_id)
            except ValueError as exc:  # e.g. converts to less than one centavo
                self.reject(context, record["line"], str(exc))
                continue
            transaction.line = record["line"]
            transactions.append(transaction)

        income = sum(t.amount for t in transactions if t.kind == "income")
        expense = sum(t.amount for t in transactions if t.kind == "expense")
        net = sum(t.signed_amount() for t in transactions)
        context.summary = {"income": round(income, 2), "expense": round(expense, 2), "net": round(net, 2),
                           "converted": sum(1 for t in transactions if t.is_foreign())}
        context.records = transactions
        return (f"Income {income:,.2f}, expenses {expense:,.2f}, net {net:,.2f} PHP; "
                f"{context.summary['converted']} converted.")
