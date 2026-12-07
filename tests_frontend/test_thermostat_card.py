"""Optional real-browser tests; requires playwright and Chromium.

Run: python -m pytest tests_frontend -q
Install: python -m pip install playwright; python -m playwright install chromium
The tests use synthetic HA state; they never connect to a real device.
"""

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
      window.rejectCommand = false;
      window.holdCommand = false;
      window.hass = {
        language: "pl", config: {unit_system: {temperature: "°C"}},
        states: {
          "climate.zone1": {entity_id:"climate.zone1",state:"heat",attributes:{friendly_name:"Strefa 1",heatmi_thermostat:true,target_water_temperature:31,heating_active:false,manual_temperature_available:false,min_temp:31,max_temp:31,preset_modes:["Wył.","Krzywa5(L)"],preset_mode:"Krzywa5(L)",heating_curve:"Krzywa5(L)"}},
          "water_heater.dhw": {entity_id:"water_heater.dhw",state:"on",attributes:{friendly_name:"CWU",heatmi_thermostat:true,target_water_temperature:51,current_temperature:43,heating_active:true,manual_temperature_available:true,min_temp:20,max_temp:60}},
          "climate.other": {entity_id:"climate.other",state:"heat",attributes:{friendly_name:"Other"}}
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
    expect(card.locator("#activity")).to_have_text("Nie grzeje")
    expect(card.locator("#curve")).to_have_value("Krzywa5(L)")
    card.locator("#curve").select_option("Wył.")
    assert page.evaluate("window.calls") == [["climate", "set_preset_mode", {"entity_id": "climate.zone1", "preset_mode": "Wył."}]]
    expect(card.locator("#curve")).to_have_value("Krzywa5(L)")
    # The card must not unlock merely because the user requested a curve change.
    expect(card.locator("#plus")).to_be_disabled()


def test_confirmed_manual_temperature(page):
    card = mount(page, "climate.zone1")
    page.evaluate('''() => {Object.assign(hass.states["climate.zone1"].attributes,{preset_mode:"Wył.",heating_curve:"Wył.",manual_temperature_available:true,min_temp:20,max_temp:45});update();}''')
    expect(card.locator("#plus")).to_be_enabled()
    card.locator("#plus").click()
    assert page.evaluate("window.calls") == [["climate", "set_temperature", {"entity_id": "climate.zone1", "temperature": 32}]]
    expect(card.locator("#target")).to_have_text("31 °C")
    page.evaluate('''() => {hass.states["climate.zone1"].attributes.target_water_temperature=32;update();}''')
    expect(card.locator("#target")).to_have_text("32 °C")


def test_actual_activity_and_modes(page):
    card = mount(page, "climate.zone1")
    expect(card.locator("#on")).to_have_attribute("aria-pressed", "true")
    expect(card.locator("#activity")).to_have_text("Nie grzeje")
    page.evaluate('''() => {hass.states["climate.zone1"].attributes.heating_active=true;update();}''')
    expect(card.locator("#activity")).to_have_text("Trwa grzanie")
    card.locator("#off").click()
    assert page.evaluate("window.calls") == [["climate", "set_hvac_mode", {"entity_id": "climate.zone1", "hvac_mode": "off"}]]
    page.evaluate('''() => {hass.states["climate.zone1"].attributes.heating_active=null;update();}''')
    expect(card.locator("#activity")).to_have_text("Nieznana aktywność grzania")


def test_dhw_actual_and_target(page):
    card = mount(page, "water_heater.dhw")
    expect(card.locator("#target")).to_have_text("51 °C")
    expect(card.locator("#current")).to_contain_text("43 °C")
    expect(card.locator("#curveRow")).to_be_hidden()
    expect(card.locator("#activity")).to_have_text("Trwa grzanie")
    card.locator("#minus").click()
    card.locator("#off").click()
    assert page.evaluate("window.calls") == [
        ["water_heater", "set_temperature", {"entity_id": "water_heater.dhw", "temperature": 50}],
        ["water_heater", "set_operation_mode", {"entity_id": "water_heater.dhw", "operation_mode": "off"}],
    ]


def test_unavailable_never_writes_or_shows_stale_values(page):
    card = mount(page, "climate.zone1")
    page.evaluate('''() => {hass.states["climate.zone1"].state="unavailable";hass.states["climate.zone1"].attributes={};update();}''')
    expect(card.locator("#target")).to_have_text("—")
    expect(card.locator("#activity")).to_have_text("Niedostępne")
    for key in ("plus", "minus", "on", "off", "curve"):
        expect(card.locator(f"#{key}")).to_be_disabled()
    page.evaluate('''() => document.querySelector("heatmi-thermostat-card")._setEnabled(false)''')
    assert not page.evaluate("window.calls")


def test_pending_and_failed_command(page):
    card = mount(page, "water_heater.dhw")
    page.evaluate("window.holdCommand=true;window.rejectCommand=true")
    card.locator("#plus").click()
    expect(card.locator("#plus")).to_be_disabled()
    expect(card.locator("#status")).to_contain_text("Oczekiwanie")
    page.evaluate("window.finishCommand()")
    expect(card.locator("#status")).to_contain_text("Polecenie nie powiodło się")
    expect(card.locator("#target")).to_have_text("51 °C")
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
