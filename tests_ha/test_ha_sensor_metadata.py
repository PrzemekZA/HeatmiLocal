
"""Tests for Heatmi sensor metadata and translations."""

import json

from pathlib import Path

import pytest

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.helpers.entity import EntityCategory

from custom_components.heatmi_local.sensor_descriptions import (
    MODULE_STATUS_DESCRIPTIONS,
    SYSTEM_STATUS_DESCRIPTIONS,
)
from custom_components.heatmi_local.sensor_units import (
    MODULE_SENSOR_UNITS,
    get_module_sensor_unit,
)


INTEGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "heatmi_local"
)

TRANSLATION_FILES = (
    "strings.json",
    "translations/en.json",
    "translations/pl.json",
)

BASIC_SENSOR_KEYS = {
    "connection_status",
    "dhw_temperature",
    "zone1_heating_emitter_type",
    "zone2_heating_emitter_type",
}

BINARY_SENSOR_KEYS = {
    "zone1_heating_active",
    "zone2_heating_active",
    "dhw_heating_active",
    "zone1_defrost",
    "zone2_defrost",
    "dhw_defrost",
}

EMITTER_OPTIONS = {
    "radiator",
    "convector",
    "floor_heating",
}

EXPECTED_SENSOR_KEYS = (
    BASIC_SENSOR_KEYS
    | {
        description.translation_key
        for description in SYSTEM_STATUS_DESCRIPTIONS.values()
    }
    | {
        description.translation_key
        for description in MODULE_STATUS_DESCRIPTIONS.values()
    }
)

EXPECTED_UNIT_CODES = {
    0x00,
    0x01,
    0x03,
    0x05,
    0x06,
    0x08,
    0x09,
    0x10,
    0x11,
    0x16,
}


def load_translation(relative_path):
    """Load an integration translation file."""

    path = INTEGRATION_PATH / relative_path

    with path.open(encoding="utf-8") as file:
        return json.load(file)


def collect_leaf_keys(data, prefix=()):
    """Collect all translation paths."""

    result = set()

    for key, value in data.items():

        path = (*prefix, key)

        if isinstance(value, dict):
            result.update(collect_leaf_keys(value, path))
        else:
            result.add(path)

    return result


def assert_nonempty_translations(data):
    """Validate all translation values recursively."""

    assert isinstance(data, dict)
    assert data

    for value in data.values():

        if isinstance(value, dict):
            assert_nonempty_translations(value)
        else:
            assert isinstance(value, str)
            assert value.strip()


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_translation_file_exists(relative_path):

    assert (INTEGRATION_PATH / relative_path).is_file()


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_translation_file_is_valid(relative_path):

    data = load_translation(relative_path)

    assert_nonempty_translations(data)


def test_english_translation_matches_strings():

    assert load_translation("strings.json") == load_translation(
        "translations/en.json"
    )


def test_polish_translation_has_identical_structure():

    english = load_translation("translations/en.json")
    polish = load_translation("translations/pl.json")

    assert collect_leaf_keys(english) == collect_leaf_keys(polish)


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_all_sensor_translations_present(relative_path):

    data = load_translation(relative_path)

    sensors = data["entity"]["sensor"]

    assert set(sensors) == EXPECTED_SENSOR_KEYS

    assert len(sensors) == 58

    for sensor in sensors.values():
        assert sensor["name"].strip()


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_all_binary_sensor_translations_present(relative_path):

    data = load_translation(relative_path)

    sensors = data["entity"]["binary_sensor"]

    assert set(sensors) == BINARY_SENSOR_KEYS

    for sensor in sensors.values():
        assert sensor["name"].strip()


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_climate_translations_present(relative_path):

    data = load_translation(relative_path)

    climate = data["entity"]["climate"]

    assert set(climate) == {"zone1", "zone2"}

    assert climate["zone1"]["name"].strip()
    assert climate["zone2"]["name"].strip()


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_water_heater_translations_present(relative_path):

    data = load_translation(relative_path)

    water_heater = data["entity"]["water_heater"]

    assert set(water_heater) == {"dhw"}

    assert water_heater["dhw"]["name"].strip()

    assert set(water_heater["dhw"]["state"]) == {
        "on",
        "off",
    }


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
@pytest.mark.parametrize("zone_number", [1, 2])
def test_heating_emitter_enum_translations(
    relative_path,
    zone_number,
):
    data = load_translation(relative_path)

    sensor = data["entity"]["sensor"][
        f"zone{zone_number}_heating_emitter_type"
    ]

    assert set(sensor["state"]) == EMITTER_OPTIONS


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
@pytest.mark.parametrize("index", [5, 6, 7])
def test_system_enum_translations(relative_path, index):

    description = SYSTEM_STATUS_DESCRIPTIONS[index]

    data = load_translation(relative_path)

    sensor = data["entity"]["sensor"][
        description.translation_key
    ]

    assert set(sensor["state"]) == set(description.enum_options)

    assert set(sensor["state"]) == {"on", "off"}


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_all_module_translations_present(relative_path):

    data = load_translation(relative_path)

    sensors = data["entity"]["sensor"]

    for description in MODULE_STATUS_DESCRIPTIONS.values():

        assert description.translation_key in sensors

        assert sensors[
            description.translation_key
        ]["name"].strip()


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_all_system_translations_present(relative_path):

    data = load_translation(relative_path)

    sensors = data["entity"]["sensor"]

    for description in SYSTEM_STATUS_DESCRIPTIONS.values():

        assert description.translation_key in sensors

        assert sensors[
            description.translation_key
        ]["name"].strip()


def test_sensor_translation_keys_are_unique():

    keys = [
        *BASIC_SENSOR_KEYS,
        *(
            description.translation_key
            for description in SYSTEM_STATUS_DESCRIPTIONS.values()
        ),
        *(
            description.translation_key
            for description in MODULE_STATUS_DESCRIPTIONS.values()
        ),
    ]

    assert len(keys) == 58

    assert len(keys) == len(set(keys))


def test_all_expected_unit_codes_present():

    assert set(MODULE_SENSOR_UNITS) == EXPECTED_UNIT_CODES


@pytest.mark.parametrize(
    ("unit_code", "expected_unit", "expected_device_class"),
    [
        (0x01, "°C", SensorDeviceClass.TEMPERATURE),
        (0x03, "A", SensorDeviceClass.CURRENT),
        (0x05, "bar", SensorDeviceClass.PRESSURE),
        (0x06, "%", None),
        (0x08, "rps", None),
        (0x09, "rpm", None),
        (0x10, "step", None),
        (0x11, "V", SensorDeviceClass.VOLTAGE),
        (0x16, "L/h", SensorDeviceClass.VOLUME_FLOW_RATE),
    ],
)
def test_known_unit_metadata(
    unit_code,
    expected_unit,
    expected_device_class,
):
    metadata = get_module_sensor_unit(unit_code)

    assert metadata.unit == expected_unit

    assert metadata.device_class == expected_device_class

    assert metadata.state_class == SensorStateClass.MEASUREMENT


def test_unitless_metadata():

    metadata = get_module_sensor_unit(0x00)

    assert metadata.unit is None
    assert metadata.device_class is None
    assert metadata.state_class is None


@pytest.mark.parametrize(
    "unit_code",
    sorted(set(range(256)) - EXPECTED_UNIT_CODES),
)
def test_unknown_unit_metadata(unit_code):

    metadata = get_module_sensor_unit(unit_code)

    assert metadata.unit is None
    assert metadata.device_class is None
    assert metadata.state_class is None


@pytest.mark.parametrize(
    "parameter_id",
    [
        0x0145,
        0x014C,
        0x0155,
        0x0156,
        0x015D,
        0x0164,
        0x0165,
        0x0170,
    ],
)
def test_diagnostic_module_codes_are_not_measurements(parameter_id):

    description = MODULE_STATUS_DESCRIPTIONS[parameter_id]

    assert description.entity_category == EntityCategory.DIAGNOSTIC

    assert description.is_measurement is False


@pytest.mark.parametrize("index", [1, 2, 3, 4])
def test_system_temperature_descriptions(index):

    description = SYSTEM_STATUS_DESCRIPTIONS[index]

    assert description.parameter_format == 0x0101
    assert description.enum_options == ()
    assert description.entity_category is None


@pytest.mark.parametrize("index", [5, 6, 7])
def test_system_output_descriptions(index):

    description = SYSTEM_STATUS_DESCRIPTIONS[index]

    assert description.parameter_format == 0xFFFE

    assert set(description.enum_options) == {"on", "off"}

    assert description.entity_category == EntityCategory.DIAGNOSTIC


@pytest.mark.parametrize(
    "parameter_id",
    sorted(MODULE_STATUS_DESCRIPTIONS),
)
def test_module_description_metadata(parameter_id):

    description = MODULE_STATUS_DESCRIPTIONS[parameter_id]

    assert description.translation_key.strip()

    if description.icon is not None:
        assert description.icon.startswith("mdi:")

    assert description.entity_category in (
        None,
        EntityCategory.DIAGNOSTIC,
    )

    assert description.is_measurement in (
        None,
        True,
        False,
    )


@pytest.mark.parametrize(
    "index",
    sorted(SYSTEM_STATUS_DESCRIPTIONS),
)
def test_system_description_metadata(index):

    description = SYSTEM_STATUS_DESCRIPTIONS[index]

    assert description.translation_key.strip()
    assert description.original_name.strip()

    if description.icon is not None:
        assert description.icon.startswith("mdi:")

    assert description.entity_category in (
        None,
        EntityCategory.DIAGNOSTIC,
    )


def test_no_unsupported_total_state_classes():

    for metadata in MODULE_SENSOR_UNITS.values():

        assert metadata.state_class in (
            None,
            SensorStateClass.MEASUREMENT,
        )



@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_configuration_select_translations(relative_path):
    """Check translated select names without static option translations."""

    selects = load_translation(relative_path)["entity"]["select"]

    assert set(selects) == {"config_01b5", "config_01b7"}

    for description in selects.values():
        assert set(description) == {"name"}
        assert description["name"].strip()


def test_configuration_select_translation_names():
    """Check the English and Polish heating curve names."""

    english = load_translation("translations/en.json")["entity"]["select"]
    polish = load_translation("translations/pl.json")["entity"]["select"]

    assert english["config_01b5"]["name"] == "Zone 1 heating curve"
    assert english["config_01b7"]["name"] == "Zone 2 heating curve"
    assert polish["config_01b5"]["name"] == "Krzywa grzewcza strefy 1"
    assert polish["config_01b7"]["name"] == "Krzywa grzewcza strefy 2"


@pytest.mark.parametrize("relative_path", TRANSLATION_FILES)
def test_refresh_button_translations(relative_path):
    """Check the refresh button translation structure."""

    buttons = load_translation(relative_path)["entity"]["button"]

    assert set(buttons) == {"refresh_parameters"}
    assert set(buttons["refresh_parameters"]) == {"name"}
    assert buttons["refresh_parameters"]["name"].strip()


def test_refresh_button_translation_names():
    """Check the English and Polish refresh button names."""

    english = load_translation("translations/en.json")["entity"]["button"]
    polish = load_translation("translations/pl.json")["entity"]["button"]

    assert english["refresh_parameters"]["name"] == "Refresh configuration parameters"
    assert polish["refresh_parameters"]["name"] == "Odśwież parametry konfiguracyjne"
