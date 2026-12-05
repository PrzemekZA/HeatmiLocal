"""Tests for the Heatmi runtime state."""

from dataclasses import FrozenInstanceError, replace

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicState,
    HeatPumpDhwState,
    HeatPumpZoneState,
    HeatingEmitterType,
)

from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)

from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatPumpStatusParameter,
)

from custom_components.heatmi_local.heatmi.decoders.module_status import (
    HeatPumpModuleStatusParameter,
)

from custom_components.heatmi_local.heatmi.dictionary import (
    HeatmiDictionary,
)

from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrides,
    HeatmiDictionarySection,
)

from custom_components.heatmi_local.heatmi.dictionary_resolver import (
    HeatmiDictionaryResolver,
)

from custom_components.heatmi_local.heatmi.state import (
    HeatmiConnectionStatus,
    HeatmiState,
    HeatmiStateSection,
)


def create_zone(
    zone_number=1,
    emitter_type=HeatingEmitterType.FLOOR_HEATING,
    target=30,
):

    return HeatPumpZoneState(
        dps_id=106 if zone_number == 1 else 108,
        zone_number=zone_number,
        enabled=True,
        target_temperature=target,
        additional_temperature_1=30,
        additional_temperature_2=30,
        measured_temperature=28.5,
        heating_emitter_type=emitter_type,
        heating_active=True,
        raw_data=bytes(244),
    )


def create_dhw(target=54):

    return HeatPumpDhwState(
        dps_id=110,
        enabled=True,
        target_temperature=target,
        max_temperature=60,
        min_temperature=20,
        current_temperature=48.5,
        heating_active=False,
        raw_data=bytes(244),
    )


def create_parameter(**kwargs):

    defaults = {
        "group_index": 0,
        "index": 0,
        "id": 0x019B,
        "name": "Temperature",
        "format": 0x0001,
        "raw_value": 30,
        "raw_min_value": 20,
        "raw_max_value": 60,
        "value": 30,
        "min_value": 20,
        "max_value": 60,
        "unit": "°C",
    }

    defaults.update(kwargs)

    return HeatPumpConfigurationParameter(**defaults)


def create_curve(raw_value=5, zone_number=1, **kwargs):

    defaults = {
        "id": 0x01B5 if zone_number == 1 else 0x01B7,
        "name": f"Zone {zone_number} heating curve",
        "format": 0x0043,
        "raw_value": raw_value,
        "raw_min_value": 0,
        "raw_max_value": 17,
        "value": f"Curve {raw_value}",
        "min_value": "OFF",
        "max_value": "CURVE#9",
        "unit": "",
    }

    defaults.update(kwargs)

    return create_parameter(**defaults)


def create_system_parameter(index=1):

    return HeatPumpStatusParameter(
        index=index,
        name="Temperature",
        format=0x0101,
        raw_value=225,
        value=22.5,
        unit="°C",
    )


def create_module_parameter(parameter_id=0x0146):

    return HeatPumpModuleStatusParameter(
        id=parameter_id,
        name="Module parameter",
        flags=0,
        precision=0,
        unit_code=0x10,
        raw_value=141,
        numeric_value=141,
        unit="step",
    )


def create_resolver():

    dictionary = HeatmiDictionary(device_id="test-device")

    configuration = HeatPumpConfiguration(
        groups=[
            HeatPumpParameterGroup(
                index=0,
                id=0x018C,
                name="Parameters",
                flags=0x0000,
            ),
            HeatPumpParameterGroup(
                index=1,
                id=0x018D,
                name="System parameters",
                flags=0x0004,
            ),
            HeatPumpParameterGroup(
                index=2,
                id=0x018E,
                name="Hidden group",
                flags=0x1012,
            ),
        ],
        enum_dictionaries={
            0x23: [
                HeatPumpEnumItem(
                    id=0x0300,
                    dictionary_id=0x23,
                    index=0,
                    name="OFF",
                ),
            ],
        },
    )

    dictionary.update_configuration_definitions(configuration)

    overrides = HeatmiDictionaryOverrides(
        device_id="test-device"
    )

    return HeatmiDictionaryResolver(dictionary, overrides)


@pytest.fixture
def state():

    return HeatmiState(create_resolver())


@pytest.fixture
def connected_state(state):

    state.start_session()
    state.set_ready(state.session_id)

    return state


def test_initial_state(state):

    assert state.connection_status == (
        HeatmiConnectionStatus.DISCONNECTED
    )

    assert state.session_id == 0
    assert not state.is_connected
    assert not state.is_ready
    assert state.connected_at is None
    assert state.disconnected_at is None
    assert state.last_connection_error is None


@pytest.mark.parametrize(
    "section_name",
    [
        "zone1",
        "zone2",
        "dhw",
        "system_status",
        "module_status",
    ],
)
def test_initial_sections(state, section_name):

    section = getattr(state, section_name)

    assert not section.available
    assert not section.has_data
    assert not section.is_stale
    assert section.data is None
    assert section.last_updated is None


def test_section_immutable():

    section = HeatmiStateSection(data=10)

    with pytest.raises(FrozenInstanceError):
        section.available = True


@pytest.mark.parametrize(
    ("reconnecting", "expected"),
    [
        (False, HeatmiConnectionStatus.CONNECTING),
        (True, HeatmiConnectionStatus.RECONNECTING),
    ],
)
def test_connecting(state, reconnecting, expected):

    state.set_connecting(reconnecting)

    assert state.connection_status == expected
    assert not state.is_connected


def test_start_session(state):

    session_id = state.start_session()

    assert session_id == 1
    assert state.is_connected
    assert not state.is_ready

    assert state.connection_status == (
        HeatmiConnectionStatus.SYNCHRONIZING
    )

    assert state.connected_at.tzinfo is not None


def test_set_ready(state):

    session_id = state.start_session()

    assert state.set_ready(session_id)
    assert state.is_ready


def test_set_ready_without_connection(state):

    assert not state.set_ready(0)


def test_session_increments(state):

    first = state.start_session()
    second = state.start_session()

    assert second == first + 1


def test_disconnect(connected_state):

    state = connected_state

    assert state.set_disconnected(
        state.session_id, "Connection lost"
    )

    assert not state.is_connected
    assert not state.is_ready

    assert state.last_connection_error == "Connection lost"
    assert state.disconnected_at.tzinfo is not None


def test_reconnecting(connected_state):

    state = connected_state

    state.set_disconnected(
        state.session_id,
        "Connection lost",
        reconnecting=True,
    )

    assert state.connection_status == (
        HeatmiConnectionStatus.RECONNECTING
    )


def test_old_session_disconnect_ignored(state):

    old_session = state.start_session()
    new_session = state.start_session()

    assert not state.set_disconnected(old_session)
    assert state.session_id == new_session
    assert state.is_connected


def test_old_session_ready_ignored(state):

    old_session = state.start_session()
    state.start_session()

    assert not state.set_ready(old_session)
    assert not state.is_ready


def test_update_basic(connected_state):

    state = connected_state

    report = HeatPumpBasicState(
        zone1=create_zone(1),
        zone2=create_zone(2),
        dhw=create_dhw(),
    )

    assert state.update_basic(report, state.session_id)

    assert state.zone1.available
    assert state.zone2.available
    assert state.dhw.available

    assert state.zone1.data.target_temperature == 30
    assert state.dhw.data.target_temperature == 54

    assert state.zone1.last_updated == state.dhw.last_updated


def test_partial_basic_update(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(),
            dhw=create_dhw(),
        ),
        state.session_id,
    )

    old_zone = state.zone1

    state.update_basic(
        HeatPumpBasicState(dhw=create_dhw(55)),
        state.session_id,
    )

    assert state.zone1 is old_zone
    assert state.dhw.data.target_temperature == 55


def test_empty_basic_report(connected_state):

    state = connected_state

    assert not state.update_basic(
        HeatPumpBasicState(), state.session_id
    )


def test_invalid_zone_assignment(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_basic(
            HeatPumpBasicState(zone1=create_zone(2)),
            state.session_id,
        )


def test_basic_update_while_disconnected(state):

    assert not state.update_basic(
        HeatPumpBasicState(zone1=create_zone()),
        state.session_id,
    )


def test_old_basic_report_ignored(state):

    old_session = state.start_session()
    state.start_session()

    assert not state.update_basic(
        HeatPumpBasicState(zone1=create_zone()),
        old_session,
    )

    assert not state.zone1.has_data


def test_preserve_basic_data_after_disconnect(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(zone1=create_zone()),
        state.session_id,
    )

    original = state.zone1

    state.set_disconnected(state.session_id)

    assert state.zone1.has_data
    assert state.zone1.is_stale
    assert not state.zone1.available
    assert state.zone1.data == original.data
    assert state.zone1.last_updated == original.last_updated


def test_reconnect_requires_fresh_data(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(),
            dhw=create_dhw(),
        ),
        state.session_id,
    )

    state.set_disconnected(state.session_id)

    new_session = state.start_session()

    assert not state.zone1.available
    assert not state.dhw.available

    state.update_basic(
        HeatPumpBasicState(dhw=create_dhw(55)),
        new_session,
    )

    assert state.dhw.available
    assert state.dhw.session_id == new_session
    assert not state.zone1.available


def test_system_status(connected_state):

    state = connected_state

    state.update_system_status(
        [
            create_system_parameter(2),
            create_system_parameter(1),
        ],
        state.session_id,
    )

    assert state.system_status.available
    assert len(state.system_status.data) == 2

    assert state.get_system_parameter(1).value == 22.5


@pytest.mark.parametrize(
    "indexes",
    [
        [],
        [2],
        [1, 1],
        [1, 3],
    ],
)
def test_invalid_system_status(connected_state, indexes):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_system_status(
            [create_system_parameter(i) for i in indexes],
            state.session_id,
        )


def test_module_status(connected_state):

    state = connected_state

    state.update_module_status(
        [create_module_parameter()],
        state.session_id,
    )

    assert state.module_status.available

    assert state.get_module_parameter(0x0146).value == 141


def test_empty_module_status(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_module_status([], state.session_id)


def test_duplicate_module_ids(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_module_status(
            [
                create_module_parameter(),
                create_module_parameter(),
            ],
            state.session_id,
        )


def test_parameter_group(connected_state):

    state = connected_state

    assert state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    assert state.get_parameter_group(0).available
    assert state.get_parameter(0, 0).raw_value == 30
    assert state.get_parameter_by_id(0x019B).value == 30


def test_parameter_group_replaces_snapshot(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [
            create_parameter(),
            create_parameter(index=1, id=0x019C),
        ],
        state.session_id,
    )

    state.update_parameter_group(
        0,
        [create_parameter(raw_value=35, value=35)],
        state.session_id,
    )

    assert state.parameter_count == 1
    assert state.get_parameter(0, 0).value == 35
    assert state.get_parameter_by_id(0x019C) is None


@pytest.mark.parametrize("group_index", [-1, 256, "0", True])
def test_invalid_group_index(state, group_index):

    with pytest.raises(ValueError):
        state.get_parameter_group(group_index)


def test_empty_parameter_group(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_parameter_group(
            0, [], state.session_id
        )


def test_wrong_parameter_group(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_parameter_group(
            0,
            [create_parameter(group_index=1)],
            state.session_id,
        )


def test_invalid_parameter_indexes(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_parameter_group(
            0,
            [create_parameter(index=2)],
            state.session_id,
        )


def test_duplicate_parameter_ids(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_parameter_group(
            0,
            [
                create_parameter(),
                create_parameter(index=1),
            ],
            state.session_id,
        )


def test_missing_parameter_values(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.update_parameter_group(
            0,
            [create_parameter(value=None)],
            state.session_id,
        )


def test_parameter_group_matches_dictionary(connected_state):

    state = connected_state

    dictionary = state.dictionary_resolver.dictionary

    dictionary.update_parameter_group(
        0,
        [
            create_parameter(),
            create_parameter(index=1, id=0x019C),
        ],
    )

    with pytest.raises(ValueError, match="definitions"):

        state.update_parameter_group(
            0,
            [create_parameter()],
            state.session_id,
        )


def test_parameter_group_mapping_read_only(state):

    with pytest.raises(TypeError):
        state.parameter_groups[0] = HeatmiStateSection()


def test_parameter_counts(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    state.update_parameter_group(
        1,
        [create_parameter(group_index=1, id=0x0200)],
        state.session_id,
    )

    assert state.parameter_count == 2
    assert state.available_parameter_count == 2
    assert state.available_parameter_group_count == 2

    state.set_disconnected(state.session_id)

    assert state.parameter_count == 2
    assert state.available_parameter_count == 0
    assert state.available_parameter_group_count == 0


def test_all_parameter_groups(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    assert state.has_all_parameter_groups([0])
    assert not state.has_all_parameter_groups([0, 1])

    state.set_disconnected(state.session_id)

    assert not state.has_all_parameter_groups([0])

    assert state.has_all_parameter_groups(
        [0], available_only=False
    )


def test_group_names_before_connection(state):

    groups = state.get_parameter_groups_info()

    assert len(groups) == 3
    assert groups[0].number == 1
    assert groups[0].original_name == "Parameters"
    assert groups[0].display_name == "Parameters"
    assert not groups[0].available


def test_custom_group_name(state):

    resolver = state.dictionary_resolver

    resolver.overrides.set_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
        "My parameters",
    )

    state.notify_dictionary_changed()

    group = state.get_parameter_group_info(0)

    assert group.original_name == "Parameters"
    assert group.custom_name == "My parameters"
    assert group.display_name == "My parameters"


def test_group_name_fallback():

    state = HeatmiState()

    group = state.get_parameter_group_info(0)

    assert group.display_name == "Group 01"
    assert group.original_name is None
    assert group.custom_name is None
    assert not group.is_visible


def test_dictionary_change_preserves_timestamp(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    original = state.get_parameter_group(0)

    state.dictionary_resolver.overrides.set_override(
        HeatmiDictionarySection.GROUP_NAMES,
        "018C",
        "New name",
    )

    state.notify_dictionary_changed()

    assert state.get_parameter_group(0) is original

    assert state.get_parameter_group_name(0) == "New name"


def test_changed_group_identity_invalidates_data(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    dictionary = state.dictionary_resolver.dictionary

    configuration = dictionary.configuration.configuration

    configuration.groups[0] = replace(
        configuration.groups[0],
        id=0x0200,
    )

    state.notify_dictionary_changed()

    assert not state.get_parameter_group(0).has_data


def test_resolver_device_mismatch(state):

    other = HeatmiDictionaryResolver(
        HeatmiDictionary(device_id="other"),
        HeatmiDictionaryOverrides(device_id="other"),
    )

    with pytest.raises(ValueError):
        state.set_dictionary_resolver(other)


def test_visible_groups(state):

    groups = state.get_visible_parameter_groups()

    assert [group.index for group in groups] == [0, 1]

    assert len(state.get_parameter_groups_info()) == 3


@pytest.mark.parametrize(
    ("group_index", "expected"),
    [
        (0, True),
        (1, True),
        (2, False),
        (3, False),
    ],
)
def test_group_visibility(state, group_index, expected):

    assert state.is_parameter_group_visible(
        group_index
    ) is expected


def test_hidden_group_data_retained(connected_state):

    state = connected_state

    parameter = create_parameter(
        group_index=2,
        id=0x0200,
    )

    state.update_parameter_group(
        2, [parameter], state.session_id
    )

    assert state.get_parameter_by_id(0x0200) == parameter

    assert not state.is_parameter_visible(0x0200)
    assert not state.is_parameter_writable(0x0200)

    assert state.get_visible_parameters(2) == ()

    group = state.get_parameter_group_info(2)

    assert group.parameter_count == 1
    assert group.visible_parameter_count == 0


def test_hidden_parameter(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [
            create_parameter(),
            create_parameter(
                index=1,
                id=0x019C,
                format=0x0401,
            ),
        ],
        state.session_id,
    )

    assert state.parameter_count == 2

    assert len(state.get_visible_parameters(0)) == 1

    assert state.is_parameter_visible(0x019B)
    assert not state.is_parameter_visible(0x019C)
    assert not state.is_parameter_writable(0x019C)


def test_read_only_parameter(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter(format=0x0801)],
        state.session_id,
    )

    assert state.is_parameter_visible(0x019B)
    assert not state.is_parameter_writable(0x019B)


def test_writable_parameter(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    assert state.is_parameter_writable(0x019B)


def test_parameter_not_writable_during_sync(state):

    state.start_session()

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    assert not state.is_parameter_writable(0x019B)


def test_unknown_group_not_visible():

    state = HeatmiState()

    state.start_session()
    state.set_ready(state.session_id)

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    assert state.parameter_count == 1
    assert not state.is_parameter_visible(0x019B)
    assert not state.is_parameter_writable(0x019B)


def test_dictionary_editor_keeps_hidden_groups(state):

    entries = state.dictionary_resolver.get_entries(
        HeatmiDictionarySection.GROUP_NAMES
    )

    assert len(entries) == 3

    assert any(
        entry.key == "018E"
        for entry in entries
    )


def test_stale_parameter_not_writable(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    state.set_disconnected(state.session_id)

    assert not state.is_parameter_writable(0x019B)
    assert state.get_parameter_by_id(0x019B) is None

    assert state.get_parameter_by_id(
        0x019B, available_only=False
    ) is not None


@pytest.mark.parametrize(
    ("emitter", "expected"),
    [
        (
            HeatingEmitterType.FLOOR_HEATING,
            (*range(0, 9), 17),
        ),
        (
            HeatingEmitterType.RADIATOR,
            (0, *range(9, 18)),
        ),
        (
            HeatingEmitterType.CONVECTOR,
            (),
        ),
        (
            None,
            (),
        ),
    ],
)
def test_allowed_heating_curves(
    connected_state, emitter, expected
):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(emitter_type=emitter)
        ),
        state.session_id,
    )

    assert state.get_allowed_heating_curves(1) == expected


@pytest.mark.parametrize(
    ("emitter", "curve", "expected"),
    [
        (HeatingEmitterType.FLOOR_HEATING, 5, True),
        (HeatingEmitterType.FLOOR_HEATING, 12, False),
        (HeatingEmitterType.FLOOR_HEATING, 17, True),
        (HeatingEmitterType.RADIATOR, 5, False),
        (HeatingEmitterType.RADIATOR, 12, True),
        (HeatingEmitterType.RADIATOR, 17, True),
        (HeatingEmitterType.CONVECTOR, 0, False),
        (HeatingEmitterType.CONVECTOR, 17, False),
        (None, 0, False),
    ],
)
def test_heating_curve_validation(
    connected_state, emitter, curve, expected
):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(emitter_type=emitter)
        ),
        state.session_id,
    )

    assert state.is_heating_curve_allowed(
        1, curve
    ) is expected


def test_actual_incompatible_curve_retained(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(
                emitter_type=HeatingEmitterType.FLOOR_HEATING
            )
        ),
        state.session_id,
    )

    state.update_parameter_group(
        0,
        [create_curve(raw_value=12)],
        state.session_id,
    )

    assert state.get_heating_curve(1) == 12

    assert state.is_current_heating_curve_compatible(1) is False

    assert not state.is_heating_curve_allowed(1, 12)


def test_convector_curve_not_writable(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(
                emitter_type=HeatingEmitterType.CONVECTOR
            )
        ),
        state.session_id,
    )

    state.update_parameter_group(
        0,
        [create_curve(raw_value=5)],
        state.session_id,
    )

    assert state.get_heating_curve(1) == 5
    assert not state.is_parameter_writable(0x01B5)

    assert state.is_current_heating_curve_compatible(1) is None


def test_heating_curve_without_emitter(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_curve()],
        state.session_id,
    )

    assert state.get_heating_curve(1) == 5
    assert not state.is_parameter_writable(0x01B5)


def test_independent_zone_curves(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(
                1, HeatingEmitterType.FLOOR_HEATING
            ),
            zone2=create_zone(
                2, HeatingEmitterType.RADIATOR
            ),
        ),
        state.session_id,
    )

    state.update_parameter_group(
        0,
        [
            create_curve(raw_value=5),
            create_curve(
                raw_value=12,
                zone_number=2,
                index=1,
            ),
        ],
        state.session_id,
    )

    assert state.get_heating_curve(1) == 5
    assert state.get_heating_curve(2) == 12

    assert state.is_current_heating_curve_compatible(1)
    assert state.is_current_heating_curve_compatible(2)


def test_heating_curves_after_disconnect(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(zone1=create_zone()),
        state.session_id,
    )

    state.set_disconnected(state.session_id)

    assert state.get_allowed_heating_curves(1) == ()


@pytest.mark.parametrize("zone_number", [0, 3, -1, True])
def test_invalid_zone_number(state, zone_number):

    with pytest.raises(ValueError):
        state.get_zone(zone_number)


def test_section_error_preserves_data(connected_state):

    state = connected_state

    state.update_basic(
        HeatPumpBasicState(zone1=create_zone()),
        state.session_id,
    )

    original = state.zone1

    state.set_section_error(
        "zone1", "Timeout", state.session_id
    )

    assert state.zone1.is_stale
    assert state.zone1.data == original.data
    assert state.zone1.last_updated == original.last_updated
    assert state.zone1.last_error == "Timeout"

    assert state.is_ready


def test_successful_update_clears_error(connected_state):

    state = connected_state

    state.set_section_error(
        "dhw", "Timeout", state.session_id
    )

    state.update_basic(
        HeatPumpBasicState(dhw=create_dhw()),
        state.session_id,
    )

    assert state.dhw.available
    assert state.dhw.last_error is None


def test_parameter_group_error(connected_state):

    state = connected_state

    state.update_parameter_group(
        0,
        [create_parameter()],
        state.session_id,
    )

    state.set_section_error(
        "parameter_group:0",
        "Timeout",
        state.session_id,
    )

    section = state.get_parameter_group(0)

    assert section.is_stale
    assert section.last_error == "Timeout"


def test_unknown_section_error(connected_state):

    state = connected_state

    with pytest.raises(ValueError):

        state.set_section_error(
            "unknown", "Timeout", state.session_id
        )


def test_callback(state):

    events = []

    state.add_callback(events.append)

    state.start_session()

    assert "connection" in events[-1]


def test_basic_callback(connected_state):

    state = connected_state

    events = []

    state.add_callback(events.append)

    state.update_basic(
        HeatPumpBasicState(
            zone1=create_zone(),
            dhw=create_dhw(),
        ),
        state.session_id,
    )

    assert events == [
        frozenset({"zone1", "dhw"})
    ]


def test_duplicate_callback(state):

    events = []

    state.add_callback(events.append)
    state.add_callback(events.append)

    state.start_session()

    assert len(events) == 1


def test_remove_callback(state):

    events = []

    state.add_callback(events.append)
    state.remove_callback(events.append)

    state.start_session()

    assert events == []


def test_callback_exception_does_not_stop_others(state):

    events = []

    def failing_callback(sections):
        raise RuntimeError("Callback failed")

    state.add_callback(failing_callback)
    state.add_callback(events.append)

    state.start_session()

    assert len(events) == 1


def test_dictionary_change_callback(state):

    events = []

    state.add_callback(events.append)

    state.notify_dictionary_changed()

    assert "dictionary" in events[-1]
    assert "parameter_group:0" in events[-1]


def test_old_session_parameter_update_ignored(state):

    old_session = state.start_session()
    state.start_session()

    assert not state.update_parameter_group(
        0,
        [create_parameter()],
        old_session,
    )

    assert state.parameter_count == 0


def test_old_session_system_update_ignored(state):

    old_session = state.start_session()
    state.start_session()

    assert not state.update_system_status(
        [create_system_parameter()],
        old_session,
    )


def test_old_session_module_update_ignored(state):

    old_session = state.start_session()
    state.start_session()

    assert not state.update_module_status(
        [create_module_parameter()],
        old_session,
    )


def test_old_session_error_ignored(state):

    old_session = state.start_session()
    state.start_session()

    assert not state.set_section_error(
        "zone1", "Old error", old_session
    )

    assert state.zone1.last_error is None