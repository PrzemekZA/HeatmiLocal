
"""Sensor descriptions for Heatmi status parameters."""

from dataclasses import dataclass

from homeassistant.helpers.entity import EntityCategory


@dataclass(frozen=True, slots=True)
class HeatmiStatusSensorDescription:
    """Description of a Heatmi system status sensor."""

    translation_key: str
    original_name: str
    parameter_format: int
    icon: str | None = None
    entity_category: EntityCategory | None = None
    enum_options: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class HeatmiModuleSensorDescription:
    """Description of a Heatmi module status sensor."""

    translation_key: str
    icon: str | None = None
    entity_category: EntityCategory | None = None
    is_measurement: bool | None = None


SYSTEM_STATUS_DESCRIPTIONS = {
    1: HeatmiStatusSensorDescription(
        translation_key="room_temperature",
        original_name="TR temp. pokojowa",
        parameter_format=0x0101,
        icon="mdi:home-thermometer",
    ),
    2: HeatmiStatusSensorDescription(
        translation_key="outdoor_temperature",
        original_name="TA' temp. otoczenia",
        parameter_format=0x0101,
        icon="mdi:thermometer",
    ),
    3: HeatmiStatusSensorDescription(
        translation_key="system_dhw_temperature",
        original_name="T5 temp. CWU",
        parameter_format=0x0101,
        icon="mdi:water-thermometer",
    ),
    4: HeatmiStatusSensorDescription(
        translation_key="outlet_water_temperature",
        original_name="TWout2_ac temp. wody",
        parameter_format=0x0101,
        icon="mdi:thermometer-water",
    ),
    5: HeatmiStatusSensorDescription(
        translation_key="s3v1_output",
        original_name="Wyjście S3V1",
        parameter_format=0xFFFE,
        icon="mdi:valve",
        entity_category=EntityCategory.DIAGNOSTIC,
        enum_options=("on", "off"),
    ),
    6: HeatmiStatusSensorDescription(
        translation_key="s3v2_output",
        original_name="Wyjście S3V2",
        parameter_format=0xFFFE,
        icon="mdi:valve",
        entity_category=EntityCategory.DIAGNOSTIC,
        enum_options=("on", "off"),
    ),
    7: HeatmiStatusSensorDescription(
        translation_key="s3v3_output",
        original_name="Wyjście S3V3",
        parameter_format=0xFFFE,
        icon="mdi:valve",
        entity_category=EntityCategory.DIAGNOSTIC,
        enum_options=("on", "off"),
    ),
}


MODULE_STATUS_DESCRIPTIONS = {
    0x0145: HeatmiModuleSensorDescription(
        "module_bak_0145", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x0146: HeatmiModuleSensorDescription(
        "main_expansion_valve_position", "mdi:valve",
    ),
    0x0147: HeatmiModuleSensorDescription(
        "secondary_expansion_valve_position", "mdi:valve",
    ),
    0x0148: HeatmiModuleSensorDescription(
        "heat_exchanger_fin_temperature", "mdi:thermometer",
    ),
    0x0149: HeatmiModuleSensorDescription(
        "discharge_temperature", "mdi:thermometer",
    ),
    0x014A: HeatmiModuleSensorDescription(
        "suction_temperature", "mdi:thermometer",
    ),
    0x014B: HeatmiModuleSensorDescription(
        "tv_temperature", "mdi:thermometer",
    ),
    0x014C: HeatmiModuleSensorDescription(
        "module_bak_014c", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x014D: HeatmiModuleSensorDescription(
        "tes_temperature", "mdi:thermometer",
    ),
    0x014E: HeatmiModuleSensorDescription(
        "tcs_temperature", "mdi:thermometer",
    ),
    0x014F: HeatmiModuleSensorDescription(
        "suction_pressure", "mdi:gauge",
    ),
    0x0150: HeatmiModuleSensorDescription(
        "discharge_pressure", "mdi:gauge",
    ),
    0x0151: HeatmiModuleSensorDescription(
        "wssw_eevm_temperature", "mdi:thermometer",
    ),
    0x0152: HeatmiModuleSensorDescription(
        "shpv_eevm_temperature", "mdi:thermometer",
    ),
    0x0153: HeatmiModuleSensorDescription(
        "shsv_eevs_temperature", "mdi:thermometer",
    ),
    0x0154: HeatmiModuleSensorDescription(
        "shpv_eevs_temperature", "mdi:thermometer",
    ),
    0x0155: HeatmiModuleSensorDescription(
        "module_bak_0155", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x0156: HeatmiModuleSensorDescription(
        "module_bak_0156", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x0157: HeatmiModuleSensorDescription(
        "tafd_temperature", "mdi:thermometer",
    ),
    0x0158: HeatmiModuleSensorDescription(
        "compressor_target_speed", "mdi:engine",
    ),
    0x0159: HeatmiModuleSensorDescription(
        "compressor_current_speed", "mdi:engine",
    ),
    0x015A: HeatmiModuleSensorDescription(
        "inverter_output_voltage", "mdi:flash",
    ),
    0x015B: HeatmiModuleSensorDescription(
        "inverter_output_current", "mdi:current-ac",
    ),
    0x015C: HeatmiModuleSensorDescription(
        "subcooling_temperature", "mdi:thermometer",
    ),
    0x015D: HeatmiModuleSensorDescription(
        "inverter_information_code", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x015E: HeatmiModuleSensorDescription(
        "inverter_input_current", "mdi:current-ac",
    ),
    0x015F: HeatmiModuleSensorDescription(
        "inverter_output_power", "mdi:flash",
    ),
    0x0160: HeatmiModuleSensorDescription(
        "fan1_target_speed", "mdi:fan",
    ),
    0x0161: HeatmiModuleSensorDescription(
        "fan1_current_speed", "mdi:fan",
    ),
    0x0162: HeatmiModuleSensorDescription(
        "fan2_target_speed", "mdi:fan",
    ),
    0x0163: HeatmiModuleSensorDescription(
        "fan2_current_speed", "mdi:fan",
    ),
    0x0164: HeatmiModuleSensorDescription(
        "module_bak_0164", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x0165: HeatmiModuleSensorDescription(
        "module_bak_0165", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x0166: HeatmiModuleSensorDescription(
        "trf_gas_temperature", "mdi:thermometer",
    ),
    0x0167: HeatmiModuleSensorDescription(
        "trf_liquid_temperature", "mdi:thermometer",
    ),
    0x0168: HeatmiModuleSensorDescription(
        "inlet_water_temperature", "mdi:thermometer-water",
    ),
    0x0169: HeatmiModuleSensorDescription(
        "outlet_water_temperature_1", "mdi:thermometer-water",
    ),
    0x016A: HeatmiModuleSensorDescription(
        "outlet_water_temperature_2", "mdi:thermometer-water",
    ),
    0x016B: HeatmiModuleSensorDescription(
        "module_ambient_temperature", "mdi:thermometer",
    ),
    0x016C: HeatmiModuleSensorDescription(
        "circulation_pump_target_speed", "mdi:pump",
    ),
    0x016D: HeatmiModuleSensorDescription(
        "water_flow_rate", "mdi:waves-arrow-right",
    ),
    0x016E: HeatmiModuleSensorDescription(
        "circulation_pump_output_pwm", "mdi:pulse",
    ),
    0x016F: HeatmiModuleSensorDescription(
        "circulation_pump_input_pwm", "mdi:pulse",
    ),
    0x0170: HeatmiModuleSensorDescription(
        "circulation_pump_error_code", "mdi:alert-circle-outline",
        EntityCategory.DIAGNOSTIC, False,
    ),
    0x0171: HeatmiModuleSensorDescription(
        "ablt_calib", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC,
    ),
    0x0172: HeatmiModuleSensorDescription(
        "ablt_cur", "mdi:information-outline",
        EntityCategory.DIAGNOSTIC,
    ),
    0x0173: HeatmiModuleSensorDescription(
        "circulation_pump_flow_power", "mdi:pump",
    ),
}
