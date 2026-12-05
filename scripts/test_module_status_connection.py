
"""Test module status decoding using a real Heatmi heat pump."""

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
from custom_components.heatmi_local.heatmi.decoders.module_status import (
    HeatPumpModuleStatusDecoder,
    HeatmiModuleStatusDictionary,
)


def create_module_status_request() -> tuple[int, str]:
    """Create a module status request for DPS 117."""

    data = bytearray(244)

    data[0] = 0x02
    data[1:4] = TuyaCrypto.random_bytes(3)
    data[4] = 0x05

    transaction_id = int.from_bytes(data[0:4], "big")

    payload = base64.b64encode(data).decode("ascii")

    return transaction_id, payload


async def read_module_status(
    device: TuyaDevice33,
    collector: HeatPumpResponseCollector,
) -> HeatmiModuleStatusDictionary:

    transaction_id, payload = create_module_status_request()

    response_types = (0x06, 0x07)

    print("\n" + "=" * 120)
    print("REQUESTING MODULE STATUS")
    print("=" * 120)

    print(f"Transaction ID: 0x{transaction_id:08X}")
    print("Request DPS: 117")
    print("Expected response types: 0x06, 0x07")
    print("Additional response type: 0x0E")

    start_time = time.monotonic()

    try:
        await device.set_dps(117, payload)

        await collector.wait_for_responses(
            transaction_id,
            response_types,
            timeout=30.0,
        )

        elapsed = time.monotonic() - start_time

        print("\nAll required response pages received.")
        print(f"Response time: {elapsed:.3f} seconds")

        definitions = (
            HeatPumpModuleStatusDecoder.decode_module_status_definitions(
                collector, transaction_id
            )
        )

        parameters = HeatPumpModuleStatusDecoder.decode(
            collector, transaction_id
        )

        dictionary = HeatmiModuleStatusDictionary(definitions)

        print("\n" + "=" * 120)
        print("MODULE STATUS PARAMETERS")
        print("=" * 120)

        print(
            f"{'ID':<6} "
            f"{'Name':<45} "
            f"{'Flags':<6} "
            f"{'Prec.':>5} "
            f"{'UnitCode':<8} "
            f"{'RAW':<6} "
            f"{'Value':>12} "
            f"{'Unit':<8}"
        )

        print("-" * 120)

        for parameter in parameters:

            print(
                f"{parameter.id_hex:<6} "
                f"{parameter.name:<45} "
                f"{parameter.flags_hex:<6} "
                f"{parameter.precision:>5} "
                f"{parameter.unit_code_hex:<8} "
                f"{parameter.raw_value_hex:<6} "
                f"{parameter.formatted_value:>12} "
                f"{parameter.unit:<8}"
            )

        print("\n" + "=" * 120)
        print("ALL MODULE STATUS DEFINITIONS")
        print("=" * 120)

        received_ids = {
            parameter.id for parameter in parameters
        }

        for parameter_id, name in sorted(definitions.items()):

            status = (
                "VALUE RECEIVED"
                if parameter_id in received_ids
                else "NO VALUE"
            )

            print(
                f"0x{parameter_id:04X} "
                f"{name:<60} "
                f"{status}"
            )

        missing_definitions = received_ids - definitions.keys()
        definitions_without_values = definitions.keys() - received_ids

        print("\n" + "=" * 120)
        print("TEST SUMMARY")
        print("=" * 120)

        print(f"Decoded definitions: {len(definitions)}")
        print(f"Decoded parameters: {len(parameters)}")
        print(f"Definitions without values: {len(definitions_without_values)}")
        print(f"Values without definitions: {len(missing_definitions)}")
        print(f"Dictionary complete: {dictionary.is_complete}")

        for response_type in (0x06, 0x07, 0x0E):

            pages = collector.get_pages(
                transaction_id, response_type
            )

            complete = collector.is_response_complete(
                transaction_id, response_type
            )

            print(
                f"Response 0x{response_type:02X}: "
                f"{len(pages)} page(s), "
                f"Complete: {complete}"
            )

        cached_parameters = (
            HeatPumpModuleStatusDecoder.decode_values_only(
                collector, transaction_id, dictionary
            )
        )

        values_match = cached_parameters == parameters

        print(f"Cached decoding matches full decoding: {values_match}")

        if not parameters:
            raise RuntimeError("No module status parameters received.")

        if not values_match:
            raise RuntimeError(
                "Cached decoding does not match full decoding."
            )

        print("Module status decoding: SUCCESS")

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

        await read_module_status(device, collector)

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
