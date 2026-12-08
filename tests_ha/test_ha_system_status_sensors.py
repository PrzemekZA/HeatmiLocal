
"""Tests for Heatmi system status sensors."""

from dataclasses import replace

import pytest

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTemperature
from homeassistant.helpers import entity_registry as er

from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatPumpStatusParameter,
)

from custom_components.heatmi_local.const import CONF_DEVICE_ID
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrides,
    HeatmiDictionarySection,
)
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver

from test_ha_entities import get_entity_id, setup_entry


def create_system_parameters():
    """Create sample system status parameters."""

    return [
        HeatPumpStatusParameter(
            index=1,
            name="TR temp. pokojowa",
            format=0x0101,
            raw_value=0x00D8,
            value=21.6,
            unit="°C",
        ),
        HeatPumpStatusParameter(
            index=2,
            name="TA' temp. otoczenia",
            format=0x0101,
            raw_value=0xFFFA,
            value=-0.6,
            unit="°C",
        ),
        HeatPumpStatusParameter(
            index=3,
            name="T5 temp. CWU",
            format=0x0101,
            raw_value=0x0159,
            value=34.5,
            unit="°C",
        ),
        HeatPumpStatusParameter(
            index=4,
            name="TWout2_ac temp. wody",
            format=0x0101,
            raw_value=0x00FF,
            value=25.5,
            unit="°C",
        ),
        HeatPumpStatusParameter(
            index=5,
            name="Wyjście S3V1",
            format=0xFFFE,
            raw_value=0x0174,
            value="ON",
        ),
        HeatPumpStatusParameter(
            index=6,
            name="Wyjście S3V2",
            format=0xFFFE,
            raw_value=0x0175,
            value="OFF",
        ),
        HeatPumpStatusParameter(
            index=7,
            name="Wyjście S3V3",
            format=0xFFFE,
            raw_value=0x0174,
            value="ON",
        ),
    ]


def publish_system(entry, parameters):
    """Publish system status data in the current session."""

    state = entry.runtime_data.state

    assert state.update_system_status(parameters, state.session_id)


def get_system_entity_id(hass, entry, index):
    """Return the registered system status entity ID."""

    return get_entity_id(hass, entry, "sensor", f"sys_{index:03d}")


def get_system_state(hass, entry, index):
    """Return the Home Assistant system sensor state."""

    entity_id = get_system_entity_id(hass, entry, index)

    assert entity_id is not None

    state = hass.states.get(entity_id)

    assert state is not None

    return state


@pytest.fixture
async def system_entry(hass, device_data, runtime_mocks):
    """Create an integration with system status data."""

    entry = await setup_entry(hass, device_data)

    state = entry.runtime_data.state

    session_id = state.start_session()
    dictionary = HeatmiDictionary(device_id=entry.data[CONF_DEVICE_ID])
    dictionary.update_system_status_definitions(create_system_parameters(), {0x0174: "ON", 0x0175: "OFF"})
    state.set_dictionary_resolver(HeatmiDictionaryResolver(
        dictionary, HeatmiDictionaryOverrides(device_id=dictionary.device_id)
    ))

    publish_system(entry, create_system_parameters())

    state.set_ready(session_id)

    await hass.async_block_till_done()

    return entry


async def test_no_system_sensors_before_data(
    hass,
    device_data,
    runtime_mocks,
):
    entry = await setup_entry(hass, device_data)

    for index in range(1, 8):
        assert get_system_entity_id(hass, entry, index) is None


async def test_all_system_sensors_created(hass, system_entry):

    for index in range(1, 8):
        assert get_system_entity_id(hass, system_entry, index) is not None


@pytest.mark.parametrize(
    ("index", "expected"),
    [
        (1, 21.6),
        (2, -0.6),
        (3, 34.5),
        (4, 25.5),
    ],
)
async def test_system_temperature_values(
    hass,
    system_entry,
    index,
    expected,
):
    state = get_system_state(hass, system_entry, index)

    assert float(state.state) == pytest.approx(expected)


@pytest.mark.parametrize("index", [1, 2, 3, 4])
async def test_system_temperature_metadata(
    hass,
    system_entry,
    index,
):
    state = get_system_state(hass, system_entry, index)

    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS


@pytest.mark.parametrize(
    ("index", "expected"),
    [
        (5, "ON"),
        (6, "OFF"),
        (7, "ON"),
    ],
)
async def test_system_enum_values(
    hass,
    system_entry,
    index,
    expected,
):
    state = get_system_state(hass, system_entry, index)

    assert state.state == expected
    assert state.attributes["device_class"] == SensorDeviceClass.ENUM
    assert set(state.attributes["options"]) == {"ON", "OFF"}


@pytest.mark.parametrize(
    ("value", "raw_value"),
    [
        (-20.5, 0xFF33),
        (-0.1, 0xFFFF),
        (0.0, 0x0000),
        (22.5, 0x00E1),
        (65.0, 0x028A),
    ],
)
async def test_system_temperature_update(
    hass,
    system_entry,
    value,
    raw_value,
):
    parameters = create_system_parameters()

    parameters[0] = replace(
        parameters[0],
        value=value,
        raw_value=raw_value,
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    state = get_system_state(hass, system_entry, 1)

    assert float(state.state) == pytest.approx(value)
    assert state.attributes["raw_value"] == f"0x{raw_value:04X}"


@pytest.mark.parametrize(
    ("value", "raw_value", "expected"),
    [
        ("ON", 0x0174, "ON"),
        ("OFF", 0x0175, "OFF"),
        ("On", 0x0174, "ON"),
        ("Off", 0x0175, "OFF"),
        (" ON ", 0x0174, "ON"),
    ],
)
async def test_system_enum_update(
    hass,
    system_entry,
    value,
    raw_value,
    expected,
):
    parameters = create_system_parameters()

    parameters[4] = replace(
        parameters[4],
        value=value,
        raw_value=raw_value,
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    state = get_system_state(hass, system_entry, 5)

    assert state.state == expected


async def test_unknown_system_enum_value(hass, system_entry):

    parameters = create_system_parameters()

    parameters[4] = replace(
        parameters[4],
        value="0x0199",
        raw_value=0x0199,
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    state = get_system_state(hass, system_entry, 5)

    assert state.state == "0x0199"
    assert state.attributes["raw_value"] == "0x0199"


async def test_system_enum_restored(hass, system_entry):

    parameters = create_system_parameters()

    parameters[4] = replace(
        parameters[4],
        value="0x0199",
        raw_value=0x0199,
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    entity_id = get_system_entity_id(hass, system_entry, 5)

    assert hass.states.get(entity_id).state == "0x0199"

    publish_system(system_entry, create_system_parameters())

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "ON"
    assert get_system_entity_id(hass, system_entry, 5) == entity_id


@pytest.mark.parametrize("index", range(1, 8))
async def test_system_sensors_enabled_by_default(
    hass,
    system_entry,
    index,
):
    registry = er.async_get(hass)

    entity_id = get_system_entity_id(hass, system_entry, index)

    entity = registry.async_get(entity_id)

    assert entity is not None
    assert entity.disabled_by is None


async def test_system_protocol_attributes(hass, system_entry):

    state = get_system_state(hass, system_entry, 2)

    assert state.attributes["parameter_index"] == 2
    assert state.attributes["original_name"] == "TA' temp. otoczenia"
    assert state.attributes["format"] == "0x0101"
    assert state.attributes["raw_value"] == "0xFFFA"


@pytest.mark.parametrize(
    ("parameter_format", "raw_value", "value", "unit"),
    [
        (0x0101, 0xFFCE, -5.0, "°C"),
        (0xFFFE, 0x0200, "CUSTOM", ""),
        (0x0001, 0x0000, 0, ""),
        (0x0002, 0x007B, 123, ""),
    ],
)
async def test_unknown_system_parameter(
    hass,
    system_entry,
    parameter_format,
    raw_value,
    value,
    unit,
):
    parameters = create_system_parameters()

    parameters.append(
        HeatPumpStatusParameter(
            index=8,
            name="Custom system parameter",
            format=parameter_format,
            raw_value=raw_value,
            value=value,
            unit=unit,
        )
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    state = get_system_state(hass, system_entry, 8)

    if isinstance(value, (int, float)):
        assert float(state.state) == pytest.approx(value)
    else:
        assert state.state == value

    assert state.attributes["original_name"] == "Custom system parameter"

    registry = er.async_get(hass)

    entity = registry.async_get(
        get_system_entity_id(hass, system_entry, 8)
    )

    assert entity is not None
    assert entity.disabled_by is None

    if parameter_format == 0x0101:
        assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
        assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS
    else:
        assert "device_class" not in state.attributes
        assert "unit_of_measurement" not in state.attributes
        assert "state_class" not in state.attributes


async def test_no_duplicate_system_sensors(hass, system_entry):

    registry = er.async_get(hass)

    before = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            registry, system_entry.entry_id
        )
    }

    assert len(before) == 9

    for _ in range(5):
        publish_system(system_entry, create_system_parameters())

    await hass.async_block_till_done()

    after = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            registry, system_entry.entry_id
        )
    }

    assert before == after


async def test_missing_system_parameter(hass, system_entry):

    entity_id = get_system_entity_id(hass, system_entry, 7)

    parameters = create_system_parameters()

    publish_system(system_entry, parameters[:6])

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "unavailable"

    for index in range(1, 7):
        assert get_system_state(hass, system_entry, index).state != "unavailable"

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "ON"
    assert get_system_entity_id(hass, system_entry, 7) == entity_id


async def test_system_parameter_name_changed(hass, system_entry):

    parameters = create_system_parameters()

    parameters[0] = replace(
        parameters[0],
        name="Different temperature",
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    assert get_system_state(hass, system_entry, 1).state == "unavailable"

    publish_system(system_entry, create_system_parameters())

    await hass.async_block_till_done()

    assert float(
        get_system_state(hass, system_entry, 1).state
    ) == pytest.approx(21.6)


async def test_system_parameter_format_changed(hass, system_entry):

    parameters = create_system_parameters()

    parameters[0] = replace(
        parameters[0],
        format=0x0001,
        value=216,
        unit="",
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    assert get_system_state(hass, system_entry, 1).state == "unavailable"


async def test_system_parameter_order_changed(hass, system_entry):

    parameters = create_system_parameters()

    parameters[0], parameters[1] = (
        replace(parameters[1], index=1),
        replace(parameters[0], index=2),
    )

    publish_system(system_entry, parameters)

    await hass.async_block_till_done()

    assert get_system_state(hass, system_entry, 1).state == "unavailable"
    assert get_system_state(hass, system_entry, 2).state == "unavailable"

    assert float(
        get_system_state(hass, system_entry, 3).state
    ) == pytest.approx(34.5)


async def test_system_section_error(hass, system_entry):

    state = system_entry.runtime_data.state

    assert state.set_section_error(
        "system_status",
        "System status timeout",
        state.session_id,
    )

    await hass.async_block_till_done()

    for index in range(1, 8):
        assert get_system_state(hass, system_entry, index).state == "unavailable"

    publish_system(system_entry, create_system_parameters())

    await hass.async_block_till_done()

    for index in range(1, 8):
        assert get_system_state(hass, system_entry, index).state != "unavailable"


async def test_system_disconnect_and_reconnect(hass, system_entry):

    state = system_entry.runtime_data.state

    entity_ids = {
        index: get_system_entity_id(hass, system_entry, index)
        for index in range(1, 8)
    }

    state.set_disconnected(
        state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    await hass.async_block_till_done()

    for entity_id in entity_ids.values():
        assert hass.states.get(entity_id).state == "unavailable"

    session_id = state.start_session()

    publish_system(system_entry, create_system_parameters())

    await hass.async_block_till_done()

    for entity_id in entity_ids.values():
        assert hass.states.get(entity_id).state == "unavailable"

    state.set_ready(session_id)

    await hass.async_block_till_done()

    for index, entity_id in entity_ids.items():

        assert hass.states.get(entity_id).state != "unavailable"

        assert get_system_entity_id(
            hass, system_entry, index
        ) == entity_id


async def test_live_dictionary_names_and_enum_values(hass, system_entry):
    state = system_entry.runtime_data.state
    resolver = state.dictionary_resolver
    registry = er.async_get(hass)
    sensor_id = get_system_entity_id(hass, system_entry, 5)
    original_id = registry.async_get(sensor_id).unique_id
    assert registry.async_get(sensor_id).original_name == "Wyjście S3V1"
    assert registry.async_get(sensor_id).translation_key is None
    overrides = resolver.overrides.clone()
    overrides.set_override(HeatmiDictionarySection.SYSTEM_STATUS_NAMES,
                           overrides.system_status_key(5, 0xFFFE), "Zawór testowy")
    overrides.set_override(HeatmiDictionarySection.SYSTEM_STATUS_ENUMS,
                           overrides.system_enum_key(0x0174), "Otwarty")
    resolver.replace_overrides(overrides)
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    assert registry.async_get(sensor_id).original_name == "Zawór testowy"
    assert hass.states.get(sensor_id).attributes["friendly_name"].endswith("Zawór testowy")
    assert hass.states.get(sensor_id).state == "Otwarty"
    assert hass.states.get(sensor_id).attributes["raw_value"] == "0x0174"
    assert set(hass.states.get(sensor_id).attributes["options"]) == {"Otwarty", "OFF"}
    registry.async_update_entity(sensor_id, name="Moja nazwa HA")
    resolver.replace_overrides(HeatmiDictionaryOverrides(device_id=resolver.dictionary.device_id))
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    assert registry.async_get(sensor_id).original_name == "Wyjście S3V1"
    assert registry.async_get(sensor_id).name == "Moja nazwa HA"
    assert registry.async_get(sensor_id).unique_id == original_id
    assert get_system_entity_id(hass, system_entry, 5) == sensor_id
    assert hass.states.get(sensor_id).state == "ON"
