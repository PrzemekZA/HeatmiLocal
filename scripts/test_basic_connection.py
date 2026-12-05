"""Test basic Heatmi decoding using a real heat pump."""

import asyncio
import logging
from datetime import datetime
from getpass import getpass

from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatingEmitterType,
    HeatPumpBasicDecoder,
    HeatPumpZoneState,
    HeatPumpDhwState,
    get_allowed_heating_curves,
)


TEST_DURATION = 300


def format_boolean(value: bool | None) -> str:
    if value is True:
        return "ON"

    if value is False:
        return "OFF"

    return "UNKNOWN"


def format_heating_emitter_type(
    emitter_type: HeatingEmitterType | None,
) -> str:

    if emitter_type == HeatingEmitterType.RADIATOR:
        return "GRZ - Radiator"

    if emitter_type == HeatingEmitterType.CONVECTOR:
        return "KON - Convector"

    if emitter_type == HeatingEmitterType.FLOOR_HEATING:
        return "PDG - Floor heating"

    return "UNKNOWN"


def format_heating_curve(raw: int) -> str:
    if raw == 0:
        return "OFF"

    if 1 <= raw <= 8:
        return f"CURVE#{raw}.L"

    if 9 <= raw <= 16:
        return f"CURVE#{raw - 8}.H"

    if raw == 17:
        return "CURVE#9"

    return f"UNKNOWN ({raw})"


def format_allowed_heating_curves(
    emitter_type: HeatingEmitterType | None,
) -> str:

    allowed_curves = get_allowed_heating_curves(emitter_type)

    if not allowed_curves:
        return "CHANGE NOT ALLOWED"

    return ", ".join(format_heating_curve(value) for value in allowed_curves)


def print_zone(zone: HeatPumpZoneState) -> None:
    emitter_raw = zone.raw_data[HeatPumpBasicDecoder.OFFSET_HEATING_EMITTER_TYPE]
    emitter_name = format_heating_emitter_type(zone.heating_emitter_type)
    allowed_curves = format_allowed_heating_curves(zone.heating_emitter_type)

    print(f"\nZONE {zone.zone_number} (DPS {zone.dps_id})")
    print(f"  Enabled:                  {format_boolean(zone.enabled)}")
    print(f"  Target temperature:       {zone.target_temperature} °C")
    print(f"  Measured temperature:     {zone.measured_temperature:.1f} °C")
    print(f"  Additional temperature 1: {zone.additional_temperature_1} °C")
    print(f"  Additional temperature 2: {zone.additional_temperature_2} °C")
    print(f"  Heating emitter type:     {emitter_name}")
    print(f"  Heating emitter RAW:      0x{emitter_raw:02X}")
    print(f"  Allowed heating curves:   {allowed_curves}")

    if zone.zone_number == 2:
        print("  Emitter type mapping:     UNCONFIRMED FOR ZONE 2")

    print(f"  Heating active (unconfirmed): {format_boolean(zone.heating_active)}")


def print_dhw(dhw: HeatPumpDhwState) -> None:
    print(f"\nDHW (DPS {dhw.dps_id})")
    print(f"  Enabled:                  {format_boolean(dhw.enabled)}")
    print(f"  Target temperature:       {dhw.target_temperature} °C")
    print(f"  Current temperature:      {dhw.current_temperature:.1f} °C")
    print(f"  Minimum temperature:      {dhw.min_temperature} °C")
    print(f"  Maximum temperature:      {dhw.max_temperature} °C")
    print(f"  Heating active (unconfirmed): {format_boolean(dhw.heating_active)}")


async def main() -> None:
    ip_address = input("Heat pump IP address: ").strip()
    device_id = input("Device ID: ").strip()
    local_key = getpass("Local key: ")

    device = TuyaDevice33(ip_address, device_id, local_key)

    stop_event = asyncio.Event()
    received_dps = set()
    report_count = 0

    last_emitter_raw: dict[int, int] = {}
    observed_emitter_types: dict[int, set[int]] = {}
    emitter_changes: list[tuple[datetime, int, int, int]] = []

    def monitor_emitter_type(zone: HeatPumpZoneState) -> None:
        zone_number = zone.zone_number
        current_raw = zone.raw_data[HeatPumpBasicDecoder.OFFSET_HEATING_EMITTER_TYPE]

        observed_emitter_types.setdefault(zone_number, set()).add(current_raw)

        if zone_number not in last_emitter_raw:
            last_emitter_raw[zone_number] = current_raw
            return

        previous_raw = last_emitter_raw[zone_number]

        if previous_raw == current_raw:
            return

        previous_type = HeatPumpBasicDecoder.decode_heating_emitter_type(previous_raw)
        current_type = zone.heating_emitter_type

        previous_name = format_heating_emitter_type(previous_type)
        current_name = format_heating_emitter_type(current_type)

        change_time = datetime.now()

        emitter_changes.append((change_time, zone_number, previous_raw, current_raw))

        print("\n" + "!" * 65)
        print(f"HEATING EMITTER TYPE CHANGED - ZONE {zone_number}")
        print(f"Time:     {change_time:%H:%M:%S}")
        print(f"Previous: {previous_name} (0x{previous_raw:02X})")
        print(f"Current:  {current_name} (0x{current_raw:02X})")
        print(f"Allowed:  {format_allowed_heating_curves(current_type)}")
        print("!" * 65)

        last_emitter_raw[zone_number] = current_raw

    def on_dps_received(response: dict) -> None:
        nonlocal report_count

        state = HeatPumpBasicDecoder.decode_dps(response)

        if state.zone1 is None and state.zone2 is None and state.dhw is None:
            return

        report_count += 1

        print("\n" + "=" * 65)
        print(f"Report #{report_count} - {datetime.now():%H:%M:%S}")
        print("=" * 65)

        if state.zone1 is not None:
            received_dps.add(state.zone1.dps_id)
            print_zone(state.zone1)
            monitor_emitter_type(state.zone1)

        if state.zone2 is not None:
            received_dps.add(state.zone2.dps_id)
            print_zone(state.zone2)
            monitor_emitter_type(state.zone2)

        if state.dhw is not None:
            received_dps.add(state.dhw.dps_id)
            print_dhw(state.dhw)

    def on_communication_error(error: Exception) -> None:
        print(f"\nCommunication error: {error}")
        stop_event.set()

    device.add_dps_callback(on_dps_received)
    device.add_error_callback(on_communication_error)

    try:
        print("\nConnecting to heat pump...")

        await device.connect()
        await device.start_communication()
        await device.get_dps()

        print("Connected.")
        print("Waiting for automatic DPS reports...")
        print(f"Test duration: {TEST_DURATION} seconds.")
        print("Press Ctrl+C to stop.")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=TEST_DURATION)
        except TimeoutError:
            pass

    finally:
        await device.disconnect()

        print("\n" + "=" * 65)
        print("TEST SUMMARY")
        print("=" * 65)
        print(f"Basic reports received: {report_count}")

        for dps_id in (106, 108, 110):
            status = "RECEIVED" if dps_id in received_dps else "NOT RECEIVED"
            print(f"DPS {dps_id}: {status}")

        print("\nHEATING EMITTER TYPES")

        for zone_number in (1, 2):
            print(f"\nZone {zone_number}:")

            raw_values = observed_emitter_types.get(zone_number, set())

            if not raw_values:
                print("  No data received.")
                continue

            for raw in sorted(raw_values):
                emitter_type = HeatPumpBasicDecoder.decode_heating_emitter_type(raw)
                emitter_name = format_heating_emitter_type(emitter_type)

                print(f"  Observed: 0x{raw:02X} - {emitter_name}")

            current_raw = last_emitter_raw[zone_number]
            current_type = HeatPumpBasicDecoder.decode_heating_emitter_type(current_raw)

            print(f"  Final type: {format_heating_emitter_type(current_type)}")
            print(f"  Final RAW:  0x{current_raw:02X}")
            print(f"  Allowed:    {format_allowed_heating_curves(current_type)}")

            if zone_number == 2:
                print("  Emitter type mapping remains unconfirmed.")

        print("\nHEATING EMITTER TYPE CHANGES")
        print(f"Total changes: {len(emitter_changes)}")

        for change_time, zone_number, previous_raw, current_raw in emitter_changes:
            previous_type = HeatPumpBasicDecoder.decode_heating_emitter_type(previous_raw)
            current_type = HeatPumpBasicDecoder.decode_heating_emitter_type(current_raw)

            previous_name = format_heating_emitter_type(previous_type)
            current_name = format_heating_emitter_type(current_type)

            print(
                f"  {change_time:%H:%M:%S} | "
                f"Zone {zone_number} | "
                f"0x{previous_raw:02X} ({previous_name}) -> "
                f"0x{current_raw:02X} ({current_name})"
            )

        print("\nDisconnected.")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nTest stopped by user.")