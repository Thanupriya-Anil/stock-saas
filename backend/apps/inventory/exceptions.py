"""Domain exceptions for the inventory stock engine."""

from decimal import Decimal


class ImmutableLedgerError(ValueError):
    """Raised when attempting to mutate or delete an existing StockMovement."""


class InsufficientStockError(Exception):
    """Raised when an outflow exceeds available stock and negative stock is disallowed."""

    def __init__(self, *, available: Decimal, requested: Decimal):
        self.available = available
        self.requested = requested
        super().__init__(f"Insufficient stock: available {available}, requested {requested}.")
