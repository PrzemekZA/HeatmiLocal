
"""Test local communication with a real Heatmi heat pump."""

import asyncio
import base64
import getpass
import logging
import struct
import time

from custom_components.heatmi_local.heatmi.device import TuyaDevice33


TEST_DURATION = 60.0

received_dps = {}
packet_count = 0


def decode_dhw(value: str) -> None:
    """Decode basic DHW information from DPS 110."""

    try:
        data = base64.b64decode(value, validate=True)

        if len(data) < 30:
            print("DPS 110: Invalid data length.")
            return

        enabled = data[0x05] == 1

        target_temperature = struct.unpack_from(">H", data, 0x0E)[0]
        max_temperature = struct.unpack_from(">H", data, 0x10)[0]
        min_temperature = struct.unpack_from(">H", data, 0x12)[0]

        current_temperature = struct.unpack_from(">h", data, 0x1C)[0] / 10.0

        print()
        print("========== DHW STATUS ==========")
        print(f"Enabled:             {enabled}")
        print(f"Current temperature: {current_temperature:.1f} °C")
        print(f"Target temperature:  {target_temperature} °C")
        print(f"Minimum temperature: {min_temperature} °C")
        print(f"Maximum temperature: {max_temperature} °C")
        print("================================")
        print()

    except (ValueError, struct.error) as error:
        print(f"Unable to decode DPS 110: {error}")


def on_dps_received(response: dict) -> None:
    """Process received DPS values."""

    global packet_count

    packet_count += 1

    dps = response.get("dps", {})

    print()
    print(f"Received DPS packet #{packet_count}")

    for dps_id, value in dps.items():
        is_new = dps_id not in received_dps
        changed = is_new or received_dps[dps_id] != value

        received_dps[dps_id] = value

        status = "NEW" if is_new else "CHANGED" if changed else "UNCHANGED"

        print(f"DPS {dps_id:>3} [{status}]: {value}")

        if dps_id == "110" and isinstance(value, str) and changed:
            decode_dhw(value)


async def main() -> None:
    """Run the connection test."""

    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    print("Heatmi Local - TCP connection test")
    print()

    ip_address = input("Heat pump IP address: ").strip()
    device_id = input("Device ID: ").strip()
    local_key = getpass.getpass("Local Key: ")

    device = TuyaDevice33(ip_address, device_id, local_key)

    communication_failed = asyncio.Event()

    def on_communication_error(error: Exception) -> None:
        print(f"Communication error: {error}")
        communication_failed.set()

    device.add_dps_callback(on_dps_received)
    device.add_error_callback(on_communication_error)

    started = time.monotonic()

    try:
        await device.connect()

        print("TCP connection established.")

        await device.start_communication()

        print("Communication started.")

        sequence = await device.get_dps()

        print(f"Get DPS request sent. Sequence: {sequence}")
        print(f"Monitoring communication for {TEST_DURATION:.0f} seconds...")

        try:
            await asyncio.wait_for(
                communication_failed.wait(),
                timeout=TEST_DURATION,
            )

        except TimeoutError:
            print("Monitoring period completed.")

    except Exception as error:
        print(f"Test failed: {type(error).__name__}: {error}")

    finally:
        await device.disconnect()

        elapsed = time.monotonic() - started

        print()
        print("========== TEST SUMMARY ==========")
        print(f"Duration:             {elapsed:.2f} seconds")
        print(f"Received DPS packets: {packet_count}")
        print(f"Unique DPS:           {len(received_dps)}")
        print(f"DPS IDs:              {', '.join(sorted(received_dps, key=int))}")
        print(f"DPS 110 received:     {'110' in received_dps}")
        print(f"Communication error:  {communication_failed.is_set()}")
        print(f"Connected:            {device.is_connected}")
        print("==================================")
        print()


if __name__ == "__main__":
    try:
        asyncio.run(main())

    except KeyboardInterrupt:
        print("Test interrupted by user.")
