
"""Home Assistant metadata for Heatmi configuration parameters."""

from dataclasses import dataclass

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTemperature, UnitOfTime

from .heatmi.decoders.configuration import HeatPumpConfigurationParameter


@dataclass(frozen=True, slots=True)
class HeatmiConfigurationSensorUnit:
    """Metadata for a configuration parameter."""

    unit: str | None = None
    device_class: SensorDeviceClass | None = None
    precision: int | None = None


def get_configuration_sensor_unit(parameter: HeatPumpConfigurationParameter) -> HeatmiConfigurationSensorUnit:
    """Return Home Assistant metadata for a configuration parameter."""

    if parameter.is_enum:
        return HeatmiConfigurationSensorUnit(
            device_class=SensorDeviceClass.ENUM,
        )

    match parameter.data_type:

        case 0x01:
            return HeatmiConfigurationSensorUnit(
                unit=UnitOfTemperature.CELSIUS,
                device_class=SensorDeviceClass.TEMPERATURE,
                precision=parameter.precision,
            )

        case 0x0D:
            return HeatmiConfigurationSensorUnit(
                unit=UnitOfTime.HOURS,
                device_class=SensorDeviceClass.DURATION,
                precision=0,
            )

        case 0x0E:
            return HeatmiConfigurationSensorUnit(
                unit=UnitOfTime.MINUTES,
                device_class=SensorDeviceClass.DURATION,
                precision=0,
            )

        case 0x0F:
            return HeatmiConfigurationSensorUnit(
                precision=0,
            )

        case _:
            return HeatmiConfigurationSensorUnit()
