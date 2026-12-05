"""Heatmi integration exceptions."""


class HeatmiError(Exception):
    """Base exception for Heatmi errors."""


class HeatmiControlError(HeatmiError):
    """Base exception for Heatmi control operations."""


class HeatmiNotReadyError(HeatmiControlError):
    """The client is not ready to execute a control operation."""


class HeatmiControlValidationError(HeatmiControlError):
    """The requested control value is invalid."""


class HeatmiControlConfirmationError(HeatmiControlError):
    """The heat pump did not confirm the requested change."""