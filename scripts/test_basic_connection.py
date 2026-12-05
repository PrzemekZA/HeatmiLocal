
"""Test basic Heatmi decoding using a real heat pump."""

import asyncio
import logging
from datetime import datetime
from getpass import getpass

from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.decoders.basic import (
    HeatPumpBasicDecoder,
    HeatPumpZoneState,
    HeatPumpDhwState,
)


def format_boolean(value: bool | None) -> str:
    if value is True:
        return "ON"

    if value is False:
        return "OFF"

    return "UNKNOWN"


def print_zone(zone: HeatPumpZoneState) -> None:
    print(f"\nZONE {zone.zone_number} (DPS {zone.dps_id})")
    print(f"  Enabled:                  {format_boolean(zone.enabled)}")
    print(f"  Target temperature:       {zone.target_temperature} °C")
    print(f"  Measured temperature:     {zone.measured_temperature:.1f} °C")
    print(f"  Additional temperature 1: {zone.additional_temperature_1} °C")
    print(f"  Additional temperature 2: {zone.additional_temperature_2} °C")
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

        if state.zone2 is not None:
            received_dps.add(state.zone2.dps_id)
            print_zone(state.zone2)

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
        print("Test duration: 60 seconds.")
        print("Press Ctrl+C to stop.")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60)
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

        print("Disconnected.")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nTest stopped by user.")
