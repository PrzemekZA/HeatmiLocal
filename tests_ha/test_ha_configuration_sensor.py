
"""Tests for read-only Heatmi configuration sensors."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory

from custom_components.heatmi_local.configuration_sensor import (
    HeatmiConfigurationSensor,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
)

from test_ha_entities import setup_entry, start_session


PARAMETER_ID = 0x0200
ENUM_DICTIONARY_ID = 0x23


def create_parameter(**changes):
    """Create a sample configuration parameter."""

    parameter = HeatPumpConfigurationParameter(
        group_index=0,
        index=0,
        id=PARAMETER_ID,
        name="Test temperature",
        format=0x0101,
        raw_value=355,
        raw_min_value=200,
        raw_max_value=600,
        value=35.5,
        min_value=20.0,
        max_value=60.0,
        unit="°C",
    )

    return replace(parameter, **changes)


@pytest.fixture
async def configuration_context(hass, device_data, runtime_mocks, monkeypatch):
    """Prepare a configuration sensor test environment."""

    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data
    state = coordinator.state

    start_session(coordinator)

    parameter = create_parameter()

    context = SimpleNamespace(
        entry=entry,
        coordinator=coordinator,
        state=state,
        parameter=parameter,
        group_available=True,
        group_visible=True,
    )

    configuration = HeatPumpConfiguration(
        enum_dictionaries={
            ENUM_DICTIONARY_ID: [
                HeatPumpEnumItem(
                    id=0x2300 + index,
                    dictionary_id=ENUM_DICTIONARY_ID,
                    index=index,
                    name=name,
                )
                for index, name in enumerate(["OFF", "Mode A", "Mode B"])
            ],
        },
    )

    resolver = Mock()

    resolver.dictionary = SimpleNamespace(
        configuration=SimpleNamespace(
            configuration=configuration,
        ),
    )

    resolver.get_parameter_name.side_effect = (
        lambda parameter_id, fallback: fallback
    )

    resolver.get_configuration_enum_name.side_effect = (
        lambda dictionary_id, index, fallback: fallback
    )

    context.resolver = resolver
    context.configuration = configuration

    def get_parameter_by_id(parameter_id, available_only=True):
        """Return the current parameter when available."""

        parameter = context.parameter

        if parameter is None or parameter.id != parameter_id:
            return None

        if available_only and not context.group_available:
            return None

        return parameter

    monkeypatch.setattr(
        type(state),
        "dictionary_resolver",
        property(lambda self: resolver),
    )

    monkeypatch.setattr(state, "get_parameter_by_id", get_parameter_by_id)

    monkeypatch.setattr(
        state,
        "is_parameter_group_visible",
        lambda index: context.group_visible,
    )

    return context


def create_sensor(context, **changes):
    """Create a sensor for the current parameter."""

    context.parameter = create_parameter(**changes)

    return HeatmiConfigurationSensor(
        context.coordinator,
        context.entry,
        context.parameter,
    )


def update_parameter(context, **changes):
    """Simulate a configuration parameter update."""

    context.parameter = replace(context.parameter, **changes)

    return context.parameter


def create_enum_sensor(context, **changes):
    """Create a sample enumeration sensor."""

    values = {
        "name": "Operating mode",
        "format": 0x0043,
        "raw_value": 1,
        "raw_min_value": 0,
        "raw_max_value": 2,
        "value": "Mode A",
        "min_value": "OFF",
        "max_value": "Mode B",
        "unit": "",
    }

    values.update(changes)

    return create_sensor(context, **values)


# ------------------------------------------------------------------
# Initial metadata and identity
# ------------------------------------------------------------------


def test_initial_temperature_sensor(configuration_context):

    sensor = create_sensor(configuration_context)

    assert sensor.available
    assert sensor.native_value == 35.5
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    assert sensor.device_class == SensorDeviceClass.TEMPERATURE
    assert sensor.suggested_display_precision == 1
    assert sensor.state_class is None
    assert sensor.entity_category == EntityCategory.DIAGNOSTIC
    assert sensor.entity_registry_enabled_default
    assert not sensor.should_poll
    assert not sensor.write_supported
    assert not sensor.writable


def test_unique_id(configuration_context):

    context = configuration_context

    sensor = create_sensor(context)

    device_id = context.entry.data["device_id"]

    assert sensor.unique_id == f"{device_id}_config_{PARAMETER_ID:04X}"


def test_parameter_name(configuration_context):

    sensor = create_sensor(configuration_context)

    assert sensor.name == "Test temperature"


def test_read_only_parameter(configuration_context):

    sensor = create_sensor(configuration_context, format=0x0901)

    assert sensor.available
    assert sensor.native_value == 35.5
    assert not sensor.writable
    assert sensor.extra_state_attributes["read_only"] is True


def test_write_not_supported(configuration_context):

    sensor = create_sensor(configuration_context)

    with pytest.raises(HomeAssistantError):
        sensor.ensure_writable()


# ------------------------------------------------------------------
# Numeric values and metadata
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("parameter_format", "value", "unit", "device_class", "precision"),
    [
        (0x0001, 35, UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, 0),
        (0x0101, 35.5, UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, 1),
        (0x0101, -5.5, UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, 1),
        (0x0001, 0, UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, 0),
        (0x000D, 12, UnitOfTime.HOURS, SensorDeviceClass.DURATION, 0),
        (0x000E, 15, UnitOfTime.MINUTES, SensorDeviceClass.DURATION, 0),
        (0x000F, -3, None, None, 0),
        (0x000F, 0, None, None, 0),
        (0x0000, 123, None, None, None),
        (0x001F, 0, None, None, None),
        (0x001F, 12.5, None, None, None),
        (0x001F, "Unknown value", None, None, None),
    ],
)
def test_numeric_and_unknown_values(
    configuration_context,
    parameter_format,
    value,
    unit,
    device_class,
    precision,
):

    sensor = create_sensor(
        configuration_context,
        format=parameter_format,
        value=value,
    )

    assert sensor.available
    assert sensor.native_value == value
    assert sensor.native_unit_of_measurement == unit
    assert sensor.device_class == device_class
    assert sensor.suggested_display_precision == precision
    assert sensor.state_class is None
    assert sensor.options is None


def test_value_update(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    update_parameter(context, raw_value=425, value=42.5)

    assert sensor.available
    assert sensor.native_value == 42.5


def test_precision_update(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    assert sensor.suggested_display_precision == 1

    update_parameter(context, format=0x0001, raw_value=35, value=35)

    assert sensor.available
    assert sensor.native_value == 35
    assert sensor.suggested_display_precision == 0


# ------------------------------------------------------------------
# Availability
# ------------------------------------------------------------------


def test_missing_parameter(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    context.parameter = None

    assert not sensor.available
    assert sensor.native_value is None


def test_missing_value(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    update_parameter(context, value=None)

    assert not sensor.available
    assert sensor.native_value is None


def test_unavailable_group(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    context.group_available = False

    assert not sensor.available
    assert sensor.native_value is None

    context.group_available = True

    assert sensor.available
    assert sensor.native_value == 35.5


def test_hidden_group(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    context.group_visible = False

    assert not sensor.available
    assert sensor.native_value is None

    context.group_visible = True

    assert sensor.available


def test_hidden_parameter(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    update_parameter(context, format=0x0501)

    assert not sensor.available
    assert sensor.native_value is None

    update_parameter(context, format=0x0101)

    assert sensor.available


def test_changed_data_type(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    update_parameter(context, format=0x000D, value=12)

    assert not sensor.available
    assert sensor.native_value is None

    update_parameter(context, format=0x0101, value=35.5)

    assert sensor.available


def test_disconnected(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    context.state.set_disconnected(context.state.session_id)

    assert not sensor.available


# ------------------------------------------------------------------
# Enumeration values
# ------------------------------------------------------------------


def test_enum_metadata(configuration_context):

    sensor = create_enum_sensor(configuration_context)

    assert sensor.available
    assert sensor.device_class == SensorDeviceClass.ENUM
    assert sensor.native_unit_of_measurement is None
    assert sensor.suggested_display_precision is None
    assert sensor.state_class is None
    assert sensor.options == ["OFF", "Mode A", "Mode B"]
    assert sensor.native_value == "Mode A"


@pytest.mark.parametrize(
    ("raw_value", "expected_value"),
    [
        (0, "OFF"),
        (1, "Mode A"),
        (2, "Mode B"),
    ],
)
def test_enum_values(configuration_context, raw_value, expected_value):

    sensor = create_enum_sensor(
        configuration_context,
        raw_value=raw_value,
        value=expected_value,
    )

    assert sensor.available
    assert sensor.native_value == expected_value


def test_enum_update(configuration_context):

    context = configuration_context
    sensor = create_enum_sensor(context)

    update_parameter(context, raw_value=2, value="Mode B")

    assert sensor.available
    assert sensor.native_value == "Mode B"


def test_unknown_enum_value(configuration_context):

    context = configuration_context
    sensor = create_enum_sensor(context)

    update_parameter(context, raw_value=99, value="99")

    assert not sensor.available
    assert sensor.native_value is None

    update_parameter(context, raw_value=0, value="OFF")

    assert sensor.available
    assert sensor.native_value == "OFF"


def test_missing_enum_dictionary(configuration_context):

    context = configuration_context
    sensor = create_enum_sensor(context)

    context.configuration.enum_dictionaries.clear()

    assert not sensor.available
    assert sensor.native_value is None
    assert sensor.options == []


def test_custom_enum_names(configuration_context):

    context = configuration_context
    sensor = create_enum_sensor(context)

    context.resolver.get_configuration_enum_name.side_effect = (
        lambda dictionary_id, index, fallback: (
            "Custom mode" if index == 1 else fallback
        )
    )

    assert sensor.available
    assert sensor.native_value == "Custom mode"
    assert sensor.options == ["OFF", "Custom mode", "Mode B"]


def test_duplicate_enum_names(configuration_context):

    context = configuration_context

    context.resolver.get_configuration_enum_name.side_effect = (
        lambda dictionary_id, index, fallback: "Mode"
    )

    sensor = create_enum_sensor(context)

    assert sensor.available
    assert len(sensor.options) == 3
    assert len(set(sensor.options)) == 3
    assert sensor.native_value == "Mode [0x0001]"


def test_enum_options_not_limited_by_write_range(configuration_context):

    sensor = create_enum_sensor(
        configuration_context,
        raw_max_value=1,
        max_value="Mode A",
        raw_value=2,
        value="Mode B",
    )

    assert sensor.available
    assert sensor.native_value == "Mode B"
    assert sensor.options == ["OFF", "Mode A", "Mode B"]


# ------------------------------------------------------------------
# Dictionary names and stable identity
# ------------------------------------------------------------------


def test_custom_parameter_name(configuration_context):

    context = configuration_context

    context.resolver.get_parameter_name.side_effect = None
    context.resolver.get_parameter_name.return_value = "Custom temperature"

    sensor = create_sensor(context)

    assert sensor.name == "Custom temperature"
    assert sensor.extra_state_attributes["original_name"] == "Test temperature"
    assert sensor.extra_state_attributes["resolved_name"] == "Custom temperature"


@pytest.mark.parametrize("name", [None, "", "   "])
def test_original_name_fallback(configuration_context, name):

    context = configuration_context

    context.resolver.get_parameter_name.side_effect = None
    context.resolver.get_parameter_name.return_value = name

    sensor = create_sensor(context)

    assert sensor.name == "Test temperature"


def test_empty_parameter_name(configuration_context):

    sensor = create_sensor(configuration_context, name="")

    assert sensor.name == f"Configuration parameter {PARAMETER_ID:04X}"


def test_parameter_name_update(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    unique_id = sensor.unique_id

    context.resolver.get_parameter_name.side_effect = None
    context.resolver.get_parameter_name.return_value = "New temperature"

    assert sensor.name == "Test temperature"
    assert sensor.unique_id == unique_id
    assert sensor.extra_state_attributes["resolved_name"] == "New temperature"

    recreated_sensor = HeatmiConfigurationSensor(
        context.coordinator,
        context.entry,
        context.parameter,
    )

    assert recreated_sensor.name == "New temperature"
    assert recreated_sensor.unique_id == unique_id


# ------------------------------------------------------------------
# Duplicate prevention
# ------------------------------------------------------------------


@pytest.mark.parametrize("parameter_id", [0x01B5, 0x01B7])
def test_supported_write_parameter_excluded(configuration_context, parameter_id):

    sensor = create_enum_sensor(
        configuration_context,
        id=parameter_id,
    )

    assert sensor.write_supported
    assert not sensor.available
    assert not sensor.writable
    assert sensor.parameter is None
    assert sensor.native_value is None


@pytest.mark.parametrize("parameter_id", [0x01B4, 0x01B6])
def test_cooling_curve_not_excluded(configuration_context, parameter_id):

    sensor = create_enum_sensor(
        configuration_context,
        id=parameter_id,
    )

    assert sensor.available
    assert not sensor.write_supported
    assert not sensor.writable
    assert sensor.native_value == "Mode A"


# ------------------------------------------------------------------
# Diagnostic attributes
# ------------------------------------------------------------------


def test_numeric_attributes(configuration_context):

    sensor = create_sensor(configuration_context)

    attributes = sensor.extra_state_attributes

    assert attributes["parameter_id"] == "0x0200"
    assert attributes["original_name"] == "Test temperature"
    assert attributes["resolved_name"] == "Test temperature"
    assert attributes["data_type"] == "0x01"
    assert attributes["format"] == "0x0101"
    assert attributes["flags"] == "0x0100"
    assert attributes["group_index"] == 0
    assert attributes["parameter_index"] == 0
    assert attributes["raw_value"] == "0x0163"
    assert attributes["raw_min_value"] == "0x00C8"
    assert attributes["raw_max_value"] == "0x0258"
    assert attributes["min_value"] == 20.0
    assert attributes["max_value"] == 60.0
    assert attributes["precision"] == 1
    assert attributes["visible"] is True
    assert attributes["write_supported"] is False
    assert attributes["writable"] is False


def test_enum_attributes(configuration_context):

    sensor = create_enum_sensor(configuration_context)

    attributes = sensor.extra_state_attributes

    assert attributes["enum_dictionary_id"] == ENUM_DICTIONARY_ID
    assert attributes["reported_option"] == "Mode A"
    assert attributes["known_raw_values"] == [0, 1, 2]


def test_unavailable_attributes(configuration_context):

    context = configuration_context
    sensor = create_sensor(context)

    context.group_available = False

    attributes = sensor.extra_state_attributes

    assert attributes["parameter_id"] == "0x0200"
    assert attributes["original_name"] == "Test temperature"
    assert attributes["writable"] is False
    assert "raw_value" not in attributes
    assert "min_value" not in attributes
    assert "max_value" not in attributes
