
"""Configuration flow for Heatmi Local."""

import asyncio
import logging
from ipaddress import ip_address

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback

from .const import (
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONNECTION_TIMEOUT,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DOMAIN,
    VALIDATION_TIMEOUT,
)
from .heatmi.decoders.basic import HeatPumpBasicDecoder
from .heatmi.device import TuyaDevice33, TuyaDeviceError
from .heatmi.exceptions import HeatmiAuthenticationError, HeatmiUnsupportedDeviceError
from .validation import is_valid_device_id

_LOGGER = logging.getLogger(__name__)


class HeatmiValidationError(Exception):
    """Invalid Heatmi configuration."""


class HeatmiCannotConnectError(HeatmiValidationError):
    """Cannot connect to the heat pump."""


class HeatmiInvalidResponseError(HeatmiValidationError):
    """The device did not return valid Heatmi data."""


async def validate_connection(data: dict) -> None:
    """Validate the connection without changing device settings."""

    device = TuyaDevice33(
        ip_address=data[CONF_HOST],
        device_id=data[CONF_DEVICE_ID],
        local_key=data[CONF_LOCAL_KEY],
        port=data[CONF_PORT],
    )

    loop = asyncio.get_running_loop()
    result = loop.create_future()
    zone1_seen = False
    dhw_seen = False

    @callback
    def on_dps(response):
        nonlocal zone1_seen, dhw_seen
        if result.done():
            return

        rejection = getattr(device, "query_rejection", None)
        if isinstance(rejection, HeatmiAuthenticationError):
            result.set_result("authentication_failed")
            return

        try:
            basic = HeatPumpBasicDecoder.decode_dps(response)

            zone1_seen = zone1_seen or basic.zone1 is not None
            dhw_seen = dhw_seen or basic.dhw is not None
            if zone1_seen and dhw_seen:
                result.set_result("valid")

        except (ValueError, TypeError):
            return

    @callback
    def on_error(error):
        if not result.done():
            if isinstance(error, HeatmiAuthenticationError):
                result.set_result("authentication_failed")
            elif isinstance(error, HeatmiUnsupportedDeviceError):
                result.set_result("unsupported_device")
            else:
                result.set_result("cannot_connect")

    device.add_dps_callback(on_dps)
    device.add_error_callback(on_error)

    try:
        try:
            await device.connect(timeout=CONNECTION_TIMEOUT)
            await device.start_communication()
            await device.get_dps()

        except (TuyaDeviceError, OSError, TimeoutError):
            raise HeatmiCannotConnectError from None

        try:
            async with asyncio.timeout(VALIDATION_TIMEOUT):
                outcome = await result

        except TimeoutError:
            rejection = getattr(device, "query_rejection", None)
            if isinstance(rejection, HeatmiUnsupportedDeviceError) and not zone1_seen and not dhw_seen:
                raise HeatmiUnsupportedDeviceError("Unsupported Heatmi device response.") from None
            raise HeatmiInvalidResponseError from None

        if outcome == "authentication_failed":
            raise HeatmiAuthenticationError("Device identity mismatch.")
        if outcome == "unsupported_device":
            raise HeatmiUnsupportedDeviceError("Unsupported Heatmi device response.")
        if outcome != "valid":
            raise HeatmiCannotConnectError

    finally:
        device.remove_dps_callback(on_dps)
        device.remove_error_callback(on_error)

        if not result.done():
            result.cancel()

        await device.disconnect()


def configuration_schema(defaults: dict | None = None) -> vol.Schema:
    """Build the configuration form."""

    defaults = defaults or {}

    return vol.Schema(
        {
            vol.Required(
                CONF_NAME,
                default=defaults.get(CONF_NAME, DEFAULT_NAME),
            ): str,

            vol.Required(
                CONF_HOST,
                default=defaults.get(CONF_HOST, ""),
            ): str,

            vol.Required(
                CONF_DEVICE_ID,
                default=defaults.get(CONF_DEVICE_ID, ""),
            ): str,

            vol.Required(
                CONF_LOCAL_KEY,
                default=defaults.get(CONF_LOCAL_KEY, ""),
            ): str,

            vol.Required(
                CONF_PORT,
                default=defaults.get(CONF_PORT, DEFAULT_PORT),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        }
    )


class HeatmiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a Heatmi Local configuration flow."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Handle manual device configuration."""

        errors = {}

        if user_input is not None:
            data = dict(user_input)

            data[CONF_NAME] = data[CONF_NAME].strip()
            data[CONF_HOST] = data[CONF_HOST].strip()

            if not data[CONF_NAME]:
                errors[CONF_NAME] = "invalid_name"

            try:
                data[CONF_HOST] = str(ip_address(data[CONF_HOST]))

            except ValueError:
                errors[CONF_HOST] = "invalid_host"

            if not is_valid_device_id(data[CONF_DEVICE_ID]):
                errors[CONF_DEVICE_ID] = "invalid_device_id"

            try:
                valid_key = len(data[CONF_LOCAL_KEY].encode("utf-8")) == 16

            except UnicodeError:
                valid_key = False

            if not valid_key:
                errors[CONF_LOCAL_KEY] = "invalid_local_key"

            if not errors:
                await self.async_set_unique_id(data[CONF_DEVICE_ID])
                self._abort_if_unique_id_configured()

                try:
                    await validate_connection(data)

                except HeatmiAuthenticationError:
                    errors["base"] = "authentication_failed"

                except HeatmiUnsupportedDeviceError:
                    errors["base"] = "unsupported_device"

                except HeatmiCannotConnectError:
                    errors["base"] = "cannot_connect"

                except HeatmiInvalidResponseError:
                    errors["base"] = "invalid_response"

                except Exception:
                    _LOGGER.error("Unexpected Heatmi validation failure")
                    errors["base"] = "unknown"

                else:
                    return self.async_create_entry(
                        title=data[CONF_NAME],
                        data=data,
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=configuration_schema(user_input),
            errors=errors,
        )
