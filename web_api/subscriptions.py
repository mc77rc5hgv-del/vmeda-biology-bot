"""Compatibility imports for older scripts. Payment code lives in services.payments."""

from services.payments.persistence import persist_payment_state as _persist
from services.payments.stars import (
    BOT_PREFIX, LEGACY_PAYMENT_NOTICE, LEGACY_PREFIX, PREFIX, SUPPORT_URL,
    invoice_fields, make_payload, parse_payload, payment_receipt, pre_checkout, read_stars_payment, successful_payment,
)
from services.payments.subscriptions import SUBJECTS, grant_preserving_history, purchase_reason, validate_tier

from .subscription_catalog import iso


__all__ = [
    "BOT_PREFIX", "LEGACY_PAYMENT_NOTICE", "LEGACY_PREFIX", "PREFIX", "SUBJECTS", "SUPPORT_URL",
    "_persist", "grant_preserving_history", "invoice_fields", "iso", "make_payload", "parse_payload",
    "payment_receipt", "pre_checkout", "purchase_reason", "read_stars_payment", "successful_payment", "validate_tier",
]
