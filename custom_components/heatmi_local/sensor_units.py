
"""Home Assistant unit mapping for Heatmi sensors."""

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfVolumeFlowRate,
)


@dataclass(frozen=True, slots=True)
class HeatmiSensorUnit:
    """Home Assistant metadata for a protocol unit."""

    unit: str | None = None
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = None


MODULE_SENSOR_UNITS = {
    0x00: HeatmiSensorUnit(),
    0x01: HeatmiSensorUnit(
        unit=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x03: HeatmiSensorUnit(
        unit=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x05: HeatmiSensorUnit(
        unit=UnitOfPressure.BAR,
        device_class=SensorDeviceClass.PRESSURE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x06: HeatmiSensorUnit(
        unit=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x08: HeatmiSensorUnit(
        unit="rps",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x09: HeatmiSensorUnit(
        unit="rpm",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x10: HeatmiSensorUnit(
        unit="step",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x11: HeatmiSensorUnit(
        unit=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    0x16: HeatmiSensorUnit(
        unit=UnitOfVolumeFlowRate.LITERS_PER_HOUR,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
}


def get_module_sensor_unit(unit_code: int) -> HeatmiSensorUnit:
    """Return Home Assistant metadata for a protocol unit code."""

    return MODULE_SENSOR_UNITS.get(unit_code, HeatmiSensorUnit())
