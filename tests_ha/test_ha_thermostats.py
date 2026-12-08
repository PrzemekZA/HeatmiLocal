"""Regression tests for the Heatmi Local thermostats and their frontend API."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import ClimateEntityFeature
from homeassistant.components.water_heater import WaterHeaterEntity
from homeassistant.exceptions import HomeAssistantError

from custom_components.heatmi_local import async_setup
from custom_components.heatmi_local.climate import HeatmiClimateEntity
from custom_components.heatmi_local.heatmi.decoders.basic import HeatingEmitterType
from custom_components.heatmi_local.water_heater import HeatmiWaterHeaterEntity
from test_ha_configuration_select_lifecycle import (
    FLOOR,
    RADIATOR,
    install_dictionary,
    publish_group,
    select_id,
)
from test_ha_entities import create_dhw, create_zone, get_entity_id, publish_basic, setup_entry, start_session


@pytest.fixture
async def thermostats(hass, device_data, runtime_mocks):
    """Use a real client state and resolver, without network communication."""
    entry = await setup_entry(hass, device_data)
    start_session(entry.runtime_data, zone1=create_zone(1), zone2=create_zone(2), dhw=create_dhw())
    install_dictionary(entry)
    publish_group(entry, first=0, second=0)
    await hass.async_block_till_done()
    return entry


@pytest.mark.parametrize("zone_number", [1, 2])
@pytest.mark.parametrize("enabled,active,action", [
    (True, True, "heating"), (True, False, "idle"),
    (False, False, "off"), (False, True, "heating"),
    (True, None, None), (False, None, None),
])
async def test_actual_zone_activity(hass, thermostats, zone_number, enabled, active, action):
    publish_basic(thermostats.runtime_data, **{f"zone{zone_number}": create_zone(zone_number, enabled=enabled, heating_active=active)})
    await hass.async_block_till_done()
    state = hass.states.get(get_entity_id(hass, thermostats, "climate", f"zone{zone_number}"))
    assert state.state == ("heat" if enabled else "off")
    assert state.attributes.get("hvac_action") == action
    assert state.attributes["heating_active"] is active
    assert state.attributes["target_water_temperature"] == 30
    assert state.attributes["heatmi_thermostat"] is True
    assert state.attributes.get("current_temperature") is None


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("active", [False, True, None])
async def test_actual_dhw_activity(hass, thermostats, enabled, active):
    publish_basic(thermostats.runtime_data, dhw=create_dhw(enabled=enabled, heating_active=active))
    await hass.async_block_till_done()
    state = hass.states.get(get_entity_id(hass, thermostats, "water_heater", "dhw"))
    assert state.state == ("on" if enabled else "off")
    assert state.attributes["heating_active"] is active
    assert state.attributes["target_water_temperature"] == 50
    assert state.attributes["current_temperature"] == 43.2
    assert state.attributes["heatmi_thermostat"] is True


@pytest.mark.parametrize("zone_number", [1, 2])
@pytest.mark.parametrize("emitter,options,raw", [
    (HeatingEmitterType.FLOOR_HEATING, FLOOR, 5),
    (HeatingEmitterType.RADIATOR, RADIATOR, 9),
])
async def test_curve_presets_and_select_use_same_state(hass, thermostats, zone_number, emitter, options, raw, monkeypatch):
    coordinator = thermostats.runtime_data
    key = f"zone{zone_number}"
    publish_basic(coordinator, **{key: create_zone(zone_number, heating_emitter_type=emitter)})
    await hass.async_block_till_done()
    entity_id = get_entity_id(hass, thermostats, "climate", key)
    select = select_id(hass, thermostats, zone_number)
    state = hass.states.get(entity_id)
    assert state.attributes["supported_features"] & ClimateEntityFeature.PRESET_MODE
    assert state.attributes["preset_modes"] == options
    assert state.attributes["preset_modes"] == hass.states.get(select).attributes["options"]
    assert state.attributes["preset_mode"] == "OFF"
    assert state.attributes["heating_curve_active"] is False
    command = AsyncMock()
    monkeypatch.setattr(coordinator.client, "set_heating_curve", command)
    await hass.services.async_call("climate", "set_preset_mode", {"entity_id": entity_id, "preset_mode": options[1]}, blocking=True)
    command.assert_awaited_once_with(zone_number, 1 if emitter == HeatingEmitterType.FLOOR_HEATING else 9)
    # The mock command must not change the confirmed value optimistically.
    assert hass.states.get(entity_id).attributes["preset_mode"] == "OFF"
    publish_group(thermostats, **{"first" if zone_number == 1 else "second": raw})
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).attributes["preset_mode"] == hass.states.get(select).state
    assert hass.states.get(entity_id).attributes["heating_curve"] == hass.states.get(select).state
    assert hass.states.get(entity_id).attributes["heating_curve_active"] is True


@pytest.mark.parametrize("zone_number", [1, 2])
async def test_curve_blocks_manual_control_even_before_dps_limits_change(hass, thermostats, zone_number, monkeypatch):
    coordinator = thermostats.runtime_data
    entity = HeatmiClimateEntity(coordinator, thermostats, zone_number)
    entity_id = get_entity_id(hass, thermostats, "climate", f"zone{zone_number}")
    command = AsyncMock()
    monkeypatch.setattr(coordinator.client, "set_zone_temperature", command)
    publish_group(thermostats, **{"first" if zone_number == 1 else "second": 5})
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state.attributes["target_water_temperature"] == 30
    assert state.attributes["manual_temperature_available"] is False
    assert state.attributes["heating_curve_active"] is True
    assert not state.attributes["supported_features"] & ClimateEntityFeature.TARGET_TEMPERATURE
    with pytest.raises(HomeAssistantError, match="Manual temperature adjustment is unavailable"):
        await entity.async_set_temperature(temperature=31)
    command.assert_not_awaited()
    # Disabling the curve does not unlock control until DPS limits permit it.
    publish_basic(coordinator, **{f"zone{zone_number}": create_zone(zone_number, min_temperature=30, max_temperature=30)})
    publish_group(thermostats, first=0, second=0)
    await hass.async_block_till_done()
    assert not entity.manual_temperature_available
    publish_basic(coordinator, **{f"zone{zone_number}": create_zone(zone_number)})
    await hass.async_block_till_done()
    assert entity.manual_temperature_available
    await entity.async_set_temperature(temperature=31)
    command.assert_awaited_once_with(zone_number, 31)


@pytest.mark.parametrize("name", ["H1", "unknown", "", "L99"])
async def test_invalid_curve_rejected(thermostats, monkeypatch, name):
    entity = HeatmiClimateEntity(thermostats.runtime_data, thermostats, 1)
    command = AsyncMock()
    monkeypatch.setattr(thermostats.runtime_data.client, "set_heating_curve", command)
    with pytest.raises(HomeAssistantError, match="Requested heating curve"):
        await entity.async_set_preset_mode(name)
    command.assert_not_awaited()


async def test_hidden_or_stale_curve_not_writable(hass, thermostats, monkeypatch):
    coordinator = thermostats.runtime_data
    entity = HeatmiClimateEntity(coordinator, thermostats, 1)
    command = AsyncMock()
    monkeypatch.setattr(coordinator.client, "set_heating_curve", command)
    install_dictionary(thermostats, flags=0x1000)
    publish_group(thermostats)
    assert entity.preset_modes == []
    with pytest.raises(HomeAssistantError):
        await entity.async_set_preset_mode("L5")
    coordinator.state.set_disconnected(coordinator.state.session_id, "test", reconnecting=True)
    await hass.async_block_till_done()
    assert entity.hvac_action is None
    assert entity.extra_state_attributes["target_water_temperature"] is None
    assert entity.extra_state_attributes["heating_active"] is None
    assert entity.extra_state_attributes["heating_curve_active"] is None
    assert not entity.manual_temperature_available
    with pytest.raises(HomeAssistantError):
        await entity.async_set_preset_mode("L5")
    command.assert_not_awaited()


async def test_temperature_api_matches_home_assistant(thermostats):
    climate = HeatmiClimateEntity(thermostats.runtime_data, thermostats, 1)
    dhw = HeatmiWaterHeaterEntity(thermostats.runtime_data, thermostats)
    for base, entity, target in [(ClimateEntity, climate, 30), (WaterHeaterEntity, dhw, 50)]:
        if hasattr(base, "native_target_temperature"):
            assert entity.native_target_temperature == target
            assert entity.native_temperature_unit == "°C"
            assert "target_temperature" not in type(entity).__dict__
            assert "_attr_temperature_unit" not in type(entity).__dict__
        else:
            assert entity.target_temperature == target
            assert entity.temperature_unit == "°C"
            assert "native_target_temperature" not in type(entity).__dict__


async def test_frontend_registration(monkeypatch):
    from homeassistant.components import frontend, panel_custom

    http = SimpleNamespace(async_register_static_paths=AsyncMock())
    hass = SimpleNamespace(config=SimpleNamespace(components={"frontend"}), http=http)
    register_module = Mock()
    register_panel = AsyncMock()
    monkeypatch.setattr(frontend, "add_extra_js_url", register_module)
    monkeypatch.setattr(panel_custom, "async_register_panel", register_panel)
    from custom_components.heatmi_local import temperature_shortcuts, settings

    setup_shortcuts = Mock()
    setup_settings = Mock()
    monkeypatch.setattr(settings, "async_setup_settings", setup_settings)
    monkeypatch.setattr(temperature_shortcuts, "async_setup_shortcuts", setup_shortcuts)
    assert await async_setup(hass, {})
    setup_shortcuts.assert_called_once_with(hass)
    setup_settings.assert_called_once_with(hass)
    configs = http.async_register_static_paths.await_args.args[0]
    assert len(configs) == 7
    assert {config.url_path for config in configs[1:]} == {
        f"/heatmi_local/icons/{name}.svg" for name in ("floor_heating", "radiator", "dhw", "defrost", "unknown")
    } | {"/heatmi_local/icons/defrost.png"}
    assert all(Path(config.path).is_file() for config in configs)
    assert configs[0].url_path == "/heatmi_local/heatmi-thermostat-card.js"
    assert Path(configs[0].path).is_file()
    register_module.assert_called_once_with(hass, configs[0].url_path)
    assert register_panel.await_args.kwargs["frontend_url_path"] == "heatmi-local"
    assert register_panel.await_args.kwargs["module_url"] == configs[0].url_path


async def test_headless_setup_does_not_require_http():
    assert await async_setup(SimpleNamespace(config=SimpleNamespace(components=set())), {})


@pytest.mark.parametrize("zone_number", [1, 2])
@pytest.mark.parametrize("emitter,expected", [
    (HeatingEmitterType.RADIATOR, "radiator"),
    (HeatingEmitterType.FLOOR_HEATING, "floor_heating"),
    (HeatingEmitterType.CONVECTOR, "convector"),
    (None, None),
])
async def test_emitter_type_attribute(hass, thermostats, zone_number, emitter, expected):
    coordinator = thermostats.runtime_data
    key = f"zone{zone_number}"
    publish_basic(coordinator, **{key: create_zone(zone_number, heating_emitter_type=emitter)})
    await hass.async_block_till_done()
    entity_id = get_entity_id(hass, thermostats, "climate", key)
    assert hass.states.get(entity_id).attributes["heating_emitter_type"] == expected
    coordinator.state.set_disconnected(coordinator.state.session_id, "test", reconnecting=True)
    await hass.async_block_till_done()
    assert HeatmiClimateEntity(coordinator, thermostats, zone_number).extra_state_attributes["heating_emitter_type"] is None
