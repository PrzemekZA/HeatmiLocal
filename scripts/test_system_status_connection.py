
"""Test system status decoding using a real Heatmi heat pump."""

import asyncio
import base64
import logging
import time
from getpass import getpass

from custom_components.heatmi_local.heatmi.crypto import TuyaCrypto
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
    HeatPumpResponsePage,
)
from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatPumpSystemStatusDecoder,
    HeatmiSystemStatusDictionary,
)


def create_system_status_request() -> tuple[int, str]:
    """Create a system status request for DPS 137."""

    data = bytearray(244)

    data[0] = 0x02
    data[1:4] = TuyaCrypto.random_bytes(3)
    data[4] = 0x08

    transaction_id = int.from_bytes(data[0:4], "big")

    payload = base64.b64encode(data).decode("ascii")

    return transaction_id, payload


async def read_system_status(
    device: TuyaDevice33,
    collector: HeatPumpResponseCollector,
) -> HeatmiSystemStatusDictionary:

    transaction_id, payload = create_system_status_request()

    response_types = (0x0B, 0x0C, 0x0D)

    print("\n" + "=" * 85)
    print("REQUESTING SYSTEM STATUS")
    print("=" * 85)

    print(f"Transaction ID: 0x{transaction_id:08X}")
    print("Request DPS: 137")
    print("Expected response types: 0x0B, 0x0C, 0x0D")

    start_time = time.monotonic()

    try:
        await device.set_dps(137, payload)

        await collector.wait_for_responses(
            transaction_id,
            response_types,
            timeout=20.0,
        )

        elapsed = time.monotonic() - start_time

        print("\nAll response pages received.")
        print(f"Response time: {elapsed:.3f} seconds")

        parameters = HeatPumpSystemStatusDecoder.decode(
            collector, transaction_id
        )

        enums = HeatPumpSystemStatusDecoder.decode_system_status_enums(
            collector, transaction_id
        )

        dictionary = HeatmiSystemStatusDictionary.from_parameters(
            parameters, enums
        )

        print("\n" + "=" * 85)
        print("SYSTEM STATUS PARAMETERS")
        print("=" * 85)

        print(
            f"{'No.':>4} "
            f"{'Name':<25} "
            f"{'Format':<8} "
            f"{'RAW':<8} "
            f"{'Value':>15} "
            f"{'Unit':<6}"
        )

        print("-" * 85)

        for parameter in parameters:

            if isinstance(parameter.value, float):
                value = f"{parameter.value:.1f}"
            else:
                value = str(parameter.value)

            print(
                f"{parameter.index:>4} "
                f"{parameter.name:<25} "
                f"{parameter.format_hex:<8} "
                f"{parameter.raw_value_hex:<8} "
                f"{value:>15} "
                f"{parameter.unit:<6}"
            )

        print("\n" + "=" * 85)
        print("SYSTEM STATUS ENUM DICTIONARY")
        print("=" * 85)

        for item_id, name in sorted(enums.items()):
            print(f"0x{item_id:04X}: {name}")

        print("\n" + "=" * 85)
        print("TEST SUMMARY")
        print("=" * 85)

        print(f"Decoded parameters: {len(parameters)}")
        print(f"ENUM definitions: {len(enums)}")
        print(f"Cached definitions: {len(dictionary.definitions)}")
        print(f"Dictionary complete: {dictionary.is_complete}")

        for response_type in response_types:
            pages = collector.get_pages(transaction_id, response_type)

            print(
                f"Response 0x{response_type:02X}: "
                f"{len(pages)} page(s)"
            )

        # Test decoding using cached definitions.
        cached_parameters = HeatPumpSystemStatusDecoder.decode_values_only(
            collector, transaction_id, dictionary
        )

        values_match = cached_parameters == parameters

        print(f"Cached decoding matches full decoding: {values_match}")

        if not values_match:
            raise RuntimeError("Cached decoding does not match full decoding.")

        print("System status decoding: SUCCESS")

        return dictionary

    finally:
        collector.remove_transaction(transaction_id)


async def main() -> None:

    ip_address = input("Heat pump IP address: ").strip()
    device_id = input("Device ID: ").strip()
    local_key = getpass("Local key: ")

    device = TuyaDevice33(ip_address, device_id, local_key)
    collector = HeatPumpResponseCollector()

    def on_page_received(page: HeatPumpResponsePage) -> None:

        print(
            f"Page received: "
            f"DPS={page.dps_id}, "
            f"TX=0x{page.transaction_id:08X}, "
            f"Type=0x{page.response_type:02X}, "
            f"Page={page.page_index + 1}/{page.total_pages}, "
            f"Length={len(page.data)}"
        )

    def on_response_completed(
        transaction_id: int,
        response_type: int,
    ) -> None:

        print(
            f"Response completed: "
            f"TX=0x{transaction_id:08X}, "
            f"Type=0x{response_type:02X}"
        )

    def on_communication_error(error: Exception) -> None:
        print(f"\nCommunication error: {error}")

    collector.add_page_callback(on_page_received)
    collector.add_completed_callback(on_response_completed)

    device.add_dps_callback(collector.process_dps)
    device.add_error_callback(on_communication_error)

    try:
        print("\nConnecting to heat pump...")

        await device.connect()
        await device.start_communication()
        await device.get_dps()

        print("Connected.")

        await asyncio.sleep(2)

        await read_system_status(device, collector)

    finally:
        await device.disconnect()
        collector.clear()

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
