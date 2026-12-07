
"""Tests for Heatmi configuration sensor metadata."""

import pytest

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTemperature, UnitOfTime

from custom_components.heatmi_local.configuration_sensor_units import (
    HeatmiConfigurationSensorUnit,
    get_configuration_sensor_unit,
)
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfigurationParameter,
)


def create_parameter(parameter_format: int) -> HeatPumpConfigurationParameter:
    """Create a configuration parameter with the specified format."""

    return HeatPumpConfigurationParameter(
        group_index=0,
        index=0,
        id=0x0100,
        name="Test parameter",
        format=parameter_format,
    )


@pytest.mark.parametrize(
    ("parameter_format", "expected_precision"),
    [
        (0x0001, 0),
        (0x0101, 1),
        (0x0401, 0),
        (0x0501, 1),
        (0x0801, 0),
        (0x0901, 1),
        (0x0C01, 0),
        (0x0D01, 1),
    ],
)
def test_temperature_metadata(parameter_format, expected_precision):
    """Temperature metadata should respect the precision flag."""

    parameter = create_parameter(parameter_format)

    metadata = get_configuration_sensor_unit(parameter)

    assert metadata.unit == UnitOfTemperature.CELSIUS
    assert metadata.device_class == SensorDeviceClass.TEMPERATURE
    assert metadata.precision == expected_precision


@pytest.mark.parametrize(
    ("data_type", "expected_unit"),
    [
        (0x0D, UnitOfTime.HOURS),
        (0x0E, UnitOfTime.MINUTES),
    ],
)
@pytest.mark.parametrize(
    "flags",
    [0x0000, 0x0100, 0x0400, 0x0800, 0x0D00],
)
def test_duration_metadata(data_type, expected_unit, flags):
    """Duration parameters should use whole hours or minutes."""

    parameter = create_parameter(flags | data_type)

    metadata = get_configuration_sensor_unit(parameter)

    assert metadata.unit == expected_unit
    assert metadata.device_class == SensorDeviceClass.DURATION
    assert metadata.precision == 0


@pytest.mark.parametrize(
    "flags",
    [0x0000, 0x0100, 0x0400, 0x0800, 0x0D00],
)
def test_signed_integer_metadata(flags):
    """Signed integer parameters should not have an assumed unit."""

    parameter = create_parameter(flags | 0x0F)

    metadata = get_configuration_sensor_unit(parameter)

    assert metadata.unit is None
    assert metadata.device_class is None
    assert metadata.precision == 0


@pytest.mark.parametrize("data_type", range(0x20, 0x100))
def test_enum_metadata(data_type):
    """Every enumeration type should use the ENUM device class."""

    parameter = create_parameter(data_type)

    metadata = get_configuration_sensor_unit(parameter)

    assert metadata.unit is None
    assert metadata.device_class == SensorDeviceClass.ENUM
    assert metadata.precision is None


@pytest.mark.parametrize(
    "data_type",
    [
        data_type
        for data_type in range(0x20)
        if data_type not in (0x01, 0x0D, 0x0E, 0x0F)
    ],
)
def test_unknown_type_metadata(data_type):
    """Unknown types should not receive invented metadata."""

    parameter = create_parameter(data_type)

    metadata = get_configuration_sensor_unit(parameter)

    assert metadata.unit is None
    assert metadata.device_class is None
    assert metadata.precision is None


@pytest.mark.parametrize(
    "data_type",
    [0x00, 0x01, 0x0D, 0x0E, 0x0F, 0x20, 0x43, 0xFF],
)
@pytest.mark.parametrize(
    "flags",
    [0x0400, 0x0800, 0x0C00],
)
def test_visibility_and_read_only_flags(data_type, flags):
    """Visibility and write permission should not affect metadata."""

    original = create_parameter(data_type)
    modified = create_parameter(data_type | flags)

    assert get_configuration_sensor_unit(original) == get_configuration_sensor_unit(modified)


def test_default_metadata():
    """Default metadata should not assume any unit or device class."""

    metadata = HeatmiConfigurationSensorUnit()

    assert metadata.unit is None
    assert metadata.device_class is None
    assert metadata.precision is None


def test_metadata_does_not_modify_parameter():
    """Metadata resolution should not modify decoded parameters."""

    parameter = HeatPumpConfigurationParameter(
        group_index=0,
        index=0,
        id=0x0100,
        name="Temperature",
        format=0x0101,
        raw_value=355,
        raw_min_value=200,
        raw_max_value=600,
        value=35.5,
        min_value=20.0,
        max_value=60.0,
        unit="°C",
    )

    metadata = get_configuration_sensor_unit(parameter)

    assert metadata.precision == 1
    assert parameter.raw_value == 355
    assert parameter.value == 35.5
    assert parameter.min_value == 20.0
    assert parameter.max_value == 60.0
    assert parameter.unit == "°C"
