
"""Safe runtime diagnostics for Heatmi."""

import re

from dataclasses import asdict
from datetime import datetime, timezone


def _timestamp(value):
    return value.isoformat() if value is not None else None


def _error_info(error):
    if error is None:
        return None

    message = str(error).lower()

    categories = (
        ("timeout", ("timeout", "timed out")),
        ("authentication", ("authentication", "invalid key")),
        ("unsupported_device", ("unsupported heatmi device",)),
        ("connection_lost", ("connection lost", "disconnected", "connection reset")),
        ("connection_refused", ("connection refused",)),
        ("not_ready", ("not ready", "inactive session")),
        ("cancelled", ("cancelled", "canceled")),
        ("invalid_response", ("invalid response", "invalid payload", "incomplete")),
        ("confirmation_failed", ("confirmation", "not confirmed")),
        ("queue_stopped", ("queue is not running", "queue stopped")),
    )

    for category, patterns in categories:
        if any(pattern in message for pattern in patterns):
            return {"category": category}

    return {"category": "unknown"}


def _section_info(section):
    return {
        "available": section.available,
        "has_data": section.has_data,
        "is_stale": section.is_stale,
        "session_id": section.session_id,
        "last_updated": _timestamp(section.last_updated),
        "last_error": _error_info(section.last_error),
    }


def _request_kind(name):
    if name in ("configuration", "system_status", "module_status", "basic_dps_recovery", "control:dhw", "control:zone:1", "control:zone:2"):
        return name
    if re.fullmatch(r"parameter_group:(?:0|[1-9][0-9]{0,2})", name):
        if int(name.split(":")[1]) <= 255:
            return "parameter_group"
    if re.fullmatch(r"control:parameter:[0-9A-F]{4}", name):
        return "control:parameter"
    return "unknown"


def _request_info(request):
    if request is None:
        return None

    return {
        "priority": request.priority.name,
        "kind": _request_kind(request.name),
    }


def _queue_info(queue):
    return {
        "is_running": queue.is_running,
        "is_busy": queue.is_busy,
        "is_idle": queue.is_idle,
        "pending_count": queue.pending_count,
        "active_request": _request_info(queue.active_request),
        "pending_requests": [
            _request_info(request)
            for request in queue.pending_requests
        ],
        "statistics": asdict(queue.statistics),
    }


def _scheduler_info(scheduler):
    return {
        "is_running": scheduler.is_running,
        "refreshes": [
            {
                "section": refresh.section,
                "interval": refresh.interval,
                "enabled": refresh.enabled,
                "seconds_until_refresh": refresh.seconds_until_refresh,
                "in_progress": refresh.in_progress,
                "last_attempt": _timestamp(refresh.last_attempt),
                "last_success": _timestamp(refresh.last_success),
                "last_error": _error_info(refresh.last_error),
            }
            for refresh in scheduler.get_all_refresh_info()
        ],
    }


def _zone_info(section):
    result = _section_info(section)
    zone = section.data

    result["data"] = None

    if zone is not None:
        result["data"] = {
            "dps_id": zone.dps_id,
            "zone_number": zone.zone_number,
            "enabled": zone.enabled,
            "target_temperature": zone.target_temperature,
            "min_temperature": zone.min_temperature,
            "max_temperature": zone.max_temperature,
            "measured_temperature": zone.measured_temperature,
            "heating_emitter_type": (
                zone.heating_emitter_type.name
                if zone.heating_emitter_type is not None
                else None
            ),
            "heating_active": zone.heating_active,
            "defrost_flag": zone.defrost_flag,
            "defrost_active": zone.defrost_active,
        }

    return result


def _dhw_info(section):
    result = _section_info(section)
    dhw = section.data

    result["data"] = None

    if dhw is not None:
        result["data"] = {
            "dps_id": dhw.dps_id,
            "enabled": dhw.enabled,
            "target_temperature": dhw.target_temperature,
            "min_temperature": dhw.min_temperature,
            "max_temperature": dhw.max_temperature,
            "current_temperature": dhw.current_temperature,
            "heating_active": dhw.heating_active,
            "defrost_flag": dhw.defrost_flag,
            "defrost_active": dhw.defrost_active,
        }

    return result


def _configuration_parameter_info(parameter, include_values=True):
    result = {
        "group_index": parameter.group_index,
        "index": parameter.index,
        "id": parameter.id,
        "id_hex": f"{parameter.id:04X}",
        "name": parameter.name,
        "format": parameter.format,
        "format_hex": f"{parameter.format:04X}",
        "data_type": parameter.data_type,
        "data_type_hex": f"{parameter.data_type:02X}",
        "flags": parameter.flags,
        "flags_hex": f"{parameter.flags:04X}",
        "visible": parameter.is_visible,
        "read_only": parameter.is_read_only,
        "is_enum": parameter.is_enum,
        "enum_dictionary_id": (
            parameter.enum_dictionary_id
            if parameter.is_enum
            else None
        ),
        "precision": parameter.precision,
        "unit": parameter.unit,
    }

    if include_values:
        result.update({
            "has_value": parameter.has_value,
            "raw_value": parameter.raw_value,
            "raw_value_hex": f"{parameter.raw_value:04X}",
            "raw_min_value": parameter.raw_min_value,
            "raw_max_value": parameter.raw_max_value,
            "value": parameter.value,
            "min_value": parameter.min_value,
            "max_value": parameter.max_value,
        })

    return result


def _system_status_info(section):
    parameters = section.data or ()

    return {
        **_section_info(section),
        "parameter_count": len(parameters),
        "parameters": [
            {
                "index": parameter.index,
                "name": parameter.name,
                "format": parameter.format,
                "format_hex": f"{parameter.format:04X}",
                "raw_value": parameter.raw_value,
                "raw_value_hex": f"{parameter.raw_value:04X}",
                "value": parameter.value,
                "unit": parameter.unit,
            }
            for parameter in parameters
        ],
    }


def _module_status_info(section):
    parameters = section.data or ()

    return {
        **_section_info(section),
        "parameter_count": len(parameters),
        "parameters": [
            {
                "id": parameter.id,
                "id_hex": f"{parameter.id:04X}",
                "name": parameter.name,
                "flags": parameter.flags,
                "flags_hex": f"{parameter.flags:04X}",
                "precision": parameter.precision,
                "unit_code": parameter.unit_code,
                "unit_code_hex": f"{parameter.unit_code:02X}",
                "raw_value": parameter.raw_value,
                "raw_value_hex": f"{parameter.raw_value:04X}",
                "value": parameter.numeric_value,
                "unit": parameter.unit,
            }
            for parameter in parameters
        ],
    }


def _dictionary_info(state):
    resolver = state.dictionary_resolver

    if resolver is None:
        return {
            "loaded": False,
        }

    dictionary = resolver.dictionary
    configuration = dictionary.configuration.configuration

    return {
        "loaded": True,
        "schema_version": dictionary.schema_version,
        "model_id": dictionary.model_id,
        "firmware_version": dictionary.firmware_version,
        "language": dictionary.language,
        "created_at": _timestamp(dictionary.created_at),
        "updated_at": _timestamp(dictionary.updated_at),
        "is_complete": dictionary.is_complete,
        "has_configuration_definitions": dictionary.has_configuration_definitions,
        "has_system_status_definitions": dictionary.has_system_status_definitions,
        "has_module_status_definitions": dictionary.has_module_status_definitions,
        "has_all_parameter_groups": dictionary.has_all_parameter_groups,
        "group_count": dictionary.group_count,
        "parameter_count": dictionary.parameter_count,
        "enum_dictionary_count": dictionary.enum_dictionary_count,
        "enum_item_count": dictionary.enum_item_count,
        "system_status_count": dictionary.system_status_count,
        "system_status_enum_count": dictionary.system_status_enum_count,
        "module_status_count": dictionary.module_status_count,
        "total_definition_count": dictionary.total_definition_count,
        "completed_section_count": len(dictionary.completed_sections),
        "configuration_groups": [
            {
                "index": group.index,
                "id": group.id,
                "id_hex": f"{group.id:04X}",
                "name": group.name,
                "flags": group.flags,
                "visible": group.is_visible,
                "definitions_complete": dictionary.has_parameter_group(group.index),
            }
            for group in configuration.groups
        ],
        "configuration_parameters": {
            str(group_index): [
                _configuration_parameter_info(parameter, include_values=False)
                for parameter in parameters
            ]
            for group_index, parameters in sorted(
                dictionary.configuration.parameter_groups.items()
            )
        },
        "configuration_enums": {
            str(dictionary_id): [
                {
                    "id": item.id,
                    "index": item.index,
                    "name": item.name,
                }
                for item in items
            ]
            for dictionary_id, items in sorted(
                configuration.enum_dictionaries.items()
            )
        },
        "system_status_definitions": [
            {
                "index": definition.index,
                "name": definition.name,
                "format": definition.format,
                "format_hex": f"{definition.format:04X}",
            }
            for definition in dictionary.system_status.definitions
        ],
        "system_status_enums": {
            str(key): value
            for key, value in sorted(dictionary.system_status.enums.items())
        },
        "module_status_definitions": {
            str(key): value
            for key, value in sorted(dictionary.module_status.definitions.items())
        },
        "energy_statistics_names": {
            str(key): value
            for key, value in sorted(dictionary.energy_statistics_names.items())
        },
        "error_descriptions": {
            str(key): value
            for key, value in sorted(dictionary.error_descriptions.items())
        },
    }


def _parameter_groups_info(state):
    return [
        {
            "index": group.index,
            "id": group.id,
            "name": group.original_name,
            "flags": group.flags,
            "visible": group.is_visible,
            "parameter_count": group.parameter_count,
            "visible_parameter_count": group.visible_parameter_count,
            **_section_info(group.state),
            "parameters": [
                _configuration_parameter_info(parameter)
                for parameter in group.parameters
            ],
        }
        for group in state.get_parameter_groups_info()
    ]


def _redact(value, secrets):
    if isinstance(value, str):
        if any(secret in value for secret in secrets):
            return "[REDACTED]"
        return value
    if isinstance(value, dict):
        return {key: _redact(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    return value


def collect_diagnostics(client, scheduler, *, sensitive_values=()):
    """Collect diagnostics without communicating with the device."""

    state = client.state
    secrets = set()
    candidates = list(sensitive_values)
    for name in ("_device_id", "_local_key", "_ip_address", "device_id", "local_key", "ip_address", "name"):
        candidates.append(getattr(client.device, name, None))
    if state.dictionary_resolver is not None:
        candidates.append(state.dictionary_resolver.dictionary.device_id)
    for value in candidates:
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="ignore")
        if isinstance(value, str) and value:
            secrets.add(value)

    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "connection": {
            "status": state.connection_status.value,
            "session_id": state.session_id,
            "is_connected": state.is_connected,
            "is_ready": state.is_ready,
            "connected_at": _timestamp(state.connected_at),
            "disconnected_at": _timestamp(state.disconnected_at),
            "last_error": _error_info(state.last_connection_error),
        },
        "communication_statistics": {
            **client.connection_statistics,
            **client.operation_statistics,
            **client.communication_details,
            "missed_heartbeats": (
                count if type(count := getattr(client.device, "missed_heartbeat_count", None)) is int else None
            ),
        },
        "request_queue": _queue_info(client.queue),
        "scheduler": _scheduler_info(scheduler),
        "manual_refresh": {
            "in_progress": client._parameter_refresh_in_progress,
        },
        "basic_state": {
            "zone1": _zone_info(state.zone1),
            "zone2": _zone_info(state.zone2),
            "dhw": _dhw_info(state.dhw),
        },
        "system_status": _system_status_info(state.system_status),
        "module_status": _module_status_info(state.module_status),
        "dictionary": _dictionary_info(state),
        "parameter_groups": _parameter_groups_info(state),
    }

    return _redact(report, secrets)
