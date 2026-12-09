"""Optional real-browser tests; requires playwright and Chromium.

Run: python -m pytest tests_frontend -q
Install: python -m pip install playwright; python -m playwright install chromium
The tests use synthetic HA state; they never connect to a real device.
"""

import re
from pathlib import Path
from shutil import which

import pytest
from playwright.sync_api import expect, sync_playwright


SCRIPT = Path(__file__).resolve().parents[1] / "custom_components/heatmi_local/frontend/heatmi-thermostat-card.js"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        chromium = which("chromium") or which("chromium-browser")
        instance = playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    page = browser.new_page()
    page.set_content("<!doctype html><html><body></body></html>")
    page.add_script_tag(path=str(SCRIPT))
    page.evaluate('''() => {
      window.calls = [];
      window.shortcutStorage = {};
      window.wsCalls = [];
      window.rejectStorage = false;
      window.rejectCommand = false;
      window.holdCommand = false;
      window.hass = {
        language: "pl", config: {unit_system: {temperature: "°C"}},
        states: {
          "climate.zone1": {entity_id:"climate.zone1",state:"heat",attributes:{friendly_name:"Strefa 1",heatmi_thermostat:true,target_water_temperature:31,heating_active:false,manual_temperature_available:false,min_temp:31,max_temp:31,preset_modes:["Wył.","Krzywa5(L)"],preset_mode:"Krzywa5(L)",heating_curve:"Krzywa5(L)",heating_curve_active:true,heating_emitter_type:"floor_heating"}},
          "water_heater.dhw": {entity_id:"water_heater.dhw",state:"on",attributes:{friendly_name:"CWU",heatmi_thermostat:true,target_water_temperature:51,current_temperature:43,heating_active:true,manual_temperature_available:true,min_temp:20,max_temp:60}},
          "climate.other": {entity_id:"climate.other",state:"heat",attributes:{friendly_name:"Other"}}
        },
        callWS: async msg => {
          window.wsCalls.push(msg);
          if(window.rejectStorage) throw new Error("storage failure");
          if(msg.type.endsWith("/get")) return [...(shortcutStorage[msg.entity_id] || [])];
          if(JSON.stringify(msg.expected)!==JSON.stringify(shortcutStorage[msg.entity_id]||[])) throw new Error("conflict");
          shortcutStorage[msg.entity_id]=[...msg.values];return [...msg.values];
        },
        callService: async (...args) => { window.calls.push(args); if(window.holdCommand) await new Promise(resolve => window.finishCommand=resolve); if(window.rejectCommand) throw new Error("failure"); }
      };
      window.mountCard = id => {const card=document.createElement("heatmi-thermostat-card");card.setConfig({entity:id});card.hass=window.hass;document.body.append(card);return card;};
      window.update = () => {for(const element of document.body.children) if("hass" in element) element.hass=window.hass;};
    }''')
    yield page
    page.close()


def mount(page, entity):
    page.evaluate("id => window.mountCard(id)", entity)
    return page.locator("heatmi-thermostat-card")


def test_locked_setpoint_and_curve(page):
    card = mount(page, "climate.zone1")
    expect(card.locator("#target")).to_have_text("31 °C")
    expect(card.locator("#minus")).to_be_disabled()
    expect(card.locator("#plus")).to_be_disabled()
    expect(card.locator("#emitterIcon")).to_have_attribute("aria-label", re.compile("Nie grzeje"))
    expect(card.locator("#curve")).to_have_value("Krzywa5(L)")
    card.locator("#curve").select_option("Wył.")
    assert page.evaluate("window.calls") == [["climate", "set_preset_mode", {"entity_id": "climate.zone1", "preset_mode": "Wył."}]]
    expect(card.locator("#curve")).to_have_value("Krzywa5(L)")
    # The card must not unlock merely because the user requested a curve change.
    expect(card.locator("#plus")).to_be_disabled()


def test_confirmed_manual_temperature(page):
    card = mount(page, "climate.zone1")
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{preset_mode:"Wył.",heating_curve:"Wył.",heating_curve_active:false,manual_temperature_available:true,min_temp:20,max_temp:45});update();}''')
    expect(card.locator("#plus")).to_be_enabled()
    card.locator("#plus").click()
    assert page.evaluate("window.calls") == [["climate", "set_temperature", {"entity_id": "climate.zone1", "temperature": 32}]]
    expect(card.locator("#target")).to_have_text("32 °C")
    expect(card.locator("#status")).to_contain_text("Zapisywanie")
    page.evaluate('''() => {hass.states["climate.zone1"].attributes.target_water_temperature=32;update();}''')
    expect(card.locator("#target")).to_have_text("32 °C")


def test_actual_activity_and_modes(page):
    card = mount(page, "climate.zone1")
    expect(card.locator("#toggleEnabled")).to_have_attribute("data-state", "on")
    expect(card.locator("#emitterIcon")).to_have_attribute("aria-label", re.compile("Nie grzeje"))
    page.evaluate('''() => {hass.states["climate.zone1"].attributes.heating_active=true;update();}''')
    expect(card.locator("#emitterIcon")).to_have_attribute("aria-label", re.compile("Grzanie"))
    card.locator("#toggleEnabled").click()
    assert page.evaluate("window.calls") == [["climate", "set_hvac_mode", {"entity_id": "climate.zone1", "hvac_mode": "off"}]]
    page.evaluate('''() => {hass.states["climate.zone1"].attributes.heating_active=null;update();}''')
    expect(card.locator("#emitterIcon")).to_have_attribute("aria-label", re.compile("Nieznane"))


def test_dhw_actual_and_target(page):
    card = mount(page, "water_heater.dhw")
    expect(card.locator("#target")).to_have_text("43 °C")
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 51 °C")
    expect(card.locator("#legend")).to_have_count(0)
    expect(card.locator("#curveRow")).to_be_hidden()
    expect(card.locator("#emitterIcon")).to_have_attribute("aria-label", re.compile("Grzanie"))
    card.locator("#minus").click()
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=50;update();}''')
    card.locator("#toggleEnabled").click()
    assert page.evaluate("window.calls") == [
        ["water_heater", "set_temperature", {"entity_id": "water_heater.dhw", "temperature": 50}],
        ["water_heater", "set_operation_mode", {"entity_id": "water_heater.dhw", "operation_mode": "off"}],
    ]


def test_unavailable_never_writes_or_shows_stale_values(page):
    card = mount(page, "climate.zone1")
    page.evaluate('''() => {hass.states["climate.zone1"].state="unavailable";hass.states["climate.zone1"].attributes={};update();}''')
    expect(card.locator("#target")).to_have_text("—")
    expect(card.locator("#emitterIcon")).to_have_attribute("aria-label", re.compile("Niedostępne"))
    for key in ("plus", "minus", "toggleEnabled", "curve"):
        expect(card.locator(f"#{key}")).to_be_disabled()
    page.evaluate('''() => document.querySelector("heatmi-thermostat-card")._setEnabled(false)''')
    assert not page.evaluate("window.calls")


def test_pending_and_failed_command(page):
    card = mount(page, "water_heater.dhw")
    page.evaluate("window.holdCommand=true;window.rejectCommand=true")
    card.locator("#plus").click()
    expect(card.locator("#plus")).to_be_disabled()
    expect(card.locator("#status")).to_contain_text("Zapisywanie")
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 52 °C")
    page.evaluate("window.finishCommand()")
    expect(card.locator("#status")).to_contain_text("Polecenie nie powiodło się")
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 51 °C")
    expect(card.locator("#plus")).to_be_enabled()


def test_panel_discovers_all_heatmi_thermostats(page):
    page.evaluate('''() => {const panel=document.createElement("heatmi-thermostat-panel");panel.hass=hass;document.body.append(panel);}''')
    panel = page.locator("heatmi-thermostat-panel")
    expect(panel.locator("heatmi-thermostat-card")).to_have_count(2)
    page.evaluate('''() => {hass.states["climate.zone1"].state="unavailable";hass.states["climate.zone1"].attributes={};update();}''')
    expect(panel.locator("heatmi-thermostat-card")).to_have_count(2)
    page.evaluate('''() => {delete hass.states["climate.zone1"];update();}''')
    expect(panel.locator("heatmi-thermostat-card")).to_have_count(1)


def test_editor_uses_entity_id_not_display_name(page):
    page.evaluate('''() => {const editor=document.createElement("heatmi-thermostat-card-editor");editor.setConfig({entity:"climate.zone1"});editor.hass=hass;editor.addEventListener("config-changed",e=>window.config=e.detail.config);document.body.append(editor);}''')
    editor = page.locator("heatmi-thermostat-card-editor")
    expect(editor.locator("select option")).to_have_count(3)
    editor.locator("select").select_option("water_heater.dhw")
    assert page.evaluate("window.config") == {"entity": "water_heater.dhw"}


def dial_point(card, value, minimum=20, maximum=60):
    return card.locator("#scale").evaluate('''(svg, args) => {
      const a=(135+(args[0]-args[1])/(args[2]-args[1])*270)*Math.PI/180;
      const p=new DOMPoint(180+137*Math.cos(a),172+137*Math.sin(a)).matrixTransform(svg.getScreenCTM());return [p.x,p.y];
    }''', [value, minimum, maximum])


def test_circle_geometry_and_markers(page):
    card = mount(page, "water_heater.dhw")
    expect(card.locator("#targetMarker")).to_be_visible()
    expect(card.locator("#currentMarker")).to_be_visible()
    assert card.locator("#track").get_attribute("d").split()[4:9] == ["137", "137", "0", "1", "1"]
    assert card.locator("#ticks text").count() >= 5
    assert card.locator("#scale").evaluate('''svg => {const m=svg.getScreenCTM();return Math.abs(m.a-m.d)<0.001;}''')
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.current_temperature=51;update();}''')
    assert card.locator("#targetMarker").get_attribute("cy") == card.locator("#currentMarker").get_attribute("cy")


def test_drag_previews_and_sends_only_one_final_write(page):
    card = mount(page, "water_heater.dhw")
    x, y = dial_point(card, 51)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(*dial_point(card, 45), steps=6)
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 45 °C")
    assert page.evaluate("calls") == []
    page.mouse.move(*dial_point(card, 55), steps=6)
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
    page.mouse.up()
    assert page.evaluate("calls") == [["water_heater", "set_temperature", {"entity_id": "water_heater.dhw", "temperature": 55}]]
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
    expect(card.locator("#status")).to_contain_text("Zapisywanie")
    page.evaluate('''() => {update();}''')
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=55;update();}''')
    expect(card.locator("#status")).to_be_empty()


def test_click_track_and_keyboard(page):
    card = mount(page, "water_heater.dhw")
    page.mouse.click(*dial_point(card, 46))
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=46;update();}''')
    card.locator("#scale").press("End")
    assert [c[2]["temperature"] for c in page.evaluate("calls")] == [46, 60]


def test_drag_cancels_when_connection_lost(page):
    card = mount(page, "water_heater.dhw")
    page.mouse.move(*dial_point(card, 51))
    page.mouse.down()
    page.mouse.move(*dial_point(card, 55))
    page.evaluate('''() => {hass.states["water_heater.dhw"].state="unavailable";update();}''')
    page.mouse.up()
    assert page.evaluate("calls") == []
    expect(card.locator("#target")).to_have_text("—")


def test_drag_cancels_when_curve_blocks_control(page):
    card = mount(page, "climate.zone1")
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{preset_mode:"Wył.",heating_curve:"Wył.",heating_curve_active:false,manual_temperature_available:true,min_temp:20,max_temp:45});update();}''')
    page.mouse.move(*dial_point(card, 31, 20, 45))
    page.mouse.down()
    page.mouse.move(*dial_point(card, 34, 20, 45))
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{heating_curve:"Krzywa5(L)",heating_curve_active:true,manual_temperature_available:false,min_temp:31,max_temp:31});update();}''')
    page.mouse.up()
    assert page.evaluate("calls") == []
    expect(card.locator("#scale")).to_have_attribute("aria-disabled", "true")
    expect(card.locator("#target")).to_have_text("31 °C")
    expect(card.locator("#targetMarker")).to_be_hidden()


def test_shortcuts_edit_persist_order_and_apply(page):
    card = mount(page, "water_heater.dhw")
    card.locator("#editShortcuts").click()
    for value in (45, 50, 55):
        card.locator("#shortcutInput").fill(str(value))
        card.locator("#addShortcut").click()
    card.get_by_role("button", name="Przesuń wyżej: 55 °C").click()
    card.get_by_role("button", name="Usuń: 45 °C").click()
    card.locator("#saveShortcuts").click()
    expect(card.locator("#shortcutEditor")).to_be_hidden()
    assert page.evaluate('shortcutStorage["water_heater.dhw"]') == [55, 50]
    assert page.evaluate("calls") == []
    page.evaluate('''() => {document.querySelector("heatmi-thermostat-card").remove();mountCard("water_heater.dhw");}''')
    expect(card.locator("#shortcutButtons button")).to_have_text(["55 °C", "50 °C"])
    card.locator("#shortcutButtons button").first.click()
    assert page.evaluate("calls")[0][2]["temperature"] == 55


def test_shortcuts_invalid_and_locked(page):
    page.evaluate('''() => {shortcutStorage["climate.zone1"]=[25,30];}''')
    card = mount(page, "climate.zone1")
    expect(card.locator("#shortcutButtons button")).to_have_count(2)
    expect(card.locator("#shortcutButtons button").first).to_be_disabled()
    card.locator("#editShortcuts").click()
    expect(card.locator("#shortcutInput")).to_be_disabled()
    card.locator("#cancelShortcuts").click()
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{heating_curve:"Wył.",heating_curve_active:false,manual_temperature_available:true,min_temp:28,max_temp:45});update();}''')
    expect(card.locator("#shortcutButtons button").first).to_be_disabled()
    expect(card.locator("#shortcutButtons button").last).to_be_enabled()
    card.locator("#editShortcuts").click()
    for value in (25, 30, 28.5, 46):
        card.locator("#shortcutInput").fill(str(value))
        expect(card.locator("#addShortcut")).to_be_disabled()


def test_shortcut_save_failure_preserves_draft(page):
    card = mount(page, "water_heater.dhw")
    card.locator("#editShortcuts").click()
    card.locator("#shortcutInput").fill("55")
    card.locator("#addShortcut").click()
    page.evaluate("rejectStorage=true")
    card.locator("#saveShortcuts").click()
    expect(card.locator("#shortcutStatus")).to_contain_text("Nie można")
    expect(card.locator("#shortcutEditor")).to_be_visible()
    assert page.evaluate("calls") == []


def test_fahrenheit_scale_uses_native_integer_steps(page):
    page.evaluate('''() => {hass.config.unit_system.temperature="°F";Object.assign(hass.states["water_heater.dhw"].attributes,{heatmi_min_temperature:20,heatmi_max_temperature:60,min_temp:68,max_temp:140,current_temperature:109.4});}''')
    card = mount(page, "water_heater.dhw")
    expect(card.locator("#target")).to_have_text("109,4 °F")
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 123,8 °F")
    page.mouse.click(*dial_point(card, 55))
    assert page.evaluate("calls")[0][2]["temperature"] == 131


def test_touch_drag_and_cancel(browser):
    page = browser.new_page(has_touch=True, is_mobile=True, viewport={"width": 420, "height": 800})
    try:
        page.set_content('<meta name="viewport" content="width=device-width, initial-scale=1"><body></body>')
        page.add_script_tag(path=str(SCRIPT))
        page.evaluate('''() => {
          window.calls=[];
          const entity_id="water_heater.dhw";
          const card=document.createElement("heatmi-thermostat-card");
          card.setConfig({entity:entity_id});
          card.hass={language:"pl",config:{unit_system:{temperature:"°C"}},states:{[entity_id]:{entity_id,state:"on",attributes:{heatmi_thermostat:true,target_water_temperature:51,current_temperature:43,heating_active:true,manual_temperature_available:true,min_temp:20,max_temp:60}}},callService:async(...a)=>calls.push(a)};
          document.body.append(card);
        }''')
        card = page.locator("heatmi-thermostat-card")
        cdp = page.context.new_cdp_session(page)
        def touch(kind, value=None):
            points = []
            if value is not None:
                x, y = dial_point(card, value)
                points = [{"x": x, "y": y}]
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
        touch("touchStart", 51)
        touch("touchMove", 55)
        expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
        assert page.evaluate("calls") == []
        touch("touchEnd")
        assert page.evaluate("calls")[0][2]["temperature"] == 55
        expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
        page.evaluate('''() => {const card=document.querySelector("heatmi-thermostat-card");card._hass.states["water_heater.dhw"].attributes.target_water_temperature=55;card.hass=card._hass;}''')
        touch("touchStart", 55)
        touch("touchMove", 48)
        touch("touchCancel")
        expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
        assert len(page.evaluate("calls")) == 1
    finally:
        page.close()


# The primary fill represents the setpoint for heating and DHW.
def assert_fill_ends_at_target(card):
    assert card.locator("#fill").evaluate('''path => {
      const marker=path.ownerSVGElement.querySelector("#targetMarker");
      const end=path.getPointAtLength(path.getTotalLength());
      return Math.hypot(end.x-Number(marker.getAttribute("cx")),end.y-Number(marker.getAttribute("cy")))<0.05;
    }''')


@pytest.mark.parametrize("active", [True, False, None])
def test_dhw_fill_tracks_setpoint_not_current_temperature(page, active):
    page.evaluate('''active => {hass.states["water_heater.dhw"].attributes.heating_active=active;}''', active)
    card = mount(page, "water_heater.dhw")
    expect(card.locator("#fill")).to_be_visible()
    assert_fill_ends_at_target(card)
    path = card.locator("#fill").get_attribute("d")
    target, current = (card.locator(f"#{key}") for key in ("targetMarker", "currentMarker"))
    assert target.evaluate("el => getComputedStyle(el).fill") == "rgb(230, 139, 86)"
    assert current.evaluate("el => getComputedStyle(el).fill") == "rgb(198, 40, 40)"
    assert target.get_attribute("r") == current.get_attribute("r") == "13"
    assert target.evaluate("el => getComputedStyle(el).strokeWidth") == current.evaluate("el => getComputedStyle(el).strokeWidth")
    for marker, value in ((target, 51), (current, 43)):
        assert marker.evaluate('''(el, v) => {
          const a=(135+(v-20)/40*270)*Math.PI/180;
          return Math.hypot(Number(el.getAttribute("cx"))-180-137*Math.cos(a),
                            Number(el.getAttribute("cy"))-172-137*Math.sin(a))<0.05;
        }''', value)
    original_target = (target.get_attribute("cx"), target.get_attribute("cy"))
    original_current = (current.get_attribute("cx"), current.get_attribute("cy"))
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.current_temperature=52.6;update();}''')
    assert card.locator("#fill").get_attribute("d") == path
    assert (target.get_attribute("cx"), target.get_attribute("cy")) == original_target
    updated_current = (current.get_attribute("cx"), current.get_attribute("cy"))
    assert updated_current != original_current
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=40;update();}''')
    assert card.locator("#fill").get_attribute("d") != path
    assert (target.get_attribute("cx"), target.get_attribute("cy")) != original_target
    assert (current.get_attribute("cx"), current.get_attribute("cy")) == updated_current
    assert_fill_ends_at_target(card)
    assert card.locator("#fill").evaluate("el => getComputedStyle(el).opacity") == "1"


def test_curve_full_fill_without_range_and_manual_fill(page):
    card = mount(page, "climate.zone1")
    expect(card.locator("#fill")).to_be_visible()
    assert card.locator("#fill").get_attribute("d") == card.locator("#track").get_attribute("d")
    expect(card.locator("#emitterIcon")).to_have_attribute("aria-label", re.compile("Nie grzeje"))
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{heating_curve_active:false,heating_curve:"Wył.",manual_temperature_available:true,min_temp:20,max_temp:45});update();}''')
    assert_fill_ends_at_target(card)
    assert card.locator("#fill").get_attribute("d") != card.locator("#track").get_attribute("d")
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{heating_curve_active:false,manual_temperature_available:false,min_temp:0,max_temp:0,target_water_temperature:0});update();}''')
    expect(card.locator("#fill")).to_be_hidden()


def test_fill_at_min_max_and_unavailable(page):
    card = mount(page, "water_heater.dhw")
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=20;update();}''')
    expect(card.locator("#fill")).to_be_hidden()
    expect(card.locator("#targetMarker")).to_be_visible()
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=60;update();}''')
    expect(card.locator("#fill")).to_be_visible()
    assert card.locator("#fill").get_attribute("d") == card.locator("#track").get_attribute("d")
    page.evaluate('''() => {hass.states["water_heater.dhw"].state="unavailable";update();}''')
    expect(card.locator("#fill")).to_be_hidden()


@pytest.mark.parametrize("state_first", [True, False])
def test_pending_waits_for_service_and_state_in_either_order(page, state_first):
    card = mount(page, "water_heater.dhw")
    page.evaluate("window.holdCommand=true")
    card.locator("#plus").click()
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 52 °C")
    assert_fill_ends_at_target(card)
    page.evaluate("update()")
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 52 °C")
    confirm = '''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=52;update();}'''
    if state_first:
        page.evaluate(confirm)
    else:
        page.evaluate("window.finishCommand()")
    expect(card.locator("#plus")).to_be_disabled()
    expect(card.locator("#status")).to_contain_text("Zapisywanie")
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 52 °C")
    if state_first:
        page.evaluate("window.finishCommand()")
    else:
        page.evaluate(confirm)
    expect(card.locator("#status")).to_be_empty()
    expect(card.locator("#plus")).to_be_enabled()
    # External changes after confirmation must be displayed normally.
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=48;update();}''')
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 48 °C")
    assert len(page.evaluate("calls")) == 1


def test_shortcut_pending_uses_latest_value_and_rolls_back_on_error(page):
    page.evaluate('''() => {shortcutStorage["water_heater.dhw"]=[45,55];window.holdCommand=true;window.rejectCommand=true;}''')
    card = mount(page, "water_heater.dhw")
    card.locator("#shortcutButtons button").last.click()
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
    expect(card.locator("#shortcutButtons button").last).to_have_attribute("aria-pressed", "true")
    expect(card.locator("#shortcutButtons button").first).to_be_disabled()
    assert_fill_ends_at_target(card)
    # An external report while the write is pending must not cause a visual rebound.
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=49;update();}''')
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 55 °C")
    page.evaluate("window.finishCommand()")
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 49 °C")
    expect(card.locator("#status")).to_contain_text("Polecenie nie powiodło się")
    assert_fill_ends_at_target(card)
    assert len(page.evaluate("calls")) == 1


def test_confirmation_timeout_starts_only_after_service_success(page):
    page.clock.install()
    card = mount(page, "water_heater.dhw")
    page.evaluate("window.holdCommand=true")
    card.locator("#plus").click()
    page.clock.fast_forward(60_000)
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 52 °C")
    expect(card.locator("#plus")).to_be_disabled()
    page.evaluate("window.finishCommand()")
    page.clock.fast_forward(16_000)
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 51 °C")
    expect(card.locator("#status")).to_contain_text("Brak potwierdzenia")
    expect(card.locator("#plus")).to_be_enabled()
    assert len(page.evaluate("calls")) == 1
    page.evaluate('''() => {hass.states["water_heater.dhw"].attributes.target_water_temperature=52;update();}''')
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 52 °C")


def test_pending_loses_availability_without_replay(page):
    card = mount(page, "water_heater.dhw")
    page.evaluate("window.holdCommand=true")
    card.locator("#plus").click()
    page.evaluate('''() => {hass.states["water_heater.dhw"].state="unavailable";update();}''')
    expect(card.locator("#current")).to_have_text("Temperatura zadana: —")
    expect(card.locator("#fill")).to_be_hidden()
    page.evaluate('''() => {hass.states["water_heater.dhw"].state="on";update();}''')
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 51 °C")
    expect(card.locator("#plus")).to_be_disabled()
    page.evaluate("window.finishCommand()")
    expect(card.locator("#plus")).to_be_enabled()
    assert len(page.evaluate("calls")) == 1


def test_pending_curve_activation_invalidates_preview(page):
    card = mount(page, "climate.zone1")
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{heating_curve_active:false,heating_curve:"Wył.",manual_temperature_available:true,min_temp:20,max_temp:45});window.holdCommand=true;update();}''')
    card.locator("#plus").click()
    expect(card.locator("#target")).to_have_text("32 °C")
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{heating_curve_active:true,heating_curve:"Krzywa5(L)",manual_temperature_available:false,min_temp:31,max_temp:31});update();}''')
    expect(card.locator("#target")).to_have_text("31 °C")
    assert card.locator("#fill").get_attribute("d") == card.locator("#track").get_attribute("d")
    page.evaluate("window.finishCommand()")
    expect(card.locator("#plus")).to_be_disabled()
    assert len(page.evaluate("calls")) == 1


def test_switching_entity_ignores_old_service_completion(page):
    card = mount(page, "water_heater.dhw")
    page.evaluate("window.holdCommand=true;window.rejectCommand=true")
    card.locator("#plus").click()
    page.evaluate('''() => {document.querySelector("heatmi-thermostat-card").setConfig({entity:"climate.zone1"});}''')
    expect(card.locator("#target")).to_have_text("31 °C")
    page.evaluate("window.finishCommand()")
    expect(card.locator("#status")).to_be_empty()
    expect(card.locator("#curve")).to_be_enabled()


# A.4: enabled state determines whether the setpoint arc is colored.
@pytest.mark.parametrize("curve", [True, False])
@pytest.mark.parametrize("active", [True, False, None])
def test_zone_fill_follows_enabled_state_not_heating_activity(page, curve, active):
    page.evaluate('''([curve,active]) => {
      const a=hass.states["climate.zone1"].attributes;
      Object.assign(a,{heating_curve_active:curve,heating_active:active,
        heating_curve:curve?"Krzywa5(L)":"Wył.",preset_mode:curve?"Krzywa5(L)":"Wył.",
        manual_temperature_available:!curve,min_temp:curve?31:20,max_temp:curve?31:45});
    }''', [curve, active])
    card = mount(page, "climate.zone1")
    fill, track, marker = (card.locator(f"#{key}") for key in ("fill", "track", "targetMarker"))
    expect(fill).to_be_visible()
    if curve:
        assert fill.get_attribute("d") == track.get_attribute("d")
        expect(marker).to_be_hidden()
    else:
        assert_fill_ends_at_target(card)
        assert fill.get_attribute("d") != track.get_attribute("d")
        expect(marker).to_be_visible()
        assert marker.evaluate("el => getComputedStyle(el).fill") == "rgb(230, 139, 86)"
    # A click alone must not change the confirmed mode or color.
    card.locator("#toggleEnabled").click()
    expect(fill).to_be_visible()
    page.evaluate('''() => {hass.states["climate.zone1"].state="off";update();}''')
    expect(fill).to_be_hidden()
    expect(track).to_be_visible()
    expect(card.locator("#target")).to_have_text("31 °C")
    if not curve:
        expect(marker).to_be_visible()
        assert marker.evaluate("el => getComputedStyle(el).fill") == "rgb(161, 161, 170)"
    page.evaluate('''() => {hass.states["climate.zone1"].state="heat";update();}''')
    expect(fill).to_be_visible()
    if curve:
        assert fill.get_attribute("d") == track.get_attribute("d")
    else:
        assert_fill_ends_at_target(card)
        assert marker.evaluate("el => getComputedStyle(el).fill") == "rgb(230, 139, 86)"
    assert len(page.evaluate("calls")) == 1


@pytest.mark.parametrize("active", [True, False, None])
def test_dhw_off_neutral_scale_preserves_both_markers(page, active):
    page.evaluate('''active => {const s=hass.states["water_heater.dhw"];s.state="off";s.attributes.heating_active=active;}''', active)
    card = mount(page, "water_heater.dhw")
    fill, target, current = (card.locator(f"#{key}") for key in ("fill", "targetMarker", "currentMarker"))
    expect(fill).to_be_hidden()
    expect(target).to_be_visible()
    expect(current).to_be_visible()
    assert target.evaluate("el => getComputedStyle(el).fill") == "rgb(161, 161, 170)"
    assert current.evaluate("el => getComputedStyle(el).fill") == "rgb(198, 40, 40)"
    expect(card.locator("#legend")).to_have_count(0)
    page.evaluate('''() => {hass.states["water_heater.dhw"].state="on";update();}''')
    expect(fill).to_be_visible()
    assert_fill_ends_at_target(card)
    assert target.evaluate("el => getComputedStyle(el).fill") == "rgb(230, 139, 86)"
    expect(card.locator("#legend")).to_have_count(0)
    assert not page.evaluate("calls")


@pytest.mark.parametrize("entity,emitter,kind", [
    ("climate.zone1", "radiator", "radiator"),
    ("climate.zone1", "floor_heating", "floor_heating"),
    ("climate.zone1", "convector", "unknown"),
    ("climate.zone1", None, "unknown"),
    ("water_heater.dhw", "radiator", "dhw"),
])
@pytest.mark.parametrize("enabled,active,status,color", [
    (False, False, "off", "rgb(146, 146, 146)"),
    (False, True, "off", "rgb(146, 146, 146)"),
    (True, False, "idle", "rgb(22, 163, 74)"),
    (True, True, "heating", "rgb(227, 38, 54)"),
    (True, None, "unknown", "rgb(146, 146, 146)"),
])
def test_emitter_icons(page, entity, emitter, kind, enabled, active, status, color):
    page.evaluate("""([id,emitter,enabled,active]) => {
      const s=hass.states[id]; s.state=enabled?(id.startsWith('climate.')?'heat':'on'):'off';
      Object.assign(s.attributes,{heating_emitter_type:emitter,heating_active:active});
    }""", [entity, emitter, enabled, active])
    card = mount(page, entity)
    icon = card.locator("#emitterIcon")
    expect(icon).to_be_visible()
    expect(icon).to_have_attribute("data-kind", kind)
    expect(icon).to_have_attribute("data-status", status)
    expect(icon).to_have_css("background-color", color)
    expect(icon).to_have_css("mask-image", re.compile(r"/heatmi_local/icons/"+kind+r"\.svg"))
    expect(card.locator("#activity")).to_have_count(0)
    assert icon.bounding_box()["y"] > card.locator("#target").bounding_box()["y"]
    assert not page.evaluate("window.calls")


def test_emitter_icon_reloads_from_confirmed_state(page):
    card = mount(page, "climate.zone1")
    icon = card.locator("#emitterIcon")
    expect(icon).to_have_attribute("data-kind", "floor_heating")
    page.evaluate("""() => {hass.states['climate.zone1'].attributes.heating_emitter_type='radiator';update();}""")
    expect(icon).to_have_attribute("data-kind", "radiator")
    page.evaluate("""() => {hass.states['climate.zone1'].state='unavailable';update();}""")
    expect(icon).to_have_attribute("data-kind", "unknown")
    expect(icon).to_have_attribute("data-status", "unavailable")
    expect(icon).to_have_attribute("aria-label", re.compile("Niedostępne"))


def test_icon_assets_are_valid_svg():
    from xml.etree import ElementTree

    for name in ("floor_heating", "radiator", "dhw", "defrost", "unknown"):
        root = ElementTree.parse(SCRIPT.parent / "icons" / f"{name}.svg").getroot()
        assert root.tag == "{http://www.w3.org/2000/svg}svg"
        assert root.attrib["viewBox"] == "0 0 64 64"
        assert any(node.tag.endswith(("path", "rect", "circle")) for node in root.iter())
        assert all(not node.tag.endswith("script") for node in root.iter())


@pytest.mark.parametrize("entity,on_state", [("climate.zone1", "heat"), ("water_heater.dhw", "on")])
def test_power_toggle_appearance_and_enable(page, entity, on_state):
    card = mount(page, entity)
    button = card.locator("#toggleEnabled")
    expect(card.locator(".mode button")).to_have_count(1)
    expect(button).to_have_text("Wyłącz")
    expect(button).to_have_css("background-color", "rgb(22, 163, 74)")
    expect(button).to_have_css("color", "rgb(255, 255, 255)")
    expect(button.locator(".power-icon")).to_have_css("color", "rgb(255, 255, 255)")
    page.evaluate("id => {hass.states[id].state='off';update();}", entity)
    expect(button).to_have_text("Włącz")
    expect(button).to_have_css("background-color", "rgb(255, 255, 255)")
    expect(button).to_have_css("color", "rgb(0, 0, 0)")
    expect(button.locator(".power-icon")).to_have_css("color", "rgb(227, 38, 54)")
    button.click()
    domain = entity.split(".")[0]
    service, field = ("set_hvac_mode", "hvac_mode") if domain == "climate" else ("set_operation_mode", "operation_mode")
    assert page.evaluate("calls") == [[domain, service, {"entity_id": entity, field: on_state}]]


def mount_settings(page, recovery=False):
    page.evaluate('''recovery => {
      hass.user={is_admin:true};
      window.settingsCalls=[];
      window.settingsData={recovery,intervals:{system_status_interval:60,module_status_interval:60,main_parameters_interval:600},overrides:{schema_version:1,device_id:"demo",updated_at:"revision",created_at:"revision",overrides:{}},groups:[
        {key:"module",title:"module",rows:[{section:"module_status_names",key:"0145",id:"325",original:"BAK",custom:null}]},
        {key:"system",title:"system",rows:[]},
        {key:"parameter:0",title:"Parametry",number:"01",rows:[{section:"parameter_names",key:"019B",id:"411",original:"Tryb sterowania",custom:null}]},
        {key:"enums",title:"enums",rows:[]},{key:"energy_statistics_names",title:"energy_statistics_names",rows:[]},{key:"error_descriptions",title:"error_descriptions",rows:[]} ]};
      hass.callWS=async msg=>{
        settingsCalls.push(msg);
        if(msg.type.endsWith("/list"))return [{id:"entry",title:"Pompa"}];
        if(msg.action==="get")return structuredClone(settingsData);
        if(msg.action==="edit"){settingsData.groups[2].rows[0].custom=msg.edits[0].name;return structuredClone(settingsData);}
        if(msg.action==="preview")return [{section:"parameter_names",key:"019B",before:null,after:"Nowa"}];
        if(msg.action==="import"||msg.action==="recover"){settingsData.recovery=false;return structuredClone(settingsData);}
        if(msg.action==="intervals")return msg.intervals;
        throw Error("unexpected action");
      };
      const panel=document.createElement("heatmi-thermostat-panel");panel.hass=hass;document.body.append(panel);
    }''', recovery)
    panel = page.locator("heatmi-thermostat-panel")
    panel.locator("#settings").click()
    editor = panel.locator("heatmi-settings-panel")
    expect(editor.locator("#dictionarySection")).to_be_visible()
    return editor


def test_settings_hidden_for_non_admin(page):
    page.evaluate('''() => {hass.user={is_admin:false};const p=document.createElement("heatmi-thermostat-panel");p.hass=hass;document.body.append(p);}''')
    expect(page.locator("heatmi-thermostat-panel #settings")).to_be_hidden()


def test_settings_groups_and_edit(page):
    editor = mount_settings(page)
    assert editor.locator("summary").all_text_contents() == ["Stan modułu (1)", "Stan systemu (0)", "01 – Parametry (1)", "Słowniki wartości (0)", "Statystyki energii (0)", "Opisy błędów (0)"]
    editor.locator("#search").fill("411")
    expect(editor.locator("summary")).to_have_count(1)
    editor.locator("input[aria-label='411 Tryb sterowania']").fill("Nowa nazwa")
    editor.locator("#save").click()
    expect(editor.locator("#status")).to_contain_text("Zapisano")
    assert page.evaluate("settingsCalls.find(m=>m.action==='edit').edits") == [{"section": "parameter_names", "key": "019B", "name": "Nowa nazwa"}]
    assert not page.evaluate("calls")


def test_settings_interval_save(page):
    editor = mount_settings(page)
    editor.locator("input[data-key='module_status_interval']").fill("120")
    editor.locator("#saveIntervals").click()
    expect(editor.locator("#status")).to_contain_text("Zapisano interwały")
    assert page.evaluate("settingsCalls.find(m=>m.action==='intervals').intervals.module_status_interval") == 120


def test_settings_import_preview(page):
    editor = mount_settings(page)
    editor.locator("#file").set_input_files({"name": "overrides.json", "mimeType": "application/json", "buffer": b'{"schema_version":1}'})
    expect(editor.locator("#preview")).to_contain_text("Nowa")
    assert page.evaluate("settingsCalls.filter(m=>m.action==='import').length") == 0
    editor.locator("#apply").click()
    expect(editor.locator("#status")).to_contain_text("Zapisano")
    assert page.evaluate("settingsCalls.find(m=>m.action==='import').mode") == "fill"


def test_settings_recovery_requires_confirmation(page):
    editor = mount_settings(page, recovery=True)
    expect(editor.locator("#recovery")).to_be_visible()
    expect(editor.locator("#save")).to_be_disabled()
    expect(editor.locator("#export")).to_be_disabled()
    editor.locator("#search").fill("411")
    expect(editor.locator("input[aria-label='411 Tryb sterowania']")).to_be_disabled()
    page.once("dialog", lambda dialog: dialog.dismiss())
    editor.locator("#reset").click()
    assert page.evaluate("settingsCalls.filter(m=>m.action==='recover').length") == 0
    page.once("dialog", lambda dialog: dialog.accept())
    editor.locator("#reset").click()
    expect(editor.locator("#recovery")).to_be_hidden()
    assert page.evaluate("settingsCalls.find(m=>m.action==='recover').confirm") is True


@pytest.mark.parametrize("target,current", [(40, 50.9), (51, 43), (20, 60), (60, 20)])
def test_dhw_difference_arc_between_markers(page, target, current):
    page.evaluate('''([target,current]) => {
      Object.assign(hass.states["water_heater.dhw"].attributes, {target_water_temperature:target,current_temperature:current});
    }''', [target, current])
    card = mount(page, "water_heater.dhw")
    difference = card.locator("#difference")
    expect(difference).to_be_visible()
    assert difference.evaluate("el => getComputedStyle(el).stroke") == "rgb(198, 107, 50)"
    assert difference.evaluate('''(path, targetFirst) => {
      const svg=path.ownerSVGElement;
      const markers=[svg.querySelector("#targetMarker"),svg.querySelector("#currentMarker")];
      if (!targetFirst) markers.reverse();
      const length=path.getTotalLength();
      const endpoints=[path.getPointAtLength(0),path.getPointAtLength(length)];
      return markers.every((m,i)=>Math.hypot(endpoints[i].x-Number(m.getAttribute("cx")),endpoints[i].y-Number(m.getAttribute("cy")))<0.05);
    }''', target < current)
    assert difference.evaluate("el => el.getTotalLength()") == pytest.approx(137 * 1.5 * 3.141592653589793 * abs(target-current)/40, rel=0.001)


def test_dhw_layer_order_keeps_current_marker_below_target(page):
    card = mount(page, "water_heater.dhw")
    assert card.locator("#currentMarker").evaluate("(marker) => Boolean(marker.compareDocumentPosition(marker.ownerSVGElement.querySelector('#targetMarker')) & Node.DOCUMENT_POSITION_FOLLOWING)") is True


def test_dhw_difference_hidden_without_two_distinct_temperatures_or_when_off(page):
    card = mount(page, "water_heater.dhw")
    difference = card.locator("#difference")
    expect(difference).to_be_visible()
    for state, current in [("on", 51), ("on", None), ("off", 43), ("unavailable", 43)]:
        page.evaluate('''([state,current]) => {
          const s=hass.states["water_heater.dhw"];s.state=state;s.attributes.current_temperature=current;update();
        }''', [state, current])
        expect(difference).to_be_hidden()
        assert difference.get_attribute("d") is None
    page.evaluate('''() => {hass.states["water_heater.dhw"].state="on";update();}''')
    expect(difference).to_be_visible()


def test_heating_zone_has_no_difference_arc(page):
    card = mount(page, "climate.zone1")
    expect(card.locator("#difference")).to_be_hidden()
    expect(card.locator("#currentMarker")).to_be_hidden()
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{heating_curve_active:false,manual_temperature_available:true,min_temp:20,max_temp:45,current_temperature:28});update();}''')
    expect(card.locator("#difference")).to_be_hidden()
    expect(card.locator("#currentMarker")).to_be_hidden()
    assert_fill_ends_at_target(card)


@pytest.mark.parametrize("entity,kind", [
    ("climate.zone1", "floor_heating"),
    ("climate.zone2", "radiator"),
    ("water_heater.dhw", "dhw"),
])
def test_defrost_icon_uses_matching_sensor_and_preserves_emitter(page, entity, kind):
    page.evaluate('''() => {
      hass.states["climate.zone2"]={entity_id:"climate.zone2",state:"heat",attributes:{...hass.states["climate.zone1"].attributes,heating_emitter_type:"radiator"}};
      for(const [id,sensor] of [["climate.zone1","binary_sensor.custom_zone1"],["climate.zone2","binary_sensor.custom_zone2"],["water_heater.dhw","binary_sensor.custom_dhw"]]) {
        hass.states[id].attributes.defrost_entity_id=sensor;
        hass.states[id].attributes.heating_active=true;
        hass.states[sensor]={entity_id:sensor,state:"off",attributes:{}};
      }
      window.sensorFor=id=>hass.states[id].attributes.defrost_entity_id;
    }''')
    card = mount(page, entity)
    icon = card.locator("#emitterIcon")
    defrost = card.locator("#defrostIcon")
    expect(defrost).to_be_hidden()
    initial = icon.bounding_box()
    dial = card.locator("#dial").bounding_box()
    assert abs(initial["x"] + initial["width"] / 2 - dial["x"] - dial["width"] / 2) < 1
    page.evaluate('''id => {for(const [key,state] of Object.entries(hass.states)) if(key.startsWith("binary_sensor.")) state.state=key===sensorFor(id)?"off":"on";update();}''', entity)
    expect(defrost).to_be_hidden()
    page.evaluate('''id => {hass.states[sensorFor(id)].state="on";update();}''', entity)
    expect(defrost).to_be_visible()
    expect(defrost).to_have_attribute("aria-label", "Rozmrażanie aktywne")
    expect(defrost).to_have_css("background-image", re.compile(r"/heatmi_local/icons/defrost\.png"))
    expect(defrost).to_have_css("mask-image", "none")
    expect(defrost).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(icon).to_be_visible()
    expect(icon).to_have_attribute("data-kind", kind)
    main, small = icon.bounding_box(), defrost.bounding_box()
    assert abs(main["width"] - initial["width"]) < 1
    assert abs(small["width"] - main["width"] / 2) < 1
    assert abs(small["height"] - main["height"] / 2) < 1
    assert small["x"] + small["width"] < main["x"]
    assert abs(small["y"] + small["height"] / 2 - main["y"] - main["height"] / 2) < 1
    for state in ("off", "unknown", "unavailable"):
        page.evaluate('''([id,state]) => {hass.states[sensorFor(id)].state=state;update();}''', [entity, state])
        expect(defrost).to_be_hidden()
        assert abs(icon.bounding_box()["x"] - initial["x"]) < 1
    page.evaluate('''id => {delete hass.states[sensorFor(id)];update();}''', entity)
    expect(defrost).to_be_hidden()
    page.evaluate('''id => {hass.states[id].attributes.defrost_entity_id="binary_sensor.renamed";hass.states["binary_sensor.renamed"]={entity_id:"binary_sensor.renamed",state:"on",attributes:{}};update();}''', entity)
    expect(defrost).to_be_visible()
    page.evaluate('''id => {hass.states[id].state="unavailable";update();}''', entity)
    expect(defrost).to_be_hidden()
    expect(icon).to_be_visible()
    assert not page.evaluate("calls")


def test_defrost_icon_hidden_without_entity_reference(page):
    card = mount(page, "climate.zone1")
    page.evaluate('''() => {hass.states["binary_sensor.zone1_defrost"]={entity_id:"binary_sensor.zone1_defrost",state:"on",attributes:{}};update();}''')
    expect(card.locator("#defrostIcon")).to_be_hidden()


def test_defrost_png_asset_decodes_with_transparency(browser):
    from base64 import b64encode

    page = browser.new_page()
    try:
        image = SCRIPT.parent / "icons" / "defrost.png"
        source = "data:image/png;base64," + b64encode(image.read_bytes()).decode("ascii")
        page.set_content("<html></html>")
        result = page.evaluate('''async source => {
          const img=new Image(); img.src=source; await img.decode();
          const canvas=document.createElement("canvas"); canvas.width=img.width; canvas.height=img.height;
          const ctx=canvas.getContext("2d"); ctx.drawImage(img,0,0);
          return {width:img.width,height:img.height,corner:Array.from(ctx.getImageData(0,0,1,1).data),pixels:Array.from(ctx.getImageData(0,0,img.width,img.height).data)};
        }''', source)
        assert result["width"] == result["height"] == 256
        assert result["corner"][3] == 0
        pixels = result["pixels"]
        assert any(pixels[i+3] == 255 and pixels[i+2] > pixels[i]+50 for i in range(0,len(pixels),4))
        assert any(pixels[i+3] == 255 and min(pixels[i:i+3]) > 235 for i in range(0,len(pixels),4))
    finally:
        page.close()


@pytest.mark.parametrize("status,label", [
    ("disconnected", "Rozłączono"), ("connecting", "Nawiązywanie połączenia"),
    ("synchronizing", "Synchronizacja danych"), ("connected", "Połączono"),
    ("reconnecting", "Odzyskiwanie połączenia"),
    ("authentication_failed", "Błąd uwierzytelniania"), ("unsupported_device", "Nieobsługiwane urządzenie"),
    ("unavailable", "Niedostępny"),
])
def test_panel_connection_status_without_thermostats(page, status, label):
    page.evaluate('''status => {
      hass.states={"sensor.renamed_status":{entity_id:"sensor.renamed_status",state:status,attributes:{heatmi_connection_status:true}}};
      const p=document.createElement("heatmi-thermostat-panel");p.hass=hass;document.body.append(p);
    }''', status)
    panel = page.locator("heatmi-thermostat-panel")
    expect(panel.locator("#connectionStatus")).to_be_visible()
    expect(panel.locator("#connectionStatus")).to_contain_text(label)
    expect(panel.locator("heatmi-thermostat-card")).to_have_count(0)
    expect(panel.locator(".connection-row")).to_have_attribute("data-state", "unknown" if status == "unavailable" else status)


def test_panel_connection_updates_and_stale_sections(page):
    page.evaluate('''() => {
      hass.states["sensor.status"]={entity_id:"sensor.status",state:"connected",attributes:{heatmi_connection_status:true,stale_sections:["zone2","dhw"]}};
      const p=document.createElement("heatmi-thermostat-panel");p.hass=hass;document.body.append(p);
    }''')
    panel = page.locator("heatmi-thermostat-panel")
    expect(panel.locator(".connection-value")).to_have_text("Połączono")
    expect(panel.locator(".connection-stale")).to_have_text("Brak aktualnych danych: Strefa 2, CWU")
    assert panel.locator("#connectionStatus").bounding_box()["y"] < panel.locator(".grid").bounding_box()["y"]
    page.evaluate('''() => {hass.states["sensor.status"].attributes.stale_sections=[];update();}''')
    expect(panel.locator(".connection-stale")).to_have_count(0)
    page.evaluate('''() => {hass.states["sensor.status"].state="reconnecting";update();}''')
    expect(panel.locator(".connection-value")).to_have_text("Odzyskiwanie połączenia")
    page.evaluate('''() => {delete hass.states["sensor.status"];update();}''')
    expect(panel.locator(".connection-value")).to_have_text("Niedostępny")
    expect(panel.locator("heatmi-thermostat-card")).to_have_count(2)


def test_panel_connection_status_multiple_devices_and_language(page):
    page.evaluate('''() => {
      hass.language="en";hass.user={is_admin:true};
      for(const [id,state,name] of [["one","connected","Pump one"],["two","authentication_failed","Pump two"]])
        hass.states["sensor."+id]={entity_id:"sensor."+id,state,attributes:{heatmi_connection_status:true,friendly_name:name}};
      hass.states["sensor.other"]={entity_id:"sensor.other",state:"connected",attributes:{friendly_name:"Unrelated"}};
      const p=document.createElement("heatmi-thermostat-panel");p.hass=hass;document.body.append(p);
    }''')
    panel = page.locator("heatmi-thermostat-panel")
    expect(panel.locator(".connection-row")).to_have_count(2)
    expect(panel.locator(".connection-row").nth(0)).to_contain_text("Pump one:Connected")
    expect(panel.locator(".connection-row").nth(1)).to_contain_text("Pump two:Authentication failed")
    expect(panel.locator("#connectionStatus")).not_to_contain_text("Unrelated")
    panel.locator("#settings").click()
    expect(panel.locator("#connectionStatus")).to_be_hidden()


def test_repeated_card_mount_and_unmount_releases_global_listeners(page):
    """Detached cards must not keep receiving shortcut/visibility events."""
    result = page.evaluate('''async () => {
      const eventName="heatmi-temperature-shortcuts-changed", entity="water_heater.dhw";
      const event=()=>window.dispatchEvent(new CustomEvent(eventName,{detail:entity}));
      Object.defineProperty(document,"hidden",{configurable:true,value:false});
      const visibility=()=>document.dispatchEvent(new Event("visibilitychange"));
      const listeners=[new Set(),new Set()];
      const track=(target,type,set)=>{
        const add=target.addEventListener,remove=target.removeEventListener;
        target.addEventListener=function(name,fn,...args){if(name===type)set.add(fn);return add.call(this,name,fn,...args);};
        target.removeEventListener=function(name,fn,...args){if(name===type)set.delete(fn);return remove.call(this,name,fn,...args);};
        return ()=>{target.addEventListener=add;target.removeEventListener=remove;};
      };
      const restore=[track(window,eventName,listeners[0]),track(document,"visibilitychange",listeners[1])];
      const flush=async()=>{await Promise.resolve();await Promise.resolve();};
      const bad=[];
      try {
        for(let i=0;i<50;i++) {
          const card=mountCard(entity);await flush();
          for(let j=0;j<2;j++) {
            if(listeners.some(s=>s.size!==1))bad.push([i,j,"attached",listeners.map(s=>s.size)]);
            let before=wsCalls.length;
            event();await flush();visibility();await flush();
            if(wsCalls.length-before!==2)bad.push([i,j,"attached refresh",wsCalls.length-before]);
            card.remove();await flush();
            before=wsCalls.length;
            event();visibility();await flush();
            if(listeners.some(s=>s.size!==0)||wsCalls.length!==before)bad.push([i,j,"detached",listeners.map(s=>s.size),wsCalls.length-before]);
            if(j===0)document.body.append(card);
          }
        }
        return {bad,active:listeners.map(s=>s.size),cards:document.querySelectorAll("heatmi-thermostat-card").length};
      } finally {restore.forEach(fn=>fn());delete document.hidden;}
    }''')
    assert result == {"bad": [], "active": [0, 0], "cards": 0}
    assert not page.evaluate("calls")


def test_detached_card_pending_confirmation_finishes_without_replay(page):
    """An already submitted service is not repeated when a dashboard is reopened."""
    page.clock.install()
    card = mount(page, "water_heater.dhw")
    page.evaluate("window.holdCommand=true")
    card.locator("#plus").click()
    page.evaluate('''() => {window.detachedCard=document.querySelector("heatmi-thermostat-card");detachedCard.remove();finishCommand();}''')
    page.clock.fast_forward(16_000)
    assert page.evaluate("detachedCard._pending === null")
    assert len(page.evaluate("calls")) == 1
    page.evaluate('''() => {document.body.append(detachedCard);update();delete window.detachedCard;}''')
    expect(card.locator("#plus")).to_be_enabled()
    expect(card.locator("#current")).to_have_text("Temperatura zadana: 51 °C")
    expect(card.locator("#status")).to_contain_text("Brak potwierdzenia")
    assert len(page.evaluate("calls")) == 1


def test_thermostat_device_labels_are_rendered_as_text(page):
    label = '<span data-heatmi-security-probe="true">Nazwa & krzywa</span>'
    page.evaluate('''label => {
      Object.assign(hass.states["climate.zone1"].attributes, {
        friendly_name:label,preset_modes:[label],preset_mode:label,heating_curve:label
      });
    }''', label)
    card = mount(page, "climate.zone1")
    expect(card.locator("#title")).to_have_text(label)
    expect(card.locator("#curve")).to_have_value(label)
    expect(card.locator("#curve option").last).to_have_text(label)
    expect(card.locator("[data-heatmi-security-probe]")).to_have_count(0)
    assert page.evaluate("calls") == []


def test_settings_dictionary_labels_are_rendered_as_text(page):
    editor = mount_settings(page)
    label = '<span data-heatmi-security-probe="true">Nazwa & parametr</span>'
    page.evaluate('''label => {
      const panel=document.querySelector("heatmi-thermostat-panel");
      const editor=panel.shadowRoot.querySelector("heatmi-settings-panel");
      const data=structuredClone(settingsData);
      data.groups[2].title=label;
      data.groups[2].rows[0].original=label;
      data.groups[2].rows[0].custom=label;
      editor._accept(data);
    }''', label)
    editor.locator("#search").fill("411")
    expect(editor.locator("summary")).to_have_text(f"01 – {label} (1)")
    expect(editor.locator("td").nth(1)).to_have_text(label)
    expect(editor.locator("#groups input")).to_have_value(label)
    expect(editor.locator("[data-heatmi-security-probe]")).to_have_count(0)
    assert page.evaluate("calls") == []


@pytest.mark.parametrize("width", [1440, 1024, 768, 390, 320])
def test_panel_status_aligns_with_thermostats_on_responsive_screens(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.evaluate('''() => {
      document.body.style.margin="0";
      customElements.define("ha-card",class extends HTMLElement {connectedCallback(){this.style.display="block";}});
      hass.user={is_admin:true};
      hass.states["climate.zone2"]={entity_id:"climate.zone2",state:"heat",attributes:{...hass.states["climate.zone1"].attributes,friendly_name:"Strefa 2"}};
      hass.states["sensor.status1"]={entity_id:"sensor.status1",state:"connected",attributes:{heatmi_connection_status:true,friendly_name:"Pompa1_"+"bardzodluganazwa".repeat(10)}};
      hass.states["sensor.status2"]={entity_id:"sensor.status2",state:"authentication_failed",attributes:{heatmi_connection_status:true,friendly_name:"Pompa 2"}};
      hass.states["climate.zone1"].attributes.friendly_name="Strefa_"+"bardzodluganazwa".repeat(10);
      const p=document.createElement("heatmi-thermostat-panel");p.hass=hass;document.body.append(p);
    }''')
    panel = page.locator("heatmi-thermostat-panel")
    cards = panel.locator("heatmi-thermostat-card")
    expect(cards).to_have_count(3)
    row = panel.locator(".connection-row").first.bounding_box()
    boxes = [card.bounding_box() for card in cards.all()]
    assert abs(row["x"] - min(box["x"] for box in boxes)) < 1
    assert abs(row["x"] + row["width"] - max(box["x"] + box["width"] for box in boxes)) < 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for card in cards.all():
        assert card.locator("ha-card").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        expect(card.locator("#toggleEnabled")).to_be_enabled()
    for status in panel.locator(".connection-row").all():
        assert status.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    if width <= 390:
        assert boxes[0]["y"] < boxes[1]["y"] < boxes[2]["y"]


def test_late_zone_is_inserted_in_sorted_order_without_remount(page):
    page.evaluate('''() => {
      const p=document.createElement("heatmi-thermostat-panel");p.hass=hass;document.body.append(p);
      window.originalCards=[...p.shadowRoot.querySelectorAll("heatmi-thermostat-card")];
      window.remounts=0;
      const remove=window.removeEventListener;
      window.removeEventListener=function(type,...args){if(type==="heatmi-temperature-shortcuts-changed")remounts++;return remove.call(this,type,...args);};
      hass.states["climate.zone2"]={entity_id:"climate.zone2",state:"heat",attributes:{...hass.states["climate.zone1"].attributes}};
      update();
    }''')
    panel = page.locator("heatmi-thermostat-panel")
    assert panel.locator("heatmi-thermostat-card").evaluate_all("cards => cards.map(c=>c._config.entity)") == ["climate.zone1", "climate.zone2", "water_heater.dhw"]
    assert panel.locator("heatmi-thermostat-card").evaluate_all("cards => cards[0]===originalCards[0] && cards[2]===originalCards[1]")
    assert page.evaluate("remounts") == 0


@pytest.mark.parametrize("state", ["unknown", "unavailable"])
def test_stale_curve_and_mode_are_not_displayed_when_unavailable(page, state):
    page.evaluate('''() => {hass.states["climate.zone1"].attributes.heating_curve="Old curve";}''')
    card = mount(page, "climate.zone1")
    expect(card.locator("#reported")).to_contain_text("Old curve")
    page.evaluate('''state => {hass.states["climate.zone1"].state=state;update();}''', state)
    expect(card.locator("#reported")).to_be_empty()
    expect(card.locator("#lock")).to_have_text("Niedostępne")
    expect(card.locator("#target")).to_have_text("—")
    for key in ("fill", "targetMarker", "currentMarker", "defrostIcon"):
        expect(card.locator(f"#{key}")).to_be_hidden()
    for key in ("minus", "plus", "curve", "toggleEnabled"):
        expect(card.locator(f"#{key}")).to_be_disabled()
    page.evaluate('''() => {hass.states["climate.zone1"].state="heat";update();}''')
    expect(card.locator("#reported")).to_contain_text("Old curve")
    assert not page.evaluate("calls")


@pytest.mark.parametrize("entity,on_state", [("climate.zone1", "heat"), ("water_heater.dhw", "on")])
def test_defrost_icon_ignores_late_binary_sensor_when_section_not_heating(page, entity, on_state):
    page.evaluate('''id => {
      Object.assign(hass.states[id].attributes,{defrost_entity_id:"binary_sensor.defrost",heating_active:true});
      hass.states["binary_sensor.defrost"]={entity_id:"binary_sensor.defrost",state:"on",attributes:{}};
    }''', entity)
    card = mount(page, entity)
    expect(card.locator("#defrostIcon")).to_be_visible()
    page.evaluate('''id => {hass.states[id].state="off";update();}''', entity)
    expect(card.locator("#defrostIcon")).to_be_hidden()
    page.evaluate('''([id,state]) => {hass.states[id].state=state;hass.states[id].attributes.heating_active=false;update();}''', [entity, on_state])
    expect(card.locator("#defrostIcon")).to_be_hidden()
    page.evaluate('''id => {hass.states[id].attributes.heating_active=true;update();}''', entity)
    expect(card.locator("#defrostIcon")).to_be_visible()
    assert not page.evaluate("calls")


@pytest.mark.parametrize("width", [390, 320])
def test_settings_dictionary_scrolls_locally_on_phone(page, width):
    page.set_viewport_size({"width": width, "height": 844})
    page.evaluate('document.body.style.margin="0"')
    editor = mount_settings(page)
    editor.locator("#search").fill("411")
    expect(editor.locator("input[aria-label='411 Tryb sterowania']")).to_be_visible()
    assert editor.locator(".scroll").evaluate("el => el.scrollWidth > el.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    editor.locator("input[aria-label='411 Tryb sterowania']").fill("Nazwa użytkownika")
    editor.locator("#save").click()
    expect(editor.locator("#status")).to_contain_text("Zapisano")
    assert not page.evaluate("calls")
