
"""Tests for Heatmi basic sensors and heating activity."""

from itertools import product

import pytest

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTemperature
from homeassistant.helpers import entity_registry as er

from custom_components.heatmi_local.heatmi.decoders.basic import HeatingEmitterType

from test_ha_entities import (
    create_dhw,
    create_zone,
    get_entity_id,
    publish_basic,
    setup_entry,
    start_session,
)


BASIC_SENSORS = (
    "dhw_temperature",
    "zone1_heating_emitter_type",
    "zone2_heating_emitter_type",
)

HEATING_SENSORS = (
    "zone1_heating_active",
    "zone2_heating_active",
    "dhw_heating_active",
)


@pytest.fixture
async def sensor_entry(hass, device_data, runtime_mocks):
    """Create an integration with all basic sections."""

    entry = await setup_entry(hass, device_data)

    start_session(
        entry.runtime_data,
        zone1=create_zone(1),
        zone2=create_zone(2),
        dhw=create_dhw(),
    )

    await hass.async_block_till_done()

    return entry


def get_sensor_state(hass, entry, key, platform="sensor"):
    """Return a registered sensor state."""

    entity_id = get_entity_id(hass, entry, platform, key)

    assert entity_id is not None

    state = hass.states.get(entity_id)

    assert state is not None

    return state


async def test_no_basic_sensors_before_data(
    hass,
    device_data,
    runtime_mocks,
):
    entry = await setup_entry(hass, device_data)

    for key in BASIC_SENSORS:
        assert get_entity_id(hass, entry, "sensor", key) is None

    for key in HEATING_SENSORS:
        assert get_entity_id(hass, entry, "binary_sensor", key) is None


async def test_all_basic_sensors_created(hass, sensor_entry):

    for key in BASIC_SENSORS:
        assert get_entity_id(hass, sensor_entry, "sensor", key) is not None

    for key in HEATING_SENSORS:
        assert get_entity_id(hass, sensor_entry, "binary_sensor", key) is not None


async def test_dhw_temperature_metadata(hass, sensor_entry):

    state = get_sensor_state(hass, sensor_entry, "dhw_temperature")

    assert float(state.state) == pytest.approx(43.2)
    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS


@pytest.mark.parametrize(
    "temperature",
    [-5.2, 0.0, 25.3, 43.2, 65.0],
)
async def test_dhw_temperature_update(hass, sensor_entry, temperature):

    publish_basic(
        sensor_entry.runtime_data,
        dhw=create_dhw(current_temperature=temperature),
    )

    await hass.async_block_till_done()

    state = get_sensor_state(hass, sensor_entry, "dhw_temperature")

    assert float(state.state) == pytest.approx(temperature)


async def test_dhw_temperature_when_heating_disabled(hass, sensor_entry):

    publish_basic(
        sensor_entry.runtime_data,
        dhw=create_dhw(
            enabled=False,
            heating_active=False,
            current_temperature=38.7,
        ),
    )

    await hass.async_block_till_done()

    state = get_sensor_state(hass, sensor_entry, "dhw_temperature")

    assert float(state.state) == pytest.approx(38.7)


@pytest.mark.parametrize("zone_number", [1, 2])
@pytest.mark.parametrize(
    ("emitter_type", "expected"),
    [
        (HeatingEmitterType.RADIATOR, "radiator"),
        (HeatingEmitterType.CONVECTOR, "convector"),
        (HeatingEmitterType.FLOOR_HEATING, "floor_heating"),
    ],
)
async def test_heating_emitter_types(
    hass,
    sensor_entry,
    zone_number,
    emitter_type,
    expected,
):
    publish_basic(
        sensor_entry.runtime_data,
        **{
            f"zone{zone_number}": create_zone(
                zone_number,
                heating_emitter_type=emitter_type,
            )
        },
    )

    await hass.async_block_till_done()

    state = get_sensor_state(
        hass,
        sensor_entry,
        f"zone{zone_number}_heating_emitter_type",
    )

    assert state.state == expected
    assert state.attributes["device_class"] == SensorDeviceClass.ENUM

    assert set(state.attributes["options"]) == {
        "radiator",
        "convector",
        "floor_heating",
    }


@pytest.mark.parametrize("zone_number", [1, 2])
async def test_unknown_emitter_type_not_discovered(
    hass,
    device_data,
    runtime_mocks,
    zone_number,
):
    entry = await setup_entry(hass, device_data)

    start_session(
        entry.runtime_data,
        **{
            f"zone{zone_number}": create_zone(
                zone_number,
                heating_emitter_type=None,
            )
        },
    )

    await hass.async_block_till_done()

    key = f"zone{zone_number}_heating_emitter_type"

    assert get_entity_id(hass, entry, "sensor", key) is None

    publish_basic(
        entry.runtime_data,
        **{f"zone{zone_number}": create_zone(zone_number)},
    )

    await hass.async_block_till_done()

    assert get_sensor_state(hass, entry, key).state == "floor_heating"


@pytest.mark.parametrize("zone_number", [1, 2])
async def test_emitter_type_unavailable_and_restored(
    hass,
    sensor_entry,
    zone_number,
):
    key = f"zone{zone_number}_heating_emitter_type"

    entity_id = get_entity_id(hass, sensor_entry, "sensor", key)

    publish_basic(
        sensor_entry.runtime_data,
        **{
            f"zone{zone_number}": create_zone(
                zone_number,
                heating_emitter_type=None,
            )
        },
    )

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "unavailable"

    publish_basic(
        sensor_entry.runtime_data,
        **{f"zone{zone_number}": create_zone(zone_number)},
    )

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "floor_heating"

    assert get_entity_id(hass, sensor_entry, "sensor", key) == entity_id


async def test_emitter_types_are_independent(hass, sensor_entry):

    publish_basic(
        sensor_entry.runtime_data,
        zone1=create_zone(
            1,
            heating_emitter_type=HeatingEmitterType.RADIATOR,
        ),
        zone2=create_zone(
            2,
            heating_emitter_type=HeatingEmitterType.CONVECTOR,
        ),
    )

    await hass.async_block_till_done()

    assert get_sensor_state(
        hass, sensor_entry, "zone1_heating_emitter_type"
    ).state == "radiator"

    assert get_sensor_state(
        hass, sensor_entry, "zone2_heating_emitter_type"
    ).state == "convector"


@pytest.mark.parametrize(
    ("zone1_active", "zone2_active", "dhw_active"),
    list(product((False, True), repeat=3)),
)
async def test_independent_heating_activity(
    hass,
    sensor_entry,
    zone1_active,
    zone2_active,
    dhw_active,
):
    publish_basic(
        sensor_entry.runtime_data,
        zone1=create_zone(1, heating_active=zone1_active),
        zone2=create_zone(2, heating_active=zone2_active),
        dhw=create_dhw(heating_active=dhw_active),
    )

    await hass.async_block_till_done()

    expected = {
        "zone1_heating_active": zone1_active,
        "zone2_heating_active": zone2_active,
        "dhw_heating_active": dhw_active,
    }

    for key, active in expected.items():

        state = get_sensor_state(
            hass, sensor_entry, key, "binary_sensor"
        )

        assert state.state == ("on" if active else "off")
        assert state.attributes["device_class"] == BinarySensorDeviceClass.HEAT


async def test_inactive_heating_sensors_are_discovered(
    hass,
    device_data,
    runtime_mocks,
):
    entry = await setup_entry(hass, device_data)

    start_session(
        entry.runtime_data,
        zone1=create_zone(1, heating_active=False),
        zone2=create_zone(2, heating_active=False),
        dhw=create_dhw(heating_active=False),
    )

    await hass.async_block_till_done()

    for key in HEATING_SENSORS:

        state = get_sensor_state(hass, entry, key, "binary_sensor")

        assert state.state == "off"


async def test_unknown_heating_activity_not_discovered(
    hass,
    device_data,
    runtime_mocks,
):
    entry = await setup_entry(hass, device_data)

    start_session(
        entry.runtime_data,
        zone1=create_zone(1, heating_active=None),
        zone2=create_zone(2, heating_active=None),
        dhw=create_dhw(heating_active=None),
    )

    await hass.async_block_till_done()

    for key in HEATING_SENSORS:
        assert get_entity_id(hass, entry, "binary_sensor", key) is None

    publish_basic(
        entry.runtime_data,
        zone1=create_zone(1, heating_active=False),
        zone2=create_zone(2, heating_active=False),
        dhw=create_dhw(heating_active=False),
    )

    await hass.async_block_till_done()

    for key in HEATING_SENSORS:

        state = get_sensor_state(hass, entry, key, "binary_sensor")

        assert state.state == "off"


async def test_unknown_heating_activity_becomes_unavailable(
    hass,
    sensor_entry,
):
    publish_basic(
        sensor_entry.runtime_data,
        zone1=create_zone(1, heating_active=None),
        zone2=create_zone(2, heating_active=None),
        dhw=create_dhw(heating_active=None),
    )

    await hass.async_block_till_done()

    for key in HEATING_SENSORS:

        state = get_sensor_state(
            hass, sensor_entry, key, "binary_sensor"
        )

        assert state.state == "unavailable"


async def test_heating_activity_independent_of_enabled_state(
    hass,
    sensor_entry,
):
    publish_basic(
        sensor_entry.runtime_data,
        zone1=create_zone(1, enabled=False, heating_active=True),
        zone2=create_zone(2, enabled=True, heating_active=False),
        dhw=create_dhw(enabled=False, heating_active=True),
    )

    await hass.async_block_till_done()

    assert get_sensor_state(
        hass, sensor_entry, "zone1_heating_active", "binary_sensor"
    ).state == "on"

    assert get_sensor_state(
        hass, sensor_entry, "zone2_heating_active", "binary_sensor"
    ).state == "off"

    assert get_sensor_state(
        hass, sensor_entry, "dhw_heating_active", "binary_sensor"
    ).state == "on"


async def test_all_basic_sensors_enabled_by_default(hass, sensor_entry):

    registry = er.async_get(hass)

    for platform, keys in (
        ("sensor", BASIC_SENSORS),
        ("binary_sensor", HEATING_SENSORS),
    ):

        for key in keys:

            entity_id = get_entity_id(
                hass, sensor_entry, platform, key
            )

            assert entity_id is not None

            entity = registry.async_get(entity_id)

            assert entity is not None
            assert entity.disabled_by is None


async def test_no_duplicate_basic_sensors(hass, sensor_entry):

    registry = er.async_get(hass)

    before = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            registry, sensor_entry.entry_id
        )
    }

    assert len(before) == 10

    for _ in range(5):

        publish_basic(
            sensor_entry.runtime_data,
            zone1=create_zone(1),
            zone2=create_zone(2),
            dhw=create_dhw(),
        )

    await hass.async_block_till_done()

    after = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            registry, sensor_entry.entry_id
        )
    }

    assert before == after


async def test_basic_sensors_disconnect_and_reconnect(
    hass,
    sensor_entry,
):
    coordinator = sensor_entry.runtime_data
    runtime_state = coordinator.state

    entity_ids = {
        (platform, key): get_entity_id(
            hass, sensor_entry, platform, key
        )
        for platform, keys in (
            ("sensor", BASIC_SENSORS),
            ("binary_sensor", HEATING_SENSORS),
        )
        for key in keys
    }

    assert all(entity_ids.values())

    runtime_state.set_disconnected(
        runtime_state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    await hass.async_block_till_done()

    for entity_id in entity_ids.values():
        assert hass.states.get(entity_id).state == "unavailable"

    session_id = runtime_state.start_session()

    publish_basic(
        coordinator,
        zone1=create_zone(1),
        dhw=create_dhw(),
    )

    await hass.async_block_till_done()

    for entity_id in entity_ids.values():
        assert hass.states.get(entity_id).state == "unavailable"

    runtime_state.set_ready(session_id)

    await hass.async_block_till_done()

    for (platform, key), entity_id in entity_ids.items():

        state = hass.states.get(entity_id)

        if key.startswith("zone2"):
            assert state.state == "unavailable"
        else:
            assert state.state != "unavailable"

        assert get_entity_id(
            hass, sensor_entry, platform, key
        ) == entity_id

    publish_basic(coordinator, zone2=create_zone(2))

    await hass.async_block_till_done()

    for entity_id in entity_ids.values():
        assert hass.states.get(entity_id).state != "unavailable"
