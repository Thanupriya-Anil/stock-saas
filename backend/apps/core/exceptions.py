"""Consistent API error envelope: {"error": {"code", "message", "details"}}."""

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.db.models import ProtectedError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from apps.inventory.exceptions import InsufficientStockError

STATUS_CODE_MAP = {
    status.HTTP_400_BAD_REQUEST: "validation_error",
    status.HTTP_401_UNAUTHORIZED: "authentication_error",
    status.HTTP_403_FORBIDDEN: "permission_denied",
    status.HTTP_404_NOT_FOUND: "not_found",
    status.HTTP_405_METHOD_NOT_ALLOWED: "method_not_allowed",
    status.HTTP_409_CONFLICT: "conflict",
    status.HTTP_429_TOO_MANY_REQUESTS: "rate_limited",
}


def _extract_message(data) -> str:
    if isinstance(data, dict):
        if "detail" in data:
            return str(data["detail"])
        # Pick first field error message for a concise top-level summary.
        for value in data.values():
            if isinstance(value, list) and value:
                return str(value[0])
            if isinstance(value, str):
                return value
        return "Request failed."
    if isinstance(data, list) and data:
        return str(data[0])
    return str(data)


def custom_exception_handler(exc, context) -> Response | None:
    """Normalize all DRF/Django HTTP errors into a uniform JSON envelope."""
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()
    elif isinstance(exc, ProtectedError):
        return Response(
            {
                "error": {
                    "code": "conflict",
                    "message": "Cannot delete this record because it is referenced by other items.",
                    "details": None,
                }
            },
            status=status.HTTP_409_CONFLICT,
        )
    elif isinstance(exc, InsufficientStockError):
        return Response(
            {
                "error": {
                    "code": "insufficient_stock",
                    "message": str(exc),
                    "details": {
                        "available": str(exc.available),
                        "requested": str(exc.requested),
                    },
                }
            },
            status=status.HTTP_409_CONFLICT,
        )

    response = drf_exception_handler(exc, context)
    if response is None:
        return None

    default_code = getattr(exc, "default_code", "error")
    error_code = STATUS_CODE_MAP.get(response.status_code, str(default_code))

    if isinstance(exc, exceptions.ValidationError):
        message = "Validation failed."
        details = response.data
    else:
        message = _extract_message(response.data)
        details = (
            response.data
            if isinstance(response.data, dict) and "detail" not in response.data
            else None
        )

    response.data = {
        "error": {
            "code": error_code,
            "message": message,
            "details": details,
        }
    }
    return response
