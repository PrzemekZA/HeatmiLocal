import base64
import struct

import pytest

from custom_components.heatmi_local.heatmi.decoders.basic import HeatPumpBasicDecoder


def create_zone_payload(target: int, minimum: int, maximum: int) -> bytes:
    data = bytearray(244)

    data[0x05] = 1

    struct.pack_into(">h", data, 0x0E, target)
    struct.pack_into(">h", data, 0x10, maximum)
    struct.pack_into(">h", data, 0x12, minimum)

    return bytes(data)


@pytest.mark.parametrize("dps_id", [106, 108])
@pytest.mark.parametrize(
    ("target", "minimum", "maximum"),
    [
        (30, 20, 45),
        (28, 28, 28),
        (30, 45, 20),
        (32, 32, 32),
    ],
)
def test_zone_temperature_limits(dps_id, target, minimum, maximum):
    data = create_zone_payload(target, minimum, maximum)

    zone = HeatPumpBasicDecoder.decode_zone(dps_id, data)

    assert zone.dps_id == dps_id
    assert zone.zone_number == (1 if dps_id == 106 else 2)
    assert zone.target_temperature == target
    assert zone.min_temperature == minimum
    assert zone.max_temperature == maximum


def test_independent_zone_temperature_limits():
    zone1_data = create_zone_payload(28, 28, 28)
    zone2_data = create_zone_payload(35, 20, 50)

    response = {
        "dps": {
            "106": base64.b64encode(zone1_data).decode("ascii"),
            "108": base64.b64encode(zone2_data).decode("ascii"),
        }
    }

    state = HeatPumpBasicDecoder.decode_dps(response)

    assert state.zone1 is not None
    assert state.zone2 is not None

    assert state.zone1.target_temperature == 28
    assert state.zone1.min_temperature == 28
    assert state.zone1.max_temperature == 28

    assert state.zone2.target_temperature == 35
    assert state.zone2.min_temperature == 20
    assert state.zone2.max_temperature == 50