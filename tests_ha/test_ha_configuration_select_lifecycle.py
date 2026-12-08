"""Integration tests for Heatmi configuration selects."""

from unittest.mock import AsyncMock

import pytest

from homeassistant.const import CONF_NAME
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory

from custom_components.heatmi_local.const import CONF_DEVICE_ID
from custom_components.heatmi_local.heatmi.decoders.basic import HeatingEmitterType
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import HeatmiDictionaryOverrides
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver

from test_ha_entities import create_zone, get_entity_id, publish_basic, setup_entry, start_session
from test_ha_sensor_lifecycle import get_registered_ids, publish_all_data


NAMES = ["OFF", *[f"L{i}" for i in range(1, 9)], *[f"H{i}" for i in range(1, 9)], "#9"]
FLOOR = NAMES[:9] + NAMES[17:]
RADIATOR = NAMES[:1] + NAMES[9:]


def parameters(first=5, second=1, first_format=0x43):
    """Build a contiguous synthetic configuration group."""
    items = [
        HeatPumpConfigurationParameter(group_index=0, index=i, id=0x3000 + i, name=f"Parameter {i}", value=0)
        for i in range(29)
    ]
    for index, parameter_id, raw, fmt in ((26, 0x01B5, first, first_format), (28, 0x01B7, second, 0x43)):
        items[index] = HeatPumpConfigurationParameter(
            group_index=0, index=index, id=parameter_id, name=f"Curve {index}",
            format=fmt, raw_value=raw, raw_min_value=0, raw_max_value=17,
            value=NAMES[raw] if 0 <= raw < len(NAMES) else str(raw),
            min_value="OFF", max_value="#9",
        )
    return items


def install_dictionary(entry, flags=0):
    """Install real configuration definitions without live values."""
    device_id = entry.data[CONF_DEVICE_ID]
    dictionary = HeatmiDictionary(device_id=device_id)
    dictionary.update_configuration_definitions(HeatPumpConfiguration(
        groups=[HeatPumpParameterGroup(index=0, id=1, name="Main", flags=flags)],
        enum_dictionaries={0x23: [
            HeatPumpEnumItem(id=0x2300 + i, dictionary_id=0x23, index=i, name=name)
            for i, name in enumerate(NAMES)
        ]},
    ))
    dictionary.update_parameter_group(0, parameters())
    resolver = HeatmiDictionaryResolver(dictionary, HeatmiDictionaryOverrides(device_id=device_id))
    entry.runtime_data.state.set_dictionary_resolver(resolver)


def publish_group(entry, **kwargs):
    """Publish a complete live parameter report."""
    state = entry.runtime_data.state
    assert state.update_parameter_group(0, parameters(**kwargs), state.session_id)


def select_id(hass, entry, zone=1):
    return get_entity_id(hass, entry, "select", "config_01B5" if zone == 1 else "config_01B7")


def publish_curves(entry):
    publish_all_data(entry)
    install_dictionary(entry)
    publish_group(entry)


@pytest.fixture
async def curve_entry(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    publish_curves(entry)
    await hass.async_block_till_done()
    return entry


async def test_discovery(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    start_session(entry.runtime_data, zone1=create_zone(1), zone2=create_zone(2))
    install_dictionary(entry)
    await hass.async_block_till_done()
    assert select_id(hass, entry) is None
    assert select_id(hass, entry, 2) is None
    publish_group(entry, first=0)
    await hass.async_block_till_done()
    assert hass.states.get(select_id(hass, entry)).state == "OFF"
    assert hass.states.get(select_id(hass, entry, 2)).state == "L1"


@pytest.mark.parametrize("first,first_format", [(99, 0x43), (5, 0x443), (5, 0x42)])
async def test_invalid_initial_parameter(hass, device_data, runtime_mocks, first, first_format):
    entry = await setup_entry(hass, device_data)
    start_session(entry.runtime_data, zone1=create_zone(1), zone2=create_zone(2))
    install_dictionary(entry)
    publish_group(entry, first=first, first_format=first_format)
    await hass.async_block_till_done()
    assert select_id(hass, entry) is None
    assert select_id(hass, entry, 2) is not None
    publish_group(entry)
    await hass.async_block_till_done()
    assert hass.states.get(select_id(hass, entry)).state == "L5"


async def test_hidden_group(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    start_session(entry.runtime_data, zone1=create_zone(1), zone2=create_zone(2))
    install_dictionary(entry, flags=0x1000)
    publish_group(entry)
    await hass.async_block_till_done()
    assert select_id(hass, entry) is None
    assert select_id(hass, entry, 2) is None
    install_dictionary(entry)
    await hass.async_block_till_done()
    assert select_id(hass, entry) is not None


async def test_registration(hass, curve_entry):
    registry = er.async_get(hass)
    ids = get_registered_ids(hass, curve_entry)
    assert len(ids) == 74
    entries = er.async_entries_for_config_entry(registry, curve_entry.entry_id)
    assert len(entries) == 74
    assert len({entity.unique_id for entity in entries}) == 74
    assert sum(entity.entity_id.startswith("sensor.") for entity in entries) == 65
    assert sum(entity.entity_id.startswith("select.") for entity in entries) == 2
    assert sum(entity.entity_id.startswith("button.") for entity in entries) == 1
    for parameter in parameters():
        key = f"config_{parameter.id:04X}"
        sensor = get_entity_id(hass, curve_entry, "sensor", key)
        select = get_entity_id(hass, curve_entry, "select", key)
        if parameter.id in (0x01B5, 0x01B7):
            assert sensor is None
            assert select is not None
        else:
            assert sensor is not None
            assert select is None
            assert hass.states.get(sensor).state == "0"
    for zone, key in ((1, "config_01B5"), (2, "config_01B7")):
        entity_id = select_id(hass, curve_entry, zone)
        entity = registry.async_get(entity_id)
        assert entity.unique_id == f"{curve_entry.data[CONF_DEVICE_ID]}_{key}"
        assert entity.entity_category == EntityCategory.CONFIG
        assert entity.disabled_by is None
        assert entity.device_id == registry.async_get(get_entity_id(hass, curve_entry, "climate", "zone1")).device_id
        assert hass.states.get(entity_id).attributes["options"] == FLOOR
        assert hass.states.get(entity_id).attributes["friendly_name"].endswith(f"Curve {26 if zone == 1 else 28}")


async def test_external_updates(hass, curve_entry):
    before = get_registered_ids(hass, curve_entry)
    for _ in range(3):
        publish_group(curve_entry, first=8, second=0)
        await hass.async_block_till_done()
    assert hass.states.get(select_id(hass, curve_entry)).state == "L8"
    assert hass.states.get(select_id(hass, curve_entry, 2)).state == "OFF"
    assert get_registered_ids(hass, curve_entry) == before


async def test_dynamic_options(hass, curve_entry):
    publish_basic(curve_entry.runtime_data, zone1=create_zone(1, heating_emitter_type=HeatingEmitterType.RADIATOR))
    publish_group(curve_entry, first=11)
    await hass.async_block_till_done()
    first = hass.states.get(select_id(hass, curve_entry))
    assert first.state == "H3"
    assert first.attributes["options"] == RADIATOR
    assert hass.states.get(select_id(hass, curve_entry, 2)).attributes["options"] == FLOOR


@pytest.mark.parametrize("zone,parameter_id,option,raw", [(1, 0x01B5, "L6", 6), (2, 0x01B7, "OFF", 0)])
async def test_service(hass, curve_entry, monkeypatch, zone, parameter_id, option, raw):
    entity_id = select_id(hass, curve_entry, zone)
    before = hass.states.get(entity_id).state
    command = AsyncMock()
    monkeypatch.setattr(curve_entry.runtime_data.client, "set_parameter", command)
    await hass.services.async_call("select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True)
    command.assert_awaited_once_with(parameter_id, raw)
    assert hass.states.get(entity_id).state == before
    publish_group(curve_entry, **({"first": raw} if zone == 1 else {"second": raw}))
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == option


async def test_group_error_and_recovery(hass, curve_entry):
    state = curve_entry.runtime_data.state
    before = get_registered_ids(hass, curve_entry)
    assert state.set_section_error(state.parameter_group_section(0), "Timeout", state.session_id)
    await hass.async_block_till_done()
    for zone in (1, 2):
        assert hass.states.get(select_id(hass, curve_entry, zone)).state == "unavailable"
    assert hass.states.get(get_entity_id(hass, curve_entry, "climate", "zone1")).state != "unavailable"
    publish_group(curve_entry)
    await hass.async_block_till_done()
    assert hass.states.get(select_id(hass, curve_entry)).state == "L5"
    assert get_registered_ids(hass, curve_entry) == before


async def test_reconnect(hass, curve_entry):
    state = curve_entry.runtime_data.state
    before = get_registered_ids(hass, curve_entry)
    old_session = state.session_id
    assert state.set_disconnected(old_session)
    await hass.async_block_till_done()
    assert hass.states.get(select_id(hass, curve_entry)).state == "unavailable"
    start_session(curve_entry.runtime_data, zone1=create_zone(1), zone2=create_zone(2))
    assert not state.update_parameter_group(0, parameters(), old_session)
    await hass.async_block_till_done()
    assert hass.states.get(select_id(hass, curve_entry)).state == "unavailable"
    publish_group(curve_entry)
    await hass.async_block_till_done()
    assert hass.states.get(select_id(hass, curve_entry)).state == "L5"
    assert get_registered_ids(hass, curve_entry) == before


async def test_hidden_parameter_recovery(hass, curve_entry):
    entity_id = select_id(hass, curve_entry)
    publish_group(curve_entry, first_format=0x443)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unavailable"
    assert hass.states.get(select_id(hass, curve_entry, 2)).state == "L1"
    publish_group(curve_entry)
    await hass.async_block_till_done()
    assert select_id(hass, curve_entry) == entity_id
    assert hass.states.get(entity_id).state == "L5"


async def test_reload_and_unload(hass, curve_entry):
    before = get_registered_ids(hass, curve_entry)
    old = curve_entry.runtime_data
    count = len(old._listeners)
    assert await hass.config_entries.async_reload(curve_entry.entry_id)
    assert not old._listeners
    publish_curves(curve_entry)
    await hass.async_block_till_done()
    assert get_registered_ids(hass, curve_entry) == before
    coordinator = curve_entry.runtime_data
    assert len(coordinator._listeners) == count
    assert await hass.config_entries.async_unload(curve_entry.entry_id)
    await hass.async_block_till_done()
    assert not coordinator._listeners


async def test_two_devices(hass, curve_entry, device_data):
    data = dict(device_data)
    data.update({CONF_DEVICE_ID: "heatmi-test-002", CONF_NAME: "Heatmi Second"})
    second = await setup_entry(hass, data)
    publish_curves(second)
    publish_group(second, first=7)
    await hass.async_block_till_done()
    first_id = select_id(hass, curve_entry)
    second_id = select_id(hass, second)
    assert first_id != second_id
    assert hass.states.get(first_id).state == "L5"
    assert hass.states.get(second_id).state == "L7"
