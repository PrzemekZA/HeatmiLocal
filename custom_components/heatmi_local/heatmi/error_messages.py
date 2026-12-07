"""Stable error descriptions safe to expose in logs and runtime state."""

from asyncio import IncompleteReadError

from .device import TuyaConnectionError, TuyaResponseError
from .exceptions import (
    HeatmiAuthenticationError,
    HeatmiControlConfirmationError,
    HeatmiControlValidationError,
    HeatmiNotReadyError,
    HeatmiUnsupportedDeviceError,
)
from .request_queue import HeatmiRequestCancelledError, HeatmiRequestQueueStoppedError, HeatmiRequestTimeoutError


def safe_error_message(error: BaseException) -> str:
    """Describe a failure without copying arbitrary exception text."""
    if isinstance(error, HeatmiAuthenticationError):
        return "Authentication failed: device identity or credentials rejected."
    if isinstance(error, HeatmiUnsupportedDeviceError):
        return "Unsupported Heatmi device response."
    if isinstance(error, (TimeoutError, HeatmiRequestTimeoutError)):
        return "Operation timed out."
    if isinstance(error, HeatmiNotReadyError):
        return "Heatmi is not ready."
    if isinstance(error, HeatmiControlConfirmationError):
        return "Control confirmation failed."
    if isinstance(error, HeatmiControlValidationError):
        return "Control validation failed."
    if isinstance(error, HeatmiRequestCancelledError):
        return "Operation cancelled."
    if isinstance(error, HeatmiRequestQueueStoppedError):
        return "Request queue stopped."
    if isinstance(error, ConnectionRefusedError):
        return "Connection refused."
    if isinstance(error, (OSError, TuyaConnectionError)):
        return "Connection lost or I/O failed."
    if isinstance(error, (ValueError, TypeError, TuyaResponseError, IncompleteReadError)):
        return "Invalid response or data."
    return "Heatmi operation failed."
