
"""Tests for Heatmi module status sensors."""

from dataclasses import replace

import pytest

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.helpers import entity_registry as er

from custom_components.heatmi_local.heatmi.decoders.module_status import (
    HeatPumpModuleStatusDecoder,
    HeatPumpModuleStatusParameter,
)
from custom_components.heatmi_local.sensor_descriptions import (
    MODULE_STATUS_DESCRIPTIONS,
)

from test_ha_entities import get_entity_id, setup_entry


MODULE_VALUES = (
    (0x0146, "EEVm.CUR krok", 0x0000, 0, 0x10, 0x00F0, 240),
    (0x0148, "Temp. lameli TF", 0x0000, 1, 0x01, 0xFFDA, -3.8),
    (0x0149, "TD temp. tłoczenia", 0x0000, 1, 0x01, 0x015B, 34.7),
    (0x014A, "TS temp. ssania", 0x0000, 1, 0x01, 0xFFD9, -3.9),
    (0x014E, "TCS temp.", 0x0000, 1, 0x01, 0x0111, 27.3),
    (0x0150, "Ciśnienie tłoczenia PRSd", 0x0000, 1, 0x05, 0x00AA, 17.0),
    (0x0151, "WSSW.EEVm temp.", 0x0000, 1, 0x01, 0x000A, 1.0),
    (0x0152, "SHPV.EEVm temp.", 0x0000, 1, 0x01, 0xFFFF, -0.1),
    (0x0157, "temp. TAFD", 0x0000, 1, 0x01, 0x001E, 3.0),
    (0x0158, "COMPf.SET pręd. docelowa", 0x0000, 1, 0x08, 0x0190, 40.0),
    (0x0159, "COMPf.CUR aktualna pręd.", 0x0000, 1, 0x08, 0x018D, 39.7),
    (0x015A, "INVT.Vout napięcia", 0x0000, 1, 0x11, 0x0580, 140.8),
    (0x015B, "INVT.I prąd wyjściowy", 0x0000, 1, 0x03, 0x0023, 3.5),
    (0x015C, "Temp.T.PRZECH.", 0x0000, 1, 0x01, 0x004D, 7.7),
    (0x015D, "INVT.INFO kod", 0x0000, 0, 0x00, 0x0000, 0),
    (0x015E, "INVT.I w prądzie", 0x0000, 1, 0x03, 0x002C, 4.4),
    (0x015F, "INVT. Moc wyjściowa", 0x0000, 2, 0x00, 0x0053, 0.83),
    (0x0160, "FAN1.SET pręd. docelowa", 0x0000, 0, 0x09, 0x0293, 659),
    (0x0161, "FAN1.CUR aktualna pręd.", 0x0000, 0, 0x09, 0x0294, 660),
    (0x0168, "TWW1 temp. wody", 0x00FF, 1, 0x01, 0x0101, 25.7),
    (0x0169, "TWwy1 temp.", 0x00FF, 1, 0x01, 0x010B, 26.7),
    (0x016A, "TWwy2 temp.", 0x00FF, 1, 0x01, 0x0110, 27.2),
    (0x016B, "TA temp. otoczenia", 0x00FF, 1, 0x01, 0xFFF5, -1.1),
    (0x016C, "PUMPf.SET pręd. docelowa", 0x00FF, 0, 0x09, 0x09E3, 2531),
    (0x016D, "PUMPf.CUR przepływ wody", 0x00FF, 0, 0x16, 0x0564, 1380),
    (0x016E, "PUMPf.PWM.OUT procent", 0x00FF, 1, 0x06, 0x01F4, 50.0),
    (0x016F, "PUMPf.PWM.IN procent", 0x00FF, 1, 0x06, 0x00D9, 21.7),
    (0x0170, "Kod błędu PUMPf.ERR", 0x00FF, 0, 0x00, 0x0000, 0),
)

AVAILABLE_IDS = {row[0] for row in MODULE_VALUES}

MISSING_IDS = sorted(
    set(range(0x0145, 0x0174)) - AVAILABLE_IDS
)


def create_module_parameter(
    parameter_id,
    name,
    flags,
    precision,
    unit_code,
    raw_value,
):
    """Create a decoded module status parameter."""

    decoder = HeatPumpModuleStatusDecoder

    return HeatPumpModuleStatusParameter(
        id=parameter_id,
        name=name,
        flags=flags,
        precision=precision,
        unit_code=unit_code,
        raw_value=raw_value,
        numeric_value=decoder.decode_numeric_value(
            raw_value, precision, unit_code
        ),
        unit=decoder.get_unit(unit_code),
    )


def create_module_parameters():
    """Create module parameters from actual device sample values."""

    return [
        create_module_parameter(*row[:6])
        for row in MODULE_VALUES
    ]


def publish_module(entry, parameters):
    """Publish module status data in the current session."""

    state = entry.runtime_data.state

    assert state.update_module_status(parameters, state.session_id)


def get_module_entity_id(hass, entry, parameter_id):
    """Return a registered module status entity ID."""

    return get_entity_id(
        hass, entry, "sensor", f"module_{parameter_id:04X}"
    )


def get_module_state(hass, entry, parameter_id):
    """Return the Home Assistant module sensor state."""

    entity_id = get_module_entity_id(hass, entry, parameter_id)

    assert entity_id is not None

    state = hass.states.get(entity_id)

    assert state is not None

    return state


@pytest.fixture
async def module_entry(hass, device_data, runtime_mocks):
    """Create an integration with module status data."""

    entry = await setup_entry(hass, device_data)

    state = entry.runtime_data.state

    session_id = state.start_session()

    publish_module(entry, create_module_parameters())

    state.set_ready(session_id)

    await hass.async_block_till_done()

    return entry


def test_all_module_definitions_mapped():

    assert len(MODULE_STATUS_DESCRIPTIONS) == 47

    assert set(MODULE_STATUS_DESCRIPTIONS) == set(
        range(0x0145, 0x0174)
    )

    translation_keys = {
        description.translation_key
        for description in MODULE_STATUS_DESCRIPTIONS.values()
    }

    assert len(translation_keys) == 47


async def test_no_module_sensors_before_data(
    hass,
    device_data,
    runtime_mocks,
):
    entry = await setup_entry(hass, device_data)

    for parameter_id in MODULE_STATUS_DESCRIPTIONS:
        assert get_module_entity_id(hass, entry, parameter_id) is None


async def test_only_available_module_sensors_created(
    hass,
    module_entry,
):
    registry = er.async_get(hass)

    entries = er.async_entries_for_config_entry(
        registry, module_entry.entry_id
    )

    assert len(entries) == 30

    for parameter_id in AVAILABLE_IDS:
        assert get_module_entity_id(
            hass, module_entry, parameter_id
        ) is not None

    for parameter_id in MISSING_IDS:
        assert get_module_entity_id(
            hass, module_entry, parameter_id
        ) is None


@pytest.mark.parametrize(
    ("parameter_id", "expected"),
    [(row[0], row[6]) for row in MODULE_VALUES],
    ids=[f"{row[0]:04X}" for row in MODULE_VALUES],
)
async def test_module_sensor_values(
    hass,
    module_entry,
    parameter_id,
    expected,
):
    state = get_module_state(hass, module_entry, parameter_id)

    assert float(state.state) == pytest.approx(expected)


@pytest.mark.parametrize(
    "parameter_id",
    sorted(AVAILABLE_IDS),
    ids=[f"{value:04X}" for value in sorted(AVAILABLE_IDS)],
)
async def test_module_sensors_enabled_by_default(
    hass,
    module_entry,
    parameter_id,
):
    registry = er.async_get(hass)

    entity_id = get_module_entity_id(
        hass, module_entry, parameter_id
    )

    assert entity_id is not None

    entity = registry.async_get(entity_id)

    assert entity is not None
    assert entity.disabled_by is None


@pytest.mark.parametrize(
    ("parameter_id", "unit", "device_class"),
    [
        (0x0146, "step", None),
        (0x0148, "°C", SensorDeviceClass.TEMPERATURE),
        (0x0150, "bar", SensorDeviceClass.PRESSURE),
        (0x0158, "rps", None),
        (0x015A, "V", SensorDeviceClass.VOLTAGE),
        (0x015B, "A", SensorDeviceClass.CURRENT),
        (0x0160, "rpm", None),
        (0x016D, "L/h", SensorDeviceClass.VOLUME_FLOW_RATE),
        (0x016E, "%", None),
    ],
)
async def test_module_sensor_metadata(
    hass,
    module_entry,
    parameter_id,
    unit,
    device_class,
):
    state = get_module_state(hass, module_entry, parameter_id)

    assert state.attributes["unit_of_measurement"] == unit
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT

    if device_class is None:
        assert "device_class" not in state.attributes
    else:
        assert state.attributes["device_class"] == device_class


@pytest.mark.parametrize(
    "parameter_id",
    [0x015D, 0x015F, 0x0170],
)
async def test_module_unitless_parameters(
    hass,
    module_entry,
    parameter_id,
):
    state = get_module_state(hass, module_entry, parameter_id)

    assert "unit_of_measurement" not in state.attributes
    assert "device_class" not in state.attributes
    assert "state_class" not in state.attributes


@pytest.mark.parametrize(
    "parameter_id",
    [0x015D, 0x0170],
)
async def test_module_diagnostic_category(
    hass,
    module_entry,
    parameter_id,
):
    registry = er.async_get(hass)

    entity_id = get_module_entity_id(
        hass, module_entry, parameter_id
    )

    entity = registry.async_get(entity_id)

    assert entity is not None
    assert entity.entity_category == "diagnostic"
    assert entity.disabled_by is None


async def test_module_protocol_attributes(hass, module_entry):

    state = get_module_state(hass, module_entry, 0x016D)

    assert state.attributes["parameter_id"] == "0x016D"
    assert state.attributes["original_name"] == "PUMPf.CUR przepływ wody"
    assert state.attributes["unit_code"] == "0x16"
    assert state.attributes["flags"] == "0x00FF"
    assert state.attributes["precision"] == 0
    assert state.attributes["raw_value"] == "0x0564"


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (0x0000, 0.0),
        (0xFFFF, -0.1),
        (0xFF33, -20.5),
        (0x00FA, 25.0),
        (0x028A, 65.0),
    ],
)
async def test_module_temperature_update(
    hass,
    module_entry,
    raw_value,
    expected,
):
    parameters = create_module_parameters()

    parameters = [
        replace(
            parameter,
            raw_value=raw_value,
            numeric_value=expected,
        )
        if parameter.id == 0x0148
        else parameter
        for parameter in parameters
    ]

    publish_module(module_entry, parameters)

    await hass.async_block_till_done()

    state = get_module_state(hass, module_entry, 0x0148)

    assert float(state.state) == pytest.approx(expected)
    assert state.attributes["raw_value"] == f"0x{raw_value:04X}"


@pytest.mark.parametrize("parameter_id", MISSING_IDS)
async def test_previously_missing_parameter_discovered(
    hass,
    module_entry,
    parameter_id,
):
    assert get_module_entity_id(
        hass, module_entry, parameter_id
    ) is None

    parameters = create_module_parameters()

    parameters.append(
        create_module_parameter(
            parameter_id,
            f"Parameter {parameter_id:04X}",
            0x0000,
            0,
            0x00,
            0x0000,
        )
    )

    publish_module(module_entry, parameters)

    await hass.async_block_till_done()

    state = get_module_state(hass, module_entry, parameter_id)

    assert float(state.state) == 0

    registry = er.async_get(hass)

    entity = registry.async_get(
        get_module_entity_id(hass, module_entry, parameter_id)
    )

    assert entity is not None
    assert entity.disabled_by is None


@pytest.mark.parametrize(
    ("unit_code", "precision", "raw_value", "expected", "unit"),
    [
        (0x00, 0, 0x0000, 0, None),
        (0x01, 1, 0xFFCE, -5.0, "°C"),
        (0x03, 2, 0x007B, 1.23, "A"),
        (0x05, 1, 0x00AA, 17.0, "bar"),
        (0x06, 1, 0x01F4, 50.0, "%"),
        (0x08, 1, 0x0190, 40.0, "rps"),
        (0x09, 0, 0x0294, 660, "rpm"),
        (0x10, 0, 0x00F0, 240, "step"),
        (0x11, 1, 0x0580, 140.8, "V"),
        (0x16, 0, 0x0564, 1380, "L/h"),
        (0x99, 2, 0x007B, 1.23, None),
        (0xFF, 6, 0xFFFF, 0.065535, None),
    ],
)
async def test_unknown_module_parameter(
    hass,
    module_entry,
    unit_code,
    precision,
    raw_value,
    expected,
    unit,
):
    parameter_id = 0x0200

    parameters = create_module_parameters()

    parameters.append(
        create_module_parameter(
            parameter_id,
            "Unknown module parameter",
            0x1234,
            precision,
            unit_code,
            raw_value,
        )
    )

    publish_module(module_entry, parameters)

    await hass.async_block_till_done()

    state = get_module_state(hass, module_entry, parameter_id)

    assert float(state.state) == pytest.approx(expected)
    assert state.attributes["original_name"] == "Unknown module parameter"
    assert state.attributes["unit_code"] == f"0x{unit_code:02X}"
    assert state.attributes["precision"] == precision
    assert state.attributes["flags"] == "0x1234"

    if unit is None:
        assert "unit_of_measurement" not in state.attributes
        assert "state_class" not in state.attributes
    else:
        assert state.attributes["unit_of_measurement"] == unit

    registry = er.async_get(hass)

    entity = registry.async_get(
        get_module_entity_id(hass, module_entry, parameter_id)
    )

    assert entity is not None
    assert entity.disabled_by is None


async def test_no_duplicate_module_sensors(hass, module_entry):

    registry = er.async_get(hass)

    before = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            registry, module_entry.entry_id
        )
    }

    assert len(before) == 30

    for _ in range(5):
        publish_module(module_entry, create_module_parameters())

    await hass.async_block_till_done()

    after = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            registry, module_entry.entry_id
        )
    }

    assert before == after


async def test_module_parameter_disappears_and_returns(
    hass,
    module_entry,
):
    parameter_id = 0x016D

    entity_id = get_module_entity_id(
        hass, module_entry, parameter_id
    )

    parameters = create_module_parameters()

    publish_module(
        module_entry,
        [
            parameter
            for parameter in parameters
            if parameter.id != parameter_id
        ],
    )

    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "unavailable"

    assert float(
        get_module_state(hass, module_entry, 0x016C).state
    ) == pytest.approx(2531)

    publish_module(module_entry, parameters)

    await hass.async_block_till_done()

    assert float(hass.states.get(entity_id).state) == pytest.approx(1380)

    assert get_module_entity_id(
        hass, module_entry, parameter_id
    ) == entity_id


async def test_module_parameter_order_changed(hass, module_entry):

    entity_ids = {
        parameter_id: get_module_entity_id(
            hass, module_entry, parameter_id
        )
        for parameter_id in AVAILABLE_IDS
    }

    publish_module(
        module_entry,
        reversed(create_module_parameters()),
    )

    await hass.async_block_till_done()

    for parameter_id, entity_id in entity_ids.items():

        assert get_module_entity_id(
            hass, module_entry, parameter_id
        ) == entity_id

        assert hass.states.get(entity_id).state != "unavailable"


async def test_module_parameter_unit_changed(hass, module_entry):

    parameter_id = 0x016D

    parameters = [
        replace(
            parameter,
            unit_code=0x99,
            unit="0x99",
        )
        if parameter.id == parameter_id
        else parameter
        for parameter in create_module_parameters()
    ]

    publish_module(module_entry, parameters)

    await hass.async_block_till_done()

    state = get_module_state(hass, module_entry, parameter_id)

    assert state.state == "unavailable"

    publish_module(module_entry, create_module_parameters())

    await hass.async_block_till_done()

    state = get_module_state(hass, module_entry, parameter_id)

    assert float(state.state) == pytest.approx(1380)


async def test_module_parameter_precision_changed(
    hass,
    module_entry,
):
    parameter_id = 0x015F

    parameters = [
        replace(
            parameter,
            precision=3,
            raw_value=830,
            numeric_value=0.83,
        )
        if parameter.id == parameter_id
        else parameter
        for parameter in create_module_parameters()
    ]

    publish_module(module_entry, parameters)

    await hass.async_block_till_done()

    state = get_module_state(hass, module_entry, parameter_id)

    assert float(state.state) == pytest.approx(0.83)
    assert state.attributes["precision"] == 3
    assert state.attributes["raw_value"] == "0x033E"


async def test_module_parameter_name_changed(hass, module_entry):

    parameter_id = 0x016D

    entity_id = get_module_entity_id(
        hass, module_entry, parameter_id
    )

    parameters = [
        replace(parameter, name="Updated water flow name")
        if parameter.id == parameter_id
        else parameter
        for parameter in create_module_parameters()
    ]

    publish_module(module_entry, parameters)

    await hass.async_block_till_done()

    state = get_module_state(hass, module_entry, parameter_id)

    assert float(state.state) == pytest.approx(1380)
    assert state.attributes["original_name"] == "Updated water flow name"

    assert get_module_entity_id(
        hass, module_entry, parameter_id
    ) == entity_id


async def test_module_section_error(hass, module_entry):

    state = module_entry.runtime_data.state

    assert state.set_section_error(
        "module_status",
        "Module status timeout",
        state.session_id,
    )

    await hass.async_block_till_done()

    for parameter_id in AVAILABLE_IDS:

        sensor = get_module_state(
            hass, module_entry, parameter_id
        )

        assert sensor.state == "unavailable"

    publish_module(module_entry, create_module_parameters())

    await hass.async_block_till_done()

    for parameter_id in AVAILABLE_IDS:

        sensor = get_module_state(
            hass, module_entry, parameter_id
        )

        assert sensor.state != "unavailable"


async def test_module_disconnect_and_reconnect(hass, module_entry):

    state = module_entry.runtime_data.state

    entity_ids = {
        parameter_id: get_module_entity_id(
            hass, module_entry, parameter_id
        )
        for parameter_id in AVAILABLE_IDS
    }

    state.set_disconnected(
        state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    await hass.async_block_till_done()

    for entity_id in entity_ids.values():
        assert hass.states.get(entity_id).state == "unavailable"

    session_id = state.start_session()

    publish_module(module_entry, create_module_parameters())

    await hass.async_block_till_done()

    for entity_id in entity_ids.values():
        assert hass.states.get(entity_id).state == "unavailable"

    state.set_ready(session_id)

    await hass.async_block_till_done()

    for parameter_id, entity_id in entity_ids.items():

        assert hass.states.get(entity_id).state != "unavailable"

        assert get_module_entity_id(
            hass, module_entry, parameter_id
        ) == entity_id


async def test_module_rejects_old_session_data(hass, module_entry):

    state = module_entry.runtime_data.state

    old_session_id = state.session_id

    state.set_disconnected(
        old_session_id,
        "Connection lost",
        reconnecting=True,
    )

    new_session_id = state.start_session()

    assert new_session_id != old_session_id

    assert not state.update_module_status(
        create_module_parameters(),
        old_session_id,
    )

    state.set_ready(new_session_id)

    await hass.async_block_till_done()

    for parameter_id in AVAILABLE_IDS:

        sensor = get_module_state(
            hass, module_entry, parameter_id
        )

        assert sensor.state == "unavailable"

    publish_module(module_entry, create_module_parameters())

    await hass.async_block_till_done()

    for parameter_id in AVAILABLE_IDS:

        sensor = get_module_state(
            hass, module_entry, parameter_id
        )

        assert sensor.state != "unavailable"
