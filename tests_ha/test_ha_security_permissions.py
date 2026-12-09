"""Exercise Heatmi WebSocket permissions using authenticated HA clients."""

from unittest.mock import Mock

from homeassistant.setup import async_setup_component

from custom_components.heatmi_local import settings
from custom_components.heatmi_local.temperature_shortcuts import DATA_KEY, async_setup_shortcuts
from test_ha_configuration_select_lifecycle import install_dictionary, publish_group
from test_ha_entities import create_dhw, create_zone, get_entity_id, setup_entry, start_session


async def test_read_only_user_cannot_access_settings_api(hass, hass_ws_client, hass_read_only_access_token, monkeypatch):
    assert await async_setup_component(hass, "websocket_api", {})
    settings.async_setup_settings(hass)
    admin = await hass_ws_client(hass)
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    get_entry = Mock(side_effect=AssertionError("Unauthorized request reached entry lookup"))
    monkeypatch.setattr(settings, "_get_entry", get_entry)

    await admin.send_json({"id": 1, "type": "heatmi_local/settings/list"})
    assert (await admin.receive_json())["success"] is True
    requests = [{"type": "heatmi_local/settings/list"}]
    requests.extend({"type": "heatmi_local/settings/action", "entry_id": "unused", "action": action}
                    for action in ("get", "intervals", "edit", "preview", "import", "recover", "raw"))
    for msg_id, request in enumerate(requests, 1):
        await readonly.send_json({"id": msg_id, **request})
        response = await readonly.receive_json()
        assert response["id"] == msg_id
        assert response["success"] is False
        assert response["error"]["code"] == "unauthorized"
    get_entry.assert_not_called()


async def test_read_only_user_can_read_but_cannot_save_shortcuts(hass, hass_ws_client, hass_read_only_access_token,
                                                                device_data, runtime_mocks):
    entry = await setup_entry(hass, device_data)
    start_session(entry.runtime_data, zone1=create_zone(1), zone2=create_zone(2), dhw=create_dhw())
    install_dictionary(entry)
    publish_group(entry, first=0, second=0)
    await hass.async_block_till_done()
    assert await async_setup_component(hass, "websocket_api", {})
    async_setup_shortcuts(hass)
    admin = await hass_ws_client(hass)
    readonly = await hass_ws_client(hass, hass_read_only_access_token)
    entity_id = get_entity_id(hass, entry, "water_heater", "dhw")

    async def send(ws, msg_id, action, **data):
        await ws.send_json({"id": msg_id, "type": f"heatmi_local/shortcuts/{action}", "entity_id": entity_id, **data})
        return await ws.receive_json()

    initial = await send(admin, 1, "save", values=[45, 50], expected=[])
    assert initial["success"] is True
    assert initial["result"] == [45, 50]
    read = await send(readonly, 1, "get")
    assert read["success"] is True
    assert read["result"] == [45, 50]
    denied = await send(readonly, 2, "save", values=[55], expected=[45, 50])
    assert denied["success"] is False
    assert denied["error"]["code"] == "unauthorized"
    assert await hass.data[DATA_KEY].get(f"{entry.entry_id}:dhw") == [45, 50]
    assert (await send(admin, 2, "get"))["result"] == [45, 50]
