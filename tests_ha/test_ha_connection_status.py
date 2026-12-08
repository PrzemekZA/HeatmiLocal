"""Connection status remains readable independently of the heat pump data."""

from homeassistant.components.sensor import SensorDeviceClass

from custom_components.heatmi_local.heatmi.state import HeatmiConnectionStatus

from test_ha_entities import create_dhw, create_zone, get_entity_id, publish_basic, setup_entry


async def test_connection_status_lifecycle(hass, device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    coordinator = entry.runtime_data
    state = coordinator.state
    entity_id = get_entity_id(hass, entry, "sensor", "connection_status")
    assert entity_id is not None

    async def check(value, stale=()):
        await hass.async_block_till_done()
        entity = hass.states.get(entity_id)
        assert entity is not None and entity.state == value
        assert entity.attributes["device_class"] == SensorDeviceClass.ENUM
        assert set(entity.attributes["options"]) == {status.value for status in HeatmiConnectionStatus}
        assert entity.attributes["heatmi_connection_status"] is True
        assert tuple(entity.attributes["stale_sections"]) == stale

    await check("disconnected")
    state.set_connecting()
    await check("connecting")
    session = state.start_session()
    await check("synchronizing")
    publish_basic(coordinator, zone1=create_zone(1), dhw=create_dhw())
    state.set_ready(session)
    await check("connected")
    state.set_section_error("zone1", "Basic DPS report timeout.", session)
    await check("connected", ("zone1",))
    publish_basic(coordinator, zone1=create_zone(1))
    await check("connected")
    state.set_disconnected(session, "Connection lost", reconnecting=True)
    await check("reconnecting")
    session = state.start_session()
    await check("synchronizing")
    state.set_connection_failure(session, HeatmiConnectionStatus.AUTHENTICATION_FAILED, "Authentication failed")
    await check("authentication_failed")
    session = state.start_session()
    state.set_connection_failure(session, HeatmiConnectionStatus.UNSUPPORTED_DEVICE, "Unsupported device")
    await check("unsupported_device")
    state.set_disconnected(session)
    await check("disconnected")


async def test_watchdog_invalidates_only_stale_section_entities(hass, device_data, runtime_mocks):
    from time import monotonic

    from test_ha_defrost import report

    entry = await setup_entry(hass, device_data)
    client = entry.runtime_data.client
    session = client.state.start_session()
    for dps in (106, 108, 110):
        report(client, dps, 1, 1, 1)
    client.state.set_ready(session)
    await hass.async_block_till_done()

    thermostat = get_entity_id(hass, entry, "climate", "zone1")
    heating = get_entity_id(hass, entry, "binary_sensor", "zone1_heating_active")
    defrost = get_entity_id(hass, entry, "binary_sensor", "zone1_defrost")
    other = get_entity_id(hass, entry, "binary_sensor", "dhw_defrost")
    status = get_entity_id(hass, entry, "sensor", "connection_status")
    assert all((thermostat, heating, defrost, other, status))
    assert hass.states.get(defrost).state == "on"
    client._basic_report_times["zone1"] = (session, monotonic() - client.BASIC_REPORT_TIMEOUT)
    client._expire_basic_reports(session)
    await hass.async_block_till_done()
    for entity_id in (thermostat, heating, defrost):
        assert hass.states.get(entity_id).state == "unavailable"
    assert hass.states.get(other).state == "on"
    assert hass.states.get(status).state == "connected"
    assert hass.states.get(status).attributes["stale_sections"] == ["zone1"]
    report(client, 106, 1, 1, 0)
    await hass.async_block_till_done()
    assert hass.states.get(defrost).state == "off"
    assert hass.states.get(thermostat).state != "unavailable"
    assert not hass.states.get(status).attributes["stale_sections"]
