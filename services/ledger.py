"""Turning a submitted transaction (web form or JSON) into a row ready to save.

Shared by the HTML form routes and the REST API so both apply the same rules.
"""
from config import HOME_CURRENCY
from errors import CurrencyServiceError
from services import currency
from validation import validate_transaction


def prepare_transaction(form, provider=None):
    """Validate, then convert a foreign amount to pesos with today's rate.

    Returns (clean, errors). ``clean["amount"]`` is always in pesos;
    ``clean["original_amount"]`` keeps the foreign amount (None for pesos).
    """
    clean, errors = validate_transaction(form)
    clean["original_amount"] = None
    if errors or clean["currency"] == HOME_CURRENCY:
        return clean, errors
    try:
        result = (provider or currency.get_provider()).convert(clean["amount"], clean["currency"])
    except CurrencyServiceError as exc:
        errors["currency"] = f"{exc} Enter the amount in PHP instead, or try again later."
        return clean, errors
    if result["converted"] <= 0:
        errors["amount"] = "Amount is too small after conversion to pesos."
        return clean, errors
    clean["original_amount"] = clean["amount"]
    clean["amount"] = result["converted"]
    clean["rate"] = result["rate"]
    return clean, errors
