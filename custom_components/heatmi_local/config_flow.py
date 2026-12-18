
"""Configuration flow for Heatmi Local."""

import asyncio
import logging
from ipaddress import ip_address

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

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
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),

            vol.Required(
                CONF_PORT,
                default=defaults.get(CONF_PORT, DEFAULT_PORT),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        }
    )


def reconfiguration_schema(defaults: dict) -> vol.Schema:
    """Edit only connection details; never prefill the stored secret."""
    return vol.Schema({
        vol.Required(CONF_HOST, default=defaults[CONF_HOST]): str,
        vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        vol.Optional(CONF_LOCAL_KEY, default=""): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    })


def reconfiguration_data(original: dict, user_input: dict) -> tuple[dict, dict]:
    """Validate the editable fields without allowing a change of identity."""
    data = dict(original)
    errors = {}
    try:
        data[CONF_HOST] = str(ip_address(user_input[CONF_HOST].strip()))
    except (ValueError, TypeError, AttributeError, KeyError):
        errors[CONF_HOST] = "invalid_host"

    port = user_input.get(CONF_PORT)
    if type(port) is not int or not 1 <= port <= 65535:
        errors[CONF_PORT] = "invalid_port"
    else:
        data[CONF_PORT] = port

    # An empty field means keep the existing key. Whitespace in a nonempty
    # key is meaningful and must not be stripped.
    key = user_input.get(CONF_LOCAL_KEY, "")
    if key == "":
        key = original[CONF_LOCAL_KEY]
    try:
        valid_key = isinstance(key, str) and len(key.encode("utf-8")) == 16
    except UnicodeError:
        valid_key = False
    if valid_key:
        data[CONF_LOCAL_KEY] = key
    else:
        errors[CONF_LOCAL_KEY] = "invalid_local_key"
    return data, errors


async def _validation_error(data: dict) -> str | None:
    """Validate a candidate using the same read-only probe as initial setup."""
    try:
        await validate_connection(data)
    except HeatmiAuthenticationError:
        return "authentication_failed"
    except HeatmiUnsupportedDeviceError:
        return "unsupported_device"
    except HeatmiCannotConnectError:
        return "cannot_connect"
    except HeatmiInvalidResponseError:
        return "invalid_response"
    except Exception:
        _LOGGER.error("Unexpected Heatmi validation failure")
        return "unknown"
    return None


async def _restore_runtime(hass, entry, original: dict, candidate: dict, updated: bool, was_not_loaded: bool) -> bool:
    """Restore the previous configuration after an unsuccessful transaction."""
    entries = hass.config_entries
    try:
        # Do not overwrite an unrelated administrative data change.
        if updated and dict(entry.data) == candidate:
            entries.async_update_entry(entry, data=original)
        if entry.disabled_by is not None or hass.is_stopping:
            return True
        if not entry.state.recoverable:
            return False
        if entry.state is not config_entries.ConfigEntryState.NOT_LOADED:
            if not await entries.async_unload(entry.entry_id, _lock=False):
                return False
        if was_not_loaded:
            return True
        return await entries.async_setup(entry.entry_id, _lock=False)
    except Exception:
        _LOGGER.error("Unable to restore Heatmi runtime after reconfiguration")
        return False


async def async_reconfigure_connection(hass, entry, original: dict, candidate: dict) -> str | None:
    """Validate and apply a connection change without parallel TCP sessions.

    HA uses this same per-entry lock for unload, setup, reload and removal.
    The _lock=False arguments avoid reacquiring the lock we already hold.
    """
    entries = hass.config_entries
    # Serialize Heatmi reconfigurations across entries as well. A second
    # transaction must not probe an endpoint another entry is acquiring.
    lock = hass.data.setdefault(f"{DOMAIN}_reconfigure_lock", asyncio.Lock())
    async with lock, entry.setup_lock:
        if (
            entries.async_get_entry(entry.entry_id) is not entry
            or entry.disabled_by is not None
            or not entry.state.recoverable
            or DOMAIN not in hass.config.components
            or hass.is_stopping
        ):
            return "reconfigure_unavailable"
        if dict(entry.data) != original:
            return "reconfigure_changed"
        if candidate == original and entry.state is config_entries.ConfigEntryState.LOADED:
            return None
        if any(
            other is not entry
            and other.data.get(CONF_HOST) == candidate[CONF_HOST]
            and other.data.get(CONF_PORT, DEFAULT_PORT) == candidate[CONF_PORT]
            for other in entries.async_entries(DOMAIN)
        ):
            return "reconfigure_endpoint_in_use"

        was_not_loaded = entry.state is config_entries.ConfigEntryState.NOT_LOADED
        try:
            if not await entries.async_unload(entry.entry_id, _lock=False):
                return "reconfigure_unload_failed"
        except Exception:
            _LOGGER.error("Unable to unload Heatmi runtime for reconfiguration")
            return "reconfigure_unload_failed"

        updated = False
        success = False
        error = None
        try:
            if entry.disabled_by is not None or hass.is_stopping:
                error = "reconfigure_unavailable"
            else:
                error = await _validation_error(candidate)
            if error is None:
                if entry.disabled_by is not None or hass.is_stopping:
                    error = "reconfigure_unavailable"
                elif dict(entry.data) != original:
                    error = "reconfigure_changed"
                else:
                    # The old update listener was removed by HA's unload.
                    # Explicit setup below prevents a redundant automatic reload.
                    updated = candidate != original
                    if updated:
                        entries.async_update_entry(entry, data=candidate)
                    success = await entries.async_setup(entry.entry_id, _lock=False)
                    if not success:
                        error = "reconfigure_reload_failed"
        except Exception:
            _LOGGER.error("Unable to apply Heatmi reconfiguration")
            error = "reconfigure_reload_failed"
        finally:
            if not success:
                if not await _restore_runtime(hass, entry, original, candidate, updated, was_not_loaded):
                    _LOGGER.error("Heatmi runtime could not be restored after reconfiguration")
                    error = "reconfigure_restore_failed"
        return error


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

                error = await _validation_error(data)
                if error is not None:
                    errors["base"] = error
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

    async def async_step_reconfigure(self, user_input=None):
        """Change the local connection without replacing the device entry."""
        entry = self._get_reconfigure_entry()
        original = dict(entry.data)
        defaults = dict(original)
        errors = {}
        if user_input is not None:
            data, errors = reconfiguration_data(original, user_input)
            defaults[CONF_HOST] = user_input.get(CONF_HOST, original[CONF_HOST])
            defaults[CONF_PORT] = user_input.get(CONF_PORT, original.get(CONF_PORT, DEFAULT_PORT))
            if not errors:
                # Once submitted, finish the owned transaction even if the UI
                # disconnects. Cancellation must not interrupt HA mid-unload.
                task = self.hass.async_create_task(
                    async_reconfigure_connection(self.hass, entry, original, data),
                    "Heatmi connection reconfiguration",
                )
                try:
                    error = await asyncio.shield(task)
                except asyncio.CancelledError:
                    await task
                    raise
                if error is None:
                    return self.async_abort(reason="reconfigure_successful")
                errors["base"] = error
        return self.async_show_form(step_id="reconfigure", data_schema=reconfiguration_schema(defaults), errors=errors)
