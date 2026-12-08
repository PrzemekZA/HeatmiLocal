"""Home Assistant defrost entity discovery, attribution and lifecycle."""

import base64

import pytest

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.helpers import entity_registry as er

from test_ha_entities import get_entity_id, setup_entry


SECTIONS = ((106, "zone1"), (108, "zone2"), (110, "dhw"))


def report(client, dps, enabled, heating, flag, size=244):
    data = bytearray(size)
    data[0x05] = enabled
    data[0x51] = heating
    if size > 0x57:
        data[0x57] = flag
    client._on_dps({"dps": {str(dps): base64.b64encode(data).decode("ascii")}})


@pytest.fixture
async def defrost_entry(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data
    session = coordinator.state.start_session()
    for dps, _ in SECTIONS:
        report(coordinator.client, dps, 1, 1, 0)
    coordinator.state.set_ready(session)
    await hass.async_block_till_done()
    return entry


def entity_id(hass, entry, section):
    return get_entity_id(hass, entry, "binary_sensor", f"{section}_defrost")


@pytest.mark.parametrize("dps,section", SECTIONS)
async def test_defrost_entity_states(hass, defrost_entry, dps, section):
    eid = entity_id(hass, defrost_entry, section)
    assert eid is not None
    entity = er.async_get(hass).async_get(eid)
    assert entity.disabled_by is None
    client = defrost_entry.runtime_data.client

    for enabled, heating, flag, expected in (
        (1, 1, 0, "off"), (1, 1, 1, "on"), (0, 1, 1, "off"),
        (1, 0, 1, "off"), (1, 1, 1, "on"), (1, 1, 255, "unavailable"),
        (255, 1, 1, "unavailable"), (1, 255, 1, "unavailable"),
        (1, 1, 0, "off"),
    ):
        report(client, dps, enabled, heating, flag)
        await hass.async_block_till_done()
        assert hass.states.get(eid).state == expected
        assert entity_id(hass, defrost_entry, section) == eid
    assert hass.states.get(eid).attributes["device_class"] == BinarySensorDeviceClass.RUNNING


async def test_shared_flag_only_attributed_to_heating_sections(hass, defrost_entry):
    client = defrost_entry.runtime_data.client
    for active_section in ("zone1", "zone2", "dhw"):
        for dps, section in SECTIONS:
            report(client, dps, 1, int(section == active_section), 1)
        await hass.async_block_till_done()
        for _, section in SECTIONS:
            assert hass.states.get(entity_id(hass, defrost_entry, section)).state == (
                "on" if section == active_section else "off"
            )


async def test_defrost_late_discovery_and_reconnect(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data
    session = coordinator.state.start_session()
    for dps, _ in SECTIONS:
        report(coordinator.client, dps, 1, 1, 0, size=0x57)
    coordinator.state.set_ready(session)
    await hass.async_block_till_done()
    for _, section in SECTIONS:
        assert entity_id(hass, entry, section) is None
        assert get_entity_id(hass, entry, "binary_sensor", f"{section}_heating_active") is not None

    report(coordinator.client, 110, 1, 1, 1)
    await hass.async_block_till_done()
    eid = entity_id(hass, entry, "dhw")
    assert eid is not None
    assert hass.states.get(eid).state == "on"
    assert entity_id(hass, entry, "zone1") is None

    coordinator.state.set_disconnected(session)
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "unavailable"
    session = coordinator.state.start_session()
    coordinator.state.set_ready(session)
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "unavailable"
    report(coordinator.client, 110, 1, 1, 0)
    await hass.async_block_till_done()
    assert entity_id(hass, entry, "dhw") == eid
    assert hass.states.get(eid).state == "off"
    report(coordinator.client, 110, 1, 1, 1, size=0x57)
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "unavailable"


@pytest.mark.parametrize("dps,section", SECTIONS)
async def test_thermostat_links_actual_defrost_entity(hass, defrost_entry, dps, section):
    client = defrost_entry.runtime_data.client
    platform = "water_heater" if section == "dhw" else "climate"
    thermostat_id = get_entity_id(hass, defrost_entry, platform, section)
    eid = entity_id(hass, defrost_entry, section)
    assert thermostat_id is not None and eid is not None
    # Spontaneous reports refresh the registry link after dynamic discovery.
    report(client, dps, 1, 1, 1)
    await hass.async_block_till_done()
    assert hass.states.get(thermostat_id).attributes["defrost_entity_id"] == eid
    assert hass.states.get(eid).state == "on"
    renamed = f"binary_sensor.custom_{section}_defrost"
    er.async_get(hass).async_update_entity(eid, new_entity_id=renamed)
    await hass.async_block_till_done()
    report(client, dps, 1, 1, 0)
    await hass.async_block_till_done()
    assert hass.states.get(thermostat_id).attributes["defrost_entity_id"] == renamed
    assert hass.states.get(renamed).state == "off"
