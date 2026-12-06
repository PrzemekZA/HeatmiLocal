"""Constants for the Heatmi Local integration."""

from typing import Final

DOMAIN: Final = "heatmi_local"

DEFAULT_NAME: Final = "Heatmi"
DEFAULT_PORT: Final = 6668

CONF_DEVICE_ID: Final = "device_id"
CONF_LOCAL_KEY: Final = "local_key"

CONF_SYSTEM_STATUS_INTERVAL: Final = "system_status_interval"
CONF_MODULE_STATUS_INTERVAL: Final = "module_status_interval"
CONF_MAIN_PARAMETERS_INTERVAL: Final = "main_parameters_interval"

DEFAULT_SYSTEM_STATUS_INTERVAL: Final = 60
DEFAULT_MODULE_STATUS_INTERVAL: Final = 60
DEFAULT_MAIN_PARAMETERS_INTERVAL: Final = 600

CONNECTION_TIMEOUT: Final = 3.0
VALIDATION_TIMEOUT: Final = 15.0

STORAGE_DIRECTORY: Final = "heatmi_local"