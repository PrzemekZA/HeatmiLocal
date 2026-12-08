
"""Tests for safe Heatmi runtime diagnostics."""

import asyncio
import json

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.diagnostics import collect_diagnostics, _error_info, _request_kind
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver
from custom_components.heatmi_local.heatmi.scheduler import HeatmiScheduler, HeatmiSchedulerConfig
from custom_components.heatmi_local.heatmi.request_queue import HeatmiRequestPriority
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicState,
    HeatPumpZoneState,
    HeatPumpDhwState,
    HeatingEmitterType,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from custom_components.heatmi_local.heatmi.decoders.system_status import HeatPumpStatusParameter
from custom_components.heatmi_local.heatmi.decoders.module_status import HeatPumpModuleStatusParameter


DEVICE_ID = "private-device-identifier"
LOCAL_KEY = "private-local-key"
HOST = "192.168.123.234"
PRIVATE_NAME = "private-user-name"
RAW_DATA = b"private-raw-packet"


@pytest.fixture
def client():
    device = MagicMock()
    device.device_id = DEVICE_ID
    device.local_key = LOCAL_KEY
    device.ip_address = HOST
    device.name = PRIVATE_NAME

    return HeatmiClient(device, MagicMock(), MagicMock())


@pytest.fixture
def scheduler(client):
    return HeatmiScheduler(client)


@pytest.fixture
def dictionary(client):
    dictionary = HeatmiDictionary(
        device_id=DEVICE_ID,
        model_id="Test model",
        firmware_version="1.2.3",
        language="pl",
    )

    configuration = HeatPumpConfiguration(
        groups=[
            HeatPumpParameterGroup(0, 1, "Main parameters"),
            HeatPumpParameterGroup(1, 2, "Hidden parameters", 0x1000),
        ],
        enum_dictionaries={
            0x23: [
                HeatPumpEnumItem(1, 0x23, 0, "Off"),
                HeatPumpEnumItem(2, 0x23, 1, "Curve 1"),
            ],
        },
    )

    dictionary.update_configuration_definitions(configuration)

    overrides = HeatmiDictionaryOverrides(device_id=DEVICE_ID)
    resolver = HeatmiDictionaryResolver(dictionary, overrides)

    client.resolver = resolver
    client.state.set_dictionary_resolver(resolver)

    return dictionary


@pytest.fixture
def parameters():
    return (
        HeatPumpConfigurationParameter(
            group_index=0,
            index=0,
            id=0x0200,
            name="Temperature",
            format=0x0101,
            raw_value=325,
            raw_min_value=200,
            raw_max_value=450,
            value=32.5,
            min_value=20.0,
            max_value=45.0,
            unit="°C",
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=1,
            id=0x0201,
            name="Hidden parameter",
            format=0x0C0F,
            raw_value=0,
            value=0,
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=2,
            id=0x0202,
            name="Unknown parameter",
            format=0x0019,
            raw_value=123,
            value=123,
        ),
        HeatPumpConfigurationParameter(
            group_index=0,
            index=3,
            id=0x0203,
            name="Heating curve",
            format=0x0043,
            raw_value=1,
            value="Curve 1",
        ),
    )


@pytest.fixture
def populated_client(client, dictionary, parameters):
    dictionary.update_parameter_group(0, parameters)

    session = client.state.start_session()

    zone = HeatPumpZoneState(
        dps_id=106,
        zone_number=1,
        enabled=True,
        target_temperature=30,
        min_temperature=20,
        max_temperature=45,
        measured_temperature=32.5,
        heating_emitter_type=HeatingEmitterType.FLOOR_HEATING,
        heating_active=True,
        raw_data=RAW_DATA,
        defrost_flag=True,
    )

    dhw = HeatPumpDhwState(
        dps_id=110,
        enabled=True,
        target_temperature=50,
        min_temperature=30,
        max_temperature=60,
        current_temperature=43.2,
        heating_active=False,
        raw_data=RAW_DATA,
        defrost_flag=True,
    )

    client.state.update_basic(
        HeatPumpBasicState(zone1=zone, dhw=dhw),
        session,
    )

    client.state.update_system_status(
        (
            HeatPumpStatusParameter(
                index=1,
                name="System temperature",
                format=0x0101,
                raw_value=325,
                value=32.5,
                unit="°C",
            ),
        ),
        session,
    )

    client.state.update_module_status(
        (
            HeatPumpModuleStatusParameter(
                id=0x0100,
                name="Module temperature",
                flags=0,
                precision=1,
                unit_code=1,
                raw_value=325,
                numeric_value=32.5,
                unit="°C",
            ),
        ),
        session,
    )

    client.state.update_parameter_group(0, parameters, session)
    client.state.set_ready(session)

    return client


def test_empty_state(client, scheduler):
    report = collect_diagnostics(client, scheduler)

    assert report["schema_version"] == 1
    assert report["connection"]["status"] == "disconnected"
    assert not report["connection"]["is_ready"]
    assert not report["dictionary"]["loaded"]
    assert report["parameter_groups"] == []
    assert report["system_status"]["parameters"] == []
    assert report["module_status"]["parameters"] == []
    assert report["basic_state"]["zone1"]["data"] is None
    assert report["basic_state"]["zone2"]["data"] is None
    assert report["basic_state"]["dhw"]["data"] is None


def test_json_serialization(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)

    serialized = json.dumps(report, allow_nan=False)
    assert json.loads(serialized) == report


def test_connected_state(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)
    connection = report["connection"]

    assert connection["status"] == "connected"
    assert connection["is_connected"]
    assert connection["is_ready"]
    assert connection["session_id"] == populated_client.state.session_id
    assert connection["connected_at"] is not None


def test_basic_values(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)
    basic = report["basic_state"]

    assert basic["zone1"]["available"]
    assert basic["zone1"]["data"]["target_temperature"] == 30
    assert basic["zone1"]["data"]["measured_temperature"] == 32.5
    assert basic["zone1"]["data"]["heating_emitter_type"] == "FLOOR_HEATING"
    assert basic["zone2"]["data"] is None
    assert basic["dhw"]["data"]["current_temperature"] == 43.2
    assert basic["dhw"]["data"]["heating_active"] is False
    assert basic["zone1"]["data"]["defrost_flag"] is True
    assert basic["zone1"]["data"]["defrost_active"] is True
    assert basic["dhw"]["data"]["defrost_flag"] is True
    assert basic["dhw"]["data"]["defrost_active"] is False
    assert "raw_data" not in basic["zone1"]["data"]
    assert "raw_data" not in basic["dhw"]["data"]


def test_system_status(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)
    section = report["system_status"]

    assert section["available"]
    assert section["parameter_count"] == 1
    assert section["parameters"][0]["raw_value"] == 325
    assert section["parameters"][0]["value"] == 32.5
    assert section["parameters"][0]["format_hex"] == "0101"


def test_module_status(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)
    section = report["module_status"]

    assert section["available"]
    assert section["parameter_count"] == 1
    assert section["parameters"][0]["id_hex"] == "0100"
    assert section["parameters"][0]["raw_value"] == 325
    assert section["parameters"][0]["value"] == 32.5


def test_configuration_values(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)
    group = report["parameter_groups"][0]
    parameters = group["parameters"]

    assert group["available"]
    assert group["parameter_count"] == 4

    assert parameters[0]["value"] == 32.5
    assert parameters[0]["raw_value"] == 325
    assert parameters[0]["min_value"] == 20.0
    assert parameters[0]["max_value"] == 45.0

    assert parameters[1]["value"] == 0
    assert parameters[1]["has_value"]
    assert not parameters[1]["visible"]
    assert parameters[1]["read_only"]

    assert parameters[2]["data_type_hex"] == "19"
    assert parameters[2]["raw_value"] == 123

    assert parameters[3]["is_enum"]
    assert parameters[3]["enum_dictionary_id"] == 0x23
    assert parameters[3]["value"] == "Curve 1"


def test_dictionary_definitions(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)
    dictionary = report["dictionary"]

    assert dictionary["loaded"]
    assert dictionary["model_id"] == "Test model"
    assert dictionary["firmware_version"] == "1.2.3"
    assert dictionary["language"] == "pl"
    assert dictionary["group_count"] == 2
    assert dictionary["parameter_count"] == 4
    assert dictionary["has_configuration_definitions"]
    assert not dictionary["has_all_parameter_groups"]

    definitions = dictionary["configuration_parameters"]["0"]

    assert len(definitions) == 4
    assert definitions[0]["id_hex"] == "0200"
    assert "value" not in definitions[0]
    assert "raw_value" not in definitions[0]

    assert dictionary["configuration_enums"]["35"][0]["name"] == "Off"
    assert dictionary["configuration_enums"]["35"][1]["name"] == "Curve 1"


def test_hidden_group(client, scheduler, dictionary):
    report = collect_diagnostics(client, scheduler)

    group = report["parameter_groups"][1]

    assert group["index"] == 1
    assert not group["visible"]
    assert not group["available"]


def test_dictionary_without_runtime_values(client, scheduler, dictionary, parameters):
    dictionary.update_parameter_group(0, parameters)

    report = collect_diagnostics(client, scheduler)

    assert report["dictionary"]["parameter_count"] == 4
    assert not report["parameter_groups"][0]["available"]
    assert report["parameter_groups"][0]["parameters"] == []


def test_disconnect_preserves_stale_data(populated_client, scheduler):
    state = populated_client.state

    state.set_disconnected(state.session_id, "Connection lost")

    report = collect_diagnostics(populated_client, scheduler)

    assert not report["connection"]["is_ready"]
    assert report["connection"]["last_error"]["category"] == "connection_lost"

    zone = report["basic_state"]["zone1"]

    assert not zone["available"]
    assert zone["has_data"]
    assert zone["is_stale"]
    assert zone["data"]["target_temperature"] == 30

    group = report["parameter_groups"][0]

    assert group["is_stale"]
    assert group["parameters"][0]["value"] == 32.5


def test_new_session(populated_client, scheduler):
    state = populated_client.state
    old_session = state.session_id

    state.set_disconnected(old_session)
    new_session = state.start_session()

    report = collect_diagnostics(populated_client, scheduler)

    assert new_session > old_session
    assert report["connection"]["session_id"] == new_session
    assert report["connection"]["status"] == "synchronizing"
    assert not report["connection"]["is_ready"]
    assert report["basic_state"]["zone1"]["is_stale"]


def test_section_error(populated_client, scheduler):
    state = populated_client.state

    state.set_section_error("system_status", "Request timed out", state.session_id)

    report = collect_diagnostics(populated_client, scheduler)

    assert not report["system_status"]["available"]
    assert report["system_status"]["is_stale"]
    assert report["system_status"]["last_error"]["category"] == "timeout"
    assert report["module_status"]["available"]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Request timeout", "timeout"),
        ("Request timed out", "timeout"),
        ("Authentication failed", "authentication"),
        ("Invalid key", "authentication"),
        ("Connection lost", "connection_lost"),
        ("Disconnected", "connection_lost"),
        ("Connection reset", "connection_lost"),
        ("Connection refused", "connection_refused"),
        ("Device not ready", "not_ready"),
        ("Inactive session", "not_ready"),
        ("Request cancelled", "cancelled"),
        ("Request canceled", "cancelled"),
        ("Invalid response", "invalid_response"),
        ("Invalid payload", "invalid_response"),
        ("Incomplete response", "invalid_response"),
        ("Confirmation failed", "confirmation_failed"),
        ("Not confirmed", "confirmation_failed"),
        ("Queue is not running", "queue_stopped"),
        ("Queue stopped", "queue_stopped"),
        ("Unexpected failure", "unknown"),
    ],
)
def test_error_classification(message, expected):
    assert _error_info(message) == {"category": expected}


def test_no_error():
    assert _error_info(None) is None


def test_error_privacy():
    message = f"Timeout {DEVICE_ID} {LOCAL_KEY} {HOST} {PRIVATE_NAME}"

    assert _error_info(message) == {"category": "timeout"}


def test_sensitive_data_not_exported(populated_client, scheduler):
    state = populated_client.state

    state.set_disconnected(
        state.session_id,
        f"Connection lost {DEVICE_ID} {LOCAL_KEY} {HOST} {PRIVATE_NAME}",
    )

    report = collect_diagnostics(populated_client, scheduler)
    serialized = json.dumps(report)

    for secret in (DEVICE_ID, LOCAL_KEY, HOST, PRIVATE_NAME, RAW_DATA.decode()):
        assert secret not in serialized

    assert '"local_key"' not in serialized
    assert '"device_id"' not in serialized
    assert '"ip_address"' not in serialized
    assert '"raw_data"' not in serialized


def test_scheduler_sections(client, scheduler):
    report = collect_diagnostics(client, scheduler)
    refreshes = report["scheduler"]["refreshes"]

    assert len(refreshes) == 3

    assert {item["section"]: item["interval"] for item in refreshes} == {
        "system_status": 60.0,
        "module_status": 60.0,
        "parameter_group:0": 600.0,
    }


def test_disabled_scheduler_sections(client):
    scheduler = HeatmiScheduler(
        client,
        HeatmiSchedulerConfig(
            system_status_interval=0,
            module_status_interval=0,
            main_parameters_interval=0,
        ),
    )

    report = collect_diagnostics(client, scheduler)

    for refresh in report["scheduler"]["refreshes"]:
        assert not refresh["enabled"]
        assert refresh["seconds_until_refresh"] is None


@pytest.mark.parametrize("in_progress", [True, False])
def test_manual_refresh(client, scheduler, in_progress):
    client._parameter_refresh_in_progress = in_progress

    report = collect_diagnostics(client, scheduler)

    assert report["manual_refresh"]["in_progress"] is in_progress


def test_idle_queue(client, scheduler):
    report = collect_diagnostics(client, scheduler)
    queue = report["request_queue"]

    assert not queue["is_running"]
    assert not queue["is_busy"]
    assert queue["is_idle"]
    assert queue["pending_count"] == 0
    assert queue["active_request"] is None
    assert queue["pending_requests"] == []

    assert queue["statistics"] == {
        "submitted": 0,
        "completed": 0,
        "failed": 0,
        "cancelled": 0,
        "timed_out": 0,
        "deduplicated": 0,
        "max_pending_count": 0,
    }


@pytest.mark.asyncio
async def test_active_and_pending_requests(client, scheduler):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def active_operation():
        entered.set()
        await release.wait()

    async def pending_operation():
        return 123

    await client.queue.start()

    active = asyncio.create_task(
        client.queue.execute(
            PRIVATE_NAME,
            active_operation,
            HeatmiRequestPriority.BACKGROUND,
        )
    )

    pending = None

    try:
        await asyncio.wait_for(entered.wait(), 2)

        pending = asyncio.create_task(
            client.queue.execute(
                LOCAL_KEY,
                pending_operation,
                HeatmiRequestPriority.CONTROL,
            )
        )

        await asyncio.sleep(0)

        report = collect_diagnostics(client, scheduler)
        queue = report["request_queue"]

        assert queue["is_running"]
        assert queue["is_busy"]
        assert not queue["is_idle"]
        assert queue["pending_count"] == 1
        assert queue["active_request"]["priority"] == "BACKGROUND"
        assert queue["pending_requests"][0]["priority"] == "CONTROL"

        serialized = json.dumps(report)

        assert PRIVATE_NAME not in serialized
        assert LOCAL_KEY not in serialized

        release.set()

        await asyncio.wait_for(active, 2)
        assert await asyncio.wait_for(pending, 2) == 123

        report = collect_diagnostics(client, scheduler)

        assert report["request_queue"]["statistics"]["completed"] == 2

    finally:
        release.set()

        await client.queue.stop()

        tasks = [active]

        if pending is not None:
            tasks.append(pending)

        await asyncio.gather(*tasks, return_exceptions=True)


def test_diagnostics_does_not_read_device(populated_client, scheduler, monkeypatch):
    methods = (
        "read_system_status",
        "read_module_status",
        "read_parameter_group",
        "refresh_all_parameter_groups",
    )

    mocks = []

    for name in methods:
        mock = AsyncMock()
        monkeypatch.setattr(populated_client, name, mock)
        mocks.append(mock)

    populated_client.device.reset_mock()

    collect_diagnostics(populated_client, scheduler)

    for mock in mocks:
        mock.assert_not_called()

    assert populated_client.device.mock_calls == []


def test_diagnostics_does_not_modify_state(populated_client, scheduler):
    state = populated_client.state

    before = (
        state.session_id,
        state.connection_status,
        state.zone1,
        state.zone2,
        state.dhw,
        state.system_status,
        state.module_status,
        dict(state.parameter_groups),
    )

    collect_diagnostics(populated_client, scheduler)

    after = (
        state.session_id,
        state.connection_status,
        state.zone1,
        state.zone2,
        state.dhw,
        state.system_status,
        state.module_status,
        dict(state.parameter_groups),
    )

    assert before == after


def test_report_is_independent(populated_client, scheduler):
    report = collect_diagnostics(populated_client, scheduler)

    report["parameter_groups"][0]["parameters"][0]["value"] = 999

    next_report = collect_diagnostics(populated_client, scheduler)

    assert next_report["parameter_groups"][0]["parameters"][0]["value"] == 32.5


@pytest.mark.parametrize(("name", "kind"), [
    ("configuration", "configuration"),
    ("system_status", "system_status"),
    ("module_status", "module_status"),
    ("parameter_group:0", "parameter_group"),
    ("parameter_group:255", "parameter_group"),
    ("parameter_group:256", "unknown"),
    ("control:dhw", "control:dhw"),
    ("control:zone:1", "control:zone:1"),
    ("control:zone:2", "control:zone:2"),
    ("control:parameter:01B5", "control:parameter"),
    ("control:parameter:01B5 secret", "unknown"),
    (LOCAL_KEY, "unknown"),
])
def test_request_kind(name, kind):
    assert _request_kind(name) == kind


@pytest.mark.parametrize("secret", [DEVICE_ID, LOCAL_KEY, HOST, PRIVATE_NAME, "extra-private-name"])
def test_dictionary_text_redaction(populated_client, scheduler, dictionary, secret):
    dictionary.model_id = f"Model {secret}"
    dictionary.error_descriptions[1] = f"Error {secret}"
    dictionary.system_status.enums[1] = f"Enum {secret}"
    report = collect_diagnostics(populated_client, scheduler, sensitive_values=("extra-private-name",))
    assert secret not in json.dumps(report)
    assert report["dictionary"]["model_id"] == "[REDACTED]"
    assert dictionary.model_id == f"Model {secret}"


def test_private_byte_key(populated_client, scheduler, dictionary):
    populated_client.device._local_key = b"abcdefghijklmnop"
    dictionary.firmware_version = "Version abcdefghijklmnop"
    report = collect_diagnostics(populated_client, scheduler)
    assert report["dictionary"]["firmware_version"] == "[REDACTED]"
