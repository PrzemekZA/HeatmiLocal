"""Report terminal Heatmi connection failures through Home Assistant Repairs."""

from .const import DOMAIN
from .heatmi.state import HeatmiConnectionStatus


_TERMINAL_ISSUES = {
    HeatmiConnectionStatus.AUTHENTICATION_FAILED: "authentication_failed",
    HeatmiConnectionStatus.UNSUPPORTED_DEVICE: "unsupported_device",
}


def _register_connection_repairs(hass, entry, state, registry):
    """Monitor one entry without exposing connection details in the issue."""
    active = None
    closed = False

    def issue_id(key):
        return f"{key}_{entry.entry_id}"

    def clear(key):
        registry.async_delete_issue(hass, DOMAIN, issue_id(key))

    def update(sections):
        nonlocal active
        if closed or state.SECTION_CONNECTION not in sections:
            return
        status = state.connection_status
        desired = _TERMINAL_ISSUES.get(status)
        if desired == active:
            return
        # Preserve a terminal issue during transient changes. A successful
        # connection or unloading the entry clears it.
        if desired is None and status != HeatmiConnectionStatus.CONNECTED:
            return
        if desired is not None:
            registry.async_create_issue(
                hass, DOMAIN, issue_id(desired),
                is_fixable=False,
                is_persistent=False,
                severity=registry.IssueSeverity.ERROR,
                translation_key=desired,
            )
        if active is not None:
            clear(active)
        active = desired

    def close():
        nonlocal closed
        if closed:
            return
        closed = True
        state.remove_callback(update)
        for key in _TERMINAL_ISSUES.values():
            clear(key)

    # Remove stale issues from a previous runtime, including a failed reload.
    for key in _TERMINAL_ISSUES.values():
        clear(key)
    state.add_callback(update)
    try:
        update({state.SECTION_CONNECTION})
        entry.async_on_unload(close)
    except BaseException:
        close()
        raise


def async_setup_connection_repairs(hass, entry, state):
    """Register a lifecycle-bound repair monitor on the HA event loop."""
    from homeassistant.helpers import issue_registry

    _register_connection_repairs(hass, entry, state, issue_registry)
