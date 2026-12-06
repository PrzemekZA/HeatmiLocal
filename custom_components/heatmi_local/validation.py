"""Validation helpers for Heatmi Local."""

import re

_FORBIDDEN_CHARACTERS = frozenset('<>:"/\\|?*')

_RESERVED_NAMES = frozenset({
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "CONIN$",
    "CONOUT$",
})


def is_valid_device_id(device_id: str) -> bool:
    """Check whether a device ID is a valid directory name."""

    if not isinstance(device_id, str):
        return False

    if not device_id or not device_id.strip():
        return False

    if device_id in (".", ".."):
        return False

    if device_id.endswith((" ", ".")):
        return False

    if any(character in _FORBIDDEN_CHARACTERS for character in device_id):
        return False

    if any(ord(character) < 32 for character in device_id):
        return False

    base_name = device_id.split(".", 1)[0].rstrip(" ").upper()

    if base_name in _RESERVED_NAMES:
        return False

    if re.fullmatch(r"(COM|LPT)[1-9¹²³]", base_name):
        return False

    try:
        if len(device_id.encode("utf-8")) > 255:
            return False

        if len(device_id.encode("utf-16-le")) // 2 > 255:
            return False

    except UnicodeError:
        return False

    return True