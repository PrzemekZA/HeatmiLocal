"""Dictionary-driven names update without reloading registered entities."""

from unittest.mock import AsyncMock

from homeassistant.helpers import entity_registry as er

from custom_components.heatmi_local.const import CONF_DEVICE_ID
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrides as Overrides,
    HeatmiDictionarySection as Section,
)
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver
from test_ha_configuration_select_lifecycle import (
    curve_entry, select_id,  # noqa: F401
)
from test_ha_configuration_sensor_lifecycle import (
    configuration_entry, sensor_id, TEMPERATURE_ID,  # noqa: F401
)
from test_ha_module_status_sensors import (
    module_entry, create_module_parameters, get_module_entity_id,  # noqa: F401
)


async def test_module_live_name(hass, module_entry):  # noqa: F811
    state = module_entry.runtime_data.state
    dictionary = HeatmiDictionary(device_id=module_entry.data[CONF_DEVICE_ID])
    dictionary.update_module_status_definitions({p.id: p.name for p in create_module_parameters()})
    resolver = HeatmiDictionaryResolver(dictionary, Overrides(device_id=dictionary.device_id))
    state.set_dictionary_resolver(resolver)
    await hass.async_block_till_done()
    entity_id = get_module_entity_id(hass, module_entry, 0x016D)
    registry = er.async_get(hass)
    before = registry.async_get(entity_id)
    assert before.original_name == "PUMPf.CUR przepływ wody"
    assert before.translation_key is None
    candidate = resolver.overrides.clone()
    candidate.set_override(Section.MODULE_STATUS_NAMES, Overrides.module_status_key(0x016D), "Mój przepływ")
    resolver.replace_overrides(candidate)
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    after = registry.async_get(entity_id)
    assert after.original_name == "Mój przepływ"
    assert after.unique_id == before.unique_id
    assert hass.states.get(entity_id).attributes["friendly_name"].endswith("Mój przepływ")
    resolver.replace_overrides(Overrides(device_id=dictionary.device_id))
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    assert registry.async_get(entity_id).original_name == before.original_name


async def test_configuration_live_name(hass, configuration_entry):  # noqa: F811
    state = configuration_entry.runtime_data.state
    resolver = state.dictionary_resolver
    registry = er.async_get(hass)
    entity_id = sensor_id(hass, configuration_entry, TEMPERATURE_ID)
    before = registry.async_get(entity_id)
    assert before.original_name == "Configuration temperature"
    candidate = resolver.overrides.clone()
    candidate.set_override(Section.PARAMETER_NAMES, Overrides.parameter_key(TEMPERATURE_ID), "Moja temperatura")
    resolver.replace_overrides(candidate)
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    assert registry.async_get(entity_id).original_name == "Moja temperatura"
    assert registry.async_get(entity_id).unique_id == before.unique_id
    assert hass.states.get(entity_id).attributes["friendly_name"].endswith("Moja temperatura")
    resolver.replace_overrides(Overrides(device_id=resolver.dictionary.device_id))
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    assert registry.async_get(entity_id).original_name == before.original_name


async def test_select_live_name_and_raw_command(hass, curve_entry, monkeypatch):  # noqa: F811
    state = curve_entry.runtime_data.state
    resolver = state.dictionary_resolver
    registry = er.async_get(hass)
    entity_id = select_id(hass, curve_entry)
    before = registry.async_get(entity_id)
    assert before.original_name == "Curve 26"
    assert before.translation_key is None
    candidate = resolver.overrides.clone()
    candidate.set_override(Section.PARAMETER_NAMES, Overrides.parameter_key(0x01B5), "Moja krzywa")
    candidate.set_override(Section.CONFIGURATION_ENUMS, Overrides.configuration_enum_key(0x23, 5), "Krzywa piąta")
    resolver.replace_overrides(candidate)
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    assert registry.async_get(entity_id).original_name == "Moja krzywa"
    assert registry.async_get(entity_id).unique_id == before.unique_id
    assert hass.states.get(entity_id).state == "Krzywa piąta"
    assert "Krzywa piąta" in hass.states.get(entity_id).attributes["options"]
    command = AsyncMock()
    monkeypatch.setattr(curve_entry.runtime_data.client, "set_parameter", command)
    await hass.services.async_call("select", "select_option", {"entity_id": entity_id, "option": "Krzywa piąta"}, blocking=True)
    command.assert_awaited_once_with(0x01B5, 5)
    resolver.replace_overrides(Overrides(device_id=resolver.dictionary.device_id))
    state.notify_dictionary_changed()
    await hass.async_block_till_done()
    assert registry.async_get(entity_id).original_name == before.original_name
    assert hass.states.get(entity_id).state == "L5"
