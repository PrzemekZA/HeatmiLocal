
"""Live integration test for Heatmi configuration definitions and values."""

import asyncio
import base64
import getpass
import logging
import secrets
import time

from custom_components.heatmi_local.heatmi.collector import (
    HeatPumpResponseCollector,
    HeatPumpResponsePage,
)
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatmiConfigurationDictionary,
    HeatPumpConfigurationDecoder,
    HeatPumpConfigurationParameter,
)


DPS_PARAMETER_COMMAND = 140
PAYLOAD_SIZE = 244
RESPONSE_TIMEOUT = 30.0
REQUEST_DELAY = 1.0


def create_transaction_id() -> int:
    return int.from_bytes(b"\x01" + secrets.token_bytes(3), "big")


def create_request(transaction_id: int, command: int) -> str:

    payload = bytearray(PAYLOAD_SIZE)

    payload[0:4] = transaction_id.to_bytes(4, "big")
    payload[4] = command

    return base64.b64encode(payload).decode("ascii")


def create_group_request(
    transaction_id: int,
    group_index: int,
    values_only: bool = False,
) -> str:

    payload = bytearray(PAYLOAD_SIZE)

    payload[0:4] = transaction_id.to_bytes(4, "big")
    payload[4] = 0x03
    payload[5] = 0x04 if values_only else 0x00
    payload[7] = group_index

    return base64.b64encode(payload).decode("ascii")


def on_page_received(page: HeatPumpResponsePage) -> None:

    print(
        f"DPS {page.dps_id} | "
        f"TX {page.transaction_id:08X} | "
        f"Type 0x{page.response_type:02X} | "
        f"Page {page.page_index + 1}/{page.total_pages}"
    )


def on_response_completed(
    transaction_id: int,
    response_type: int,
) -> None:

    print(
        f"Response completed: "
        f"TX {transaction_id:08X}, "
        f"type 0x{response_type:02X}"
    )


def on_communication_error(error: Exception) -> None:

    print(f"Communication error: {error}")


def print_parameters(
    parameters: list[HeatPumpConfigurationParameter],
) -> None:

    print("\n" + "=" * 150)

    print(
        f"{'No.':>3} "
        f"{'ID':<6} "
        f"{'Name':<38} "
        f"{'Format':<6} "
        f"{'RAW':<6} "
        f"{'Value':>20} "
        f"{'Min':>18} "
        f"{'Max':>18} "
        f"{'Unit':<5} "
        f"{'Visible':<7} "
        f"{'RO':<5}"
    )

    print("-" * 150)

    for parameter in parameters:

        print(
            f"{parameter.number:>3} "
            f"{parameter.id_hex:<6} "
            f"{parameter.name:<38} "
            f"{parameter.format_hex:<6} "
            f"{parameter.raw_value_hex:<6} "
            f"{parameter.formatted_value:>20} "
            f"{parameter.formatted_min_value:>18} "
            f"{parameter.formatted_max_value:>18} "
            f"{parameter.unit:<5} "
            f"{str(parameter.is_visible):<7} "
            f"{str(parameter.is_read_only):<5}"
        )

    print("=" * 150)


async def test_parameter_group(
    device: TuyaDevice33,
    collector: HeatPumpResponseCollector,
    dictionary: HeatmiConfigurationDictionary,
    group_index: int,
) -> bool:

    group = dictionary.configuration.groups[group_index]

    full_transaction_id = create_transaction_id()
    values_transaction_id = create_transaction_id()

    while values_transaction_id == full_transaction_id:
        values_transaction_id = create_transaction_id()

    try:

        # ============================================================
        # FULL PARAMETER GROUP READ
        # ============================================================

        print("\n" + "=" * 100)
        print("FULL PARAMETER GROUP READ")
        print("=" * 100)

        print(f"Group index: {group_index}")
        print(f"Group ID: {group.id_hex}")
        print(f"Group name: {group.name}")
        print(f"Transaction ID: {full_transaction_id:08X}")

        started = time.perf_counter()

        await device.set_dps(
            DPS_PARAMETER_COMMAND,
            create_group_request(full_transaction_id, group_index),
        )

        await collector.wait_for_responses(
            full_transaction_id,
            (0x04, 0x05),
            timeout=RESPONSE_TIMEOUT,
        )

        full_parameters = HeatPumpConfigurationDecoder.decode_parameter_group(
            collector,
            full_transaction_id,
            group_index,
            dictionary.configuration,
        )

        full_elapsed = time.perf_counter() - started

        print_parameters(full_parameters)

        print(f"Decoded parameters: {len(full_parameters)}")
        print(f"Full read time: {full_elapsed:.3f} seconds")

        full_name_pages = len(
            collector.get_pages(full_transaction_id, 0x04)
        )

        full_value_pages = len(
            collector.get_pages(full_transaction_id, 0x05)
        )

        # Store parameter definitions in memory cache.

        dictionary.store_parameter_group(group_index, full_parameters)

        print("Parameter definitions stored in cache.")

        print(
            f"Cached parameter definitions: "
            f"{len(dictionary.create_parameter_group(group_index))}"
        )

        await asyncio.sleep(REQUEST_DELAY)

        # ============================================================
        # VALUES ONLY READ
        # ============================================================

        print("\n" + "=" * 100)
        print("VALUES ONLY READ")
        print("=" * 100)

        print(f"Group index: {group_index}")
        print(f"Group name: {group.name}")
        print(f"Transaction ID: {values_transaction_id:08X}")

        started = time.perf_counter()

        await device.set_dps(
            DPS_PARAMETER_COMMAND,
            create_group_request(
                values_transaction_id,
                group_index,
                values_only=True,
            ),
        )

        await collector.wait_for_responses(
            values_transaction_id,
            (0x05,),
            timeout=RESPONSE_TIMEOUT,
        )

        cached_parameters = HeatPumpConfigurationDecoder.decode_parameter_group_values(
            collector,
            values_transaction_id,
            group_index,
            dictionary,
        )

        cached_elapsed = time.perf_counter() - started

        print_parameters(cached_parameters)

        cached_name_pages = len(
            collector.get_pages(values_transaction_id, 0x04)
        )

        cached_value_pages = len(
            collector.get_pages(values_transaction_id, 0x05)
        )

        # ============================================================
        # COMPARE RESULTS
        # ============================================================

        full_definitions = [
            (p.id, p.index, p.name, p.format)
            for p in full_parameters
        ]

        cached_definitions = [
            (p.id, p.index, p.name, p.format)
            for p in cached_parameters
        ]

        definitions_match = full_definitions == cached_definitions

        values_match = full_parameters == cached_parameters

        full_by_id = {
            parameter.id: parameter
            for parameter in full_parameters
        }

        changed_parameters = [
            parameter
            for parameter in cached_parameters
            if parameter.id in full_by_id
            and parameter.raw_value != full_by_id[parameter.id].raw_value
        ]

        changed_ranges = [
            parameter
            for parameter in cached_parameters
            if parameter.id in full_by_id
            and (
                parameter.raw_min_value != full_by_id[parameter.id].raw_min_value
                or parameter.raw_max_value != full_by_id[parameter.id].raw_max_value
            )
        ]

        # ============================================================
        # TEST SUMMARY
        # ============================================================

        print("\n" + "=" * 100)
        print("PARAMETER GROUP TEST SUMMARY")
        print("=" * 100)

        print(f"Group: {group.number} - {group.name}")

        print(f"Full read parameters: {len(full_parameters)}")
        print(f"Cached read parameters: {len(cached_parameters)}")

        print()

        print(f"Full read name pages: {full_name_pages}")
        print(f"Full read value pages: {full_value_pages}")

        print(f"Cached read name pages: {cached_name_pages}")
        print(f"Cached read value pages: {cached_value_pages}")

        full_total_pages = full_name_pages + full_value_pages
        cached_total_pages = cached_name_pages + cached_value_pages

        print(f"Full read total pages: {full_total_pages}")
        print(f"Cached read total pages: {cached_total_pages}")
        print(f"Saved response pages: {full_total_pages - cached_total_pages}")

        print()

        print(f"Full read time: {full_elapsed:.3f} seconds")
        print(f"Cached read time: {cached_elapsed:.3f} seconds")

        time_saved = full_elapsed - cached_elapsed

        improvement = (
            time_saved / full_elapsed * 100
            if full_elapsed > 0 else 0
        )

        print(f"Time saved: {time_saved:.3f} seconds")
        print(f"Time improvement: {improvement:.1f}%")

        print()

        print(f"Definitions match: {definitions_match}")
        print(f"All parameters match: {values_match}")
        print(f"Changed parameter values: {len(changed_parameters)}")
        print(f"Changed parameter ranges: {len(changed_ranges)}")

        if changed_parameters:

            print("\nChanged parameter values:")

            for parameter in changed_parameters:

                previous = full_by_id[parameter.id]

                print(
                    f"  {parameter.id_hex} | "
                    f"{parameter.name}: "
                    f"{previous.formatted_value} -> "
                    f"{parameter.formatted_value}"
                )

        if changed_ranges:

            print("\nChanged parameter ranges:")

            for parameter in changed_ranges:

                previous = full_by_id[parameter.id]

                print(
                    f"  {parameter.id_hex} | "
                    f"{parameter.name}: "
                    f"[{previous.formatted_min_value}, "
                    f"{previous.formatted_max_value}] -> "
                    f"[{parameter.formatted_min_value}, "
                    f"{parameter.formatted_max_value}]"
                )

        success = (
            bool(full_parameters)
            and definitions_match
            and cached_name_pages == 0
            and cached_value_pages > 0
        )

        print()

        if success:
            print("Parameter group test: SUCCESS")
        else:
            print("Parameter group test: CHECK REQUIRED")

        return success

    finally:

        collector.remove_transaction(full_transaction_id)
        collector.remove_transaction(values_transaction_id)


async def main() -> None:

    ip_address = input("Heat pump IP address: ").strip()
    device_id = input("Device ID: ").strip()
    local_key = getpass.getpass("Local key: ")

    device = TuyaDevice33(ip_address, device_id, local_key)
    collector = HeatPumpResponseCollector()

    device.add_dps_callback(collector.process_dps)
    device.add_error_callback(on_communication_error)

    collector.add_page_callback(on_page_received)
    collector.add_completed_callback(on_response_completed)

    transaction_id = create_transaction_id()

    try:

        print("\nConnecting...")

        await device.connect()
        await device.start_communication()

        print("Connected.")

        total_started = time.perf_counter()

        # ============================================================
        # REQUEST CONFIGURATION DEFINITIONS
        # ============================================================

        print("\n" + "=" * 100)
        print("REQUESTING CONFIGURATION DEFINITIONS")
        print("=" * 100)

        started = time.perf_counter()

        print(f"Transaction ID: {transaction_id:08X}")

        print("Requesting parameter groups...")

        await device.set_dps(
            DPS_PARAMETER_COMMAND,
            create_request(transaction_id, 0x01),
        )

        await asyncio.sleep(REQUEST_DELAY)

        print("Requesting ENUM dictionaries...")

        await device.set_dps(
            DPS_PARAMETER_COMMAND,
            create_request(transaction_id, 0x02),
        )

        await collector.wait_for_responses(
            transaction_id,
            (0x01, 0x02, 0x03),
            timeout=RESPONSE_TIMEOUT,
        )

        configuration = HeatPumpConfigurationDecoder.decode(
            collector, transaction_id
        )

        definitions_elapsed = time.perf_counter() - started

        # ============================================================
        # PARAMETER GROUPS
        # ============================================================

        print("\n" + "=" * 100)
        print("PARAMETER GROUPS")
        print("=" * 100)

        for group in configuration.groups:

            print(
                f"{group.number:02d} | "
                f"ID: {group.id_hex} | "
                f"Flags: {group.flags_hex} | "
                f"{group.name}"
            )

        # ============================================================
        # ENUM DICTIONARIES
        # ============================================================

        print("\n" + "=" * 100)
        print("ENUM DICTIONARIES")
        print("=" * 100)

        for dictionary_id, items in sorted(
            configuration.enum_dictionaries.items()
        ):

            print(
                f"\nDictionary 0x{dictionary_id:02X} "
                f"({len(items)} items)"
            )

            for item in items:

                print(
                    f"  {item.index:02d} | "
                    f"ID: {item.id_hex} | "
                    f"{item.name}"
                )

        # ============================================================
        # CONFIGURATION DEFINITIONS SUMMARY
        # ============================================================

        print("\n" + "=" * 100)
        print("CONFIGURATION DEFINITIONS SUMMARY")
        print("=" * 100)

        for response_type in (0x01, 0x02, 0x03):

            pages = collector.get_pages(
                transaction_id, response_type
            )

            complete = collector.is_response_complete(
                transaction_id, response_type
            )

            print(
                f"Response 0x{response_type:02X}: "
                f"{len(pages)} pages, "
                f"Complete: {complete}"
            )

        print()

        print(f"Configuration loaded: {configuration.is_loaded}")
        print(f"Parameter groups: {len(configuration.groups)}")
        print(f"ENUM dictionaries: {len(configuration.enum_dictionaries)}")
        print(f"ENUM items: {configuration.enum_item_count}")
        print(f"Elapsed time: {definitions_elapsed:.3f} seconds")

        print("\nConfiguration definitions test completed.")

        # ============================================================
        # CREATE CONFIGURATION CACHE
        # ============================================================

        dictionary = HeatmiConfigurationDictionary(
            configuration=configuration
        )

        print(f"Configuration dictionary complete: {dictionary.is_complete}")

        # Global definitions have already been decoded.
        # Release the response pages before reading parameter groups.

        collector.remove_transaction(transaction_id)

        await asyncio.sleep(REQUEST_DELAY)

        # ============================================================
        # TEST FIRST PARAMETER GROUP
        # ============================================================

        group_test_success = await test_parameter_group(
            device,
            collector,
            dictionary,
            group_index=0,
        )

        # ============================================================
        # FINAL TEST SUMMARY
        # ============================================================

        total_elapsed = time.perf_counter() - total_started

        print("\n" + "=" * 100)
        print("FINAL TEST SUMMARY")
        print("=" * 100)

        print(f"Configuration loaded: {configuration.is_loaded}")
        print(f"Parameter groups: {len(configuration.groups)}")
        print(f"ENUM dictionaries: {len(configuration.enum_dictionaries)}")
        print(f"ENUM items: {configuration.enum_item_count}")

        print()

        print(f"Configuration dictionary complete: {dictionary.is_complete}")
        print(f"Cached parameter groups: {len(dictionary.parameter_groups)}")

        cached_parameter_count = sum(
            len(parameters)
            for parameters in dictionary.parameter_groups.values()
        )

        print(f"Cached parameter definitions: {cached_parameter_count}")

        print()

        print(f"Definitions read time: {definitions_elapsed:.3f} seconds")
        print(f"Total test time: {total_elapsed:.3f} seconds")

        print()

        if configuration.is_loaded and group_test_success:

            print("Configuration definitions test: SUCCESS")
            print("Parameter group test: SUCCESS")
            print("Configuration integration test: SUCCESS")

        else:

            print("Configuration integration test: CHECK REQUIRED")

    finally:

        collector.remove_transaction(transaction_id)

        await device.disconnect()

        collector.clear()

        print("\nDisconnected.")


if __name__ == "__main__":

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    asyncio.run(main())
