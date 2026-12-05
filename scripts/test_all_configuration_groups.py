
"""Live integration test for all Heatmi configuration groups."""

import asyncio
import getpass
import logging
import time

from custom_components.heatmi_local.heatmi.collector import HeatPumpResponseCollector
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.decoders.configuration import (
    HeatmiConfigurationDictionary,
    HeatPumpConfigurationDecoder,
)

from scripts.test_configuration_connection import (
    DPS_PARAMETER_COMMAND,
    REQUEST_DELAY,
    create_transaction_id,
    create_request,
    create_group_request,
    on_page_received,
    on_response_completed,
    on_communication_error,
)


RESPONSE_TIMEOUT = 30.0

EXPECTED_GROUP_COUNTS = (
    45, 43, 48, 47, 32,
    48, 39, 40, 14, 44,
    35, 48, 48, 48, 46,
)


async def read_configuration_definitions(device, collector):

    transaction_id = create_transaction_id()

    try:

        started = time.perf_counter()

        await device.set_dps(DPS_PARAMETER_COMMAND, create_request(transaction_id, 0x01))

        await asyncio.sleep(REQUEST_DELAY)

        await device.set_dps(DPS_PARAMETER_COMMAND, create_request(transaction_id, 0x02))

        await collector.wait_for_responses(transaction_id, (0x01, 0x02, 0x03), timeout=RESPONSE_TIMEOUT)

        configuration = HeatPumpConfigurationDecoder.decode(collector, transaction_id)

        elapsed = time.perf_counter() - started

        return configuration, elapsed

    finally:

        collector.remove_transaction(transaction_id)


async def read_parameter_group(
    device,
    collector,
    dictionary,
    group_index,
    values_only=False,
):

    transaction_id = create_transaction_id()

    try:

        started = time.perf_counter()

        await device.set_dps(
            DPS_PARAMETER_COMMAND,
            create_group_request(transaction_id, group_index, values_only),
        )

        response_types = (0x05,) if values_only else (0x04, 0x05)

        await collector.wait_for_responses(transaction_id, response_types, timeout=RESPONSE_TIMEOUT)

        if values_only:

            parameters = HeatPumpConfigurationDecoder.decode_parameter_group_values(
                collector,
                transaction_id,
                group_index,
                dictionary,
            )

        else:

            parameters = HeatPumpConfigurationDecoder.decode_parameter_group(
                collector,
                transaction_id,
                group_index,
                dictionary.configuration,
            )

            dictionary.store_parameter_group(group_index, parameters)

        elapsed = time.perf_counter() - started

        name_pages = len(collector.get_pages(transaction_id, 0x04))
        value_pages = len(collector.get_pages(transaction_id, 0x05))

        return {
            "parameters": parameters,
            "elapsed": elapsed,
            "name_pages": name_pages,
            "value_pages": value_pages,
            "total_pages": name_pages + value_pages,
        }

    finally:

        collector.remove_transaction(transaction_id)


def compare_parameters(full_parameters, cached_parameters):

    full_definitions = [
        (p.id, p.index, p.name, p.format)
        for p in full_parameters
    ]

    cached_definitions = [
        (p.id, p.index, p.name, p.format)
        for p in cached_parameters
    ]

    full_by_id = {
        parameter.id: parameter
        for parameter in full_parameters
    }

    changed_values = []
    changed_ranges = []

    for parameter in cached_parameters:

        previous = full_by_id.get(parameter.id)

        if previous is None:
            continue

        if parameter.raw_value != previous.raw_value:

            changed_values.append((previous, parameter))

        if (
            parameter.raw_min_value != previous.raw_min_value
            or parameter.raw_max_value != previous.raw_max_value
        ):

            changed_ranges.append((previous, parameter))

    return {
        "definitions_match": full_definitions == cached_definitions,
        "all_parameters_match": full_parameters == cached_parameters,
        "changed_values": changed_values,
        "changed_ranges": changed_ranges,
    }


def print_group_result(group, result):

    print(
        f"Group {group.number:02d} | "
        f"{group.name:<30} | "
        f"Parameters: {len(result['parameters']):3d} | "
        f"Name pages: {result['name_pages']:2d} | "
        f"Value pages: {result['value_pages']:2d} | "
        f"Time: {result['elapsed']:.3f} s"
    )


def print_summary(configuration, full_results, cached_results):

    print("\n" + "=" * 150)
    print("ALL CONFIGURATION GROUPS - TEST SUMMARY")
    print("=" * 150)

    print(
        f"{'No.':>3} "
        f"{'Group':<30} "
        f"{'Full':>5} "
        f"{'Cache':>5} "
        f"{'Full time':>10} "
        f"{'Cache time':>10} "
        f"{'Saved':>8} "
        f"{'Pages':>10} "
        f"{'Defs':>6} "
        f"{'Values':>7} "
        f"{'Ranges':>7} "
        f"{'Result':>8}"
    )

    print("-" * 150)

    total_full_parameters = 0
    total_cached_parameters = 0

    total_full_time = 0.0
    total_cached_time = 0.0

    total_full_pages = 0
    total_cached_pages = 0

    total_changed_values = 0
    total_changed_ranges = 0

    successful_groups = 0

    for group_index, group in enumerate(configuration.groups):

        full = full_results[group_index]
        cached = cached_results[group_index]

        full_count = len(full["parameters"])
        cached_count = len(cached["parameters"])

        comparison = compare_parameters(
            full["parameters"],
            cached["parameters"],
        )

        changed_values = len(comparison["changed_values"])
        changed_ranges = len(comparison["changed_ranges"])

        full_time = full["elapsed"]
        cached_time = cached["elapsed"]

        improvement = (
            (full_time - cached_time) / full_time * 100
            if full_time > 0 else 0
        )

        expected_count = (
            EXPECTED_GROUP_COUNTS[group_index]
            if group_index < len(EXPECTED_GROUP_COUNTS)
            else None
        )

        success = (
            full_count > 0
            and full_count == cached_count
            and full_count == expected_count
            and comparison["definitions_match"]
            and cached["name_pages"] == 0
            and cached["value_pages"] > 0
        )

        if success:
            successful_groups += 1

        pages = f"{full['total_pages']}/{cached['total_pages']}"

        print(
            f"{group.number:>3} "
            f"{group.name:<30} "
            f"{full_count:>5} "
            f"{cached_count:>5} "
            f"{full_time:>9.3f}s "
            f"{cached_time:>9.3f}s "
            f"{improvement:>7.1f}% "
            f"{pages:>10} "
            f"{str(comparison['definitions_match']):>6} "
            f"{changed_values:>7} "
            f"{changed_ranges:>7} "
            f"{'OK' if success else 'CHECK':>8}"
        )

        total_full_parameters += full_count
        total_cached_parameters += cached_count

        total_full_time += full_time
        total_cached_time += cached_time

        total_full_pages += full["total_pages"]
        total_cached_pages += cached["total_pages"]

        total_changed_values += changed_values
        total_changed_ranges += changed_ranges

    print("-" * 150)

    print(f"\nSuccessful groups: {successful_groups}/{len(configuration.groups)}")
    print(f"Expected parameters: {sum(EXPECTED_GROUP_COUNTS)}")
    print(f"Full read parameters: {total_full_parameters}")
    print(f"Cached read parameters: {total_cached_parameters}")

    print()

    print(f"Full read response pages: {total_full_pages}")
    print(f"Cached read response pages: {total_cached_pages}")
    print(f"Saved response pages: {total_full_pages - total_cached_pages}")

    if total_full_pages > 0:

        page_reduction = (
            (total_full_pages - total_cached_pages)
            / total_full_pages * 100
        )

        print(f"Response page reduction: {page_reduction:.1f}%")

    print()

    print(f"Full read time: {total_full_time:.3f} seconds")
    print(f"Cached read time: {total_cached_time:.3f} seconds")
    print(f"Time saved: {total_full_time - total_cached_time:.3f} seconds")

    if total_full_time > 0:

        time_improvement = (
            (total_full_time - total_cached_time)
            / total_full_time * 100
        )

        print(f"Time improvement: {time_improvement:.1f}%")

    print()

    print(f"Changed parameter values: {total_changed_values}")
    print(f"Changed parameter ranges: {total_changed_ranges}")

    # Print differences separately.

    for group_index, group in enumerate(configuration.groups):

        comparison = compare_parameters(
            full_results[group_index]["parameters"],
            cached_results[group_index]["parameters"],
        )

        if comparison["changed_values"]:

            print(f"\nChanged values in group {group.number}: {group.name}")

            for previous, current in comparison["changed_values"]:

                print(
                    f"  {current.id_hex} | "
                    f"{current.name}: "
                    f"{previous.formatted_value} -> "
                    f"{current.formatted_value}"
                )

        if comparison["changed_ranges"]:

            print(f"\nChanged ranges in group {group.number}: {group.name}")

            for previous, current in comparison["changed_ranges"]:

                print(
                    f"  {current.id_hex} | "
                    f"{current.name}: "
                    f"[{previous.formatted_min_value}, "
                    f"{previous.formatted_max_value}] -> "
                    f"[{current.formatted_min_value}, "
                    f"{current.formatted_max_value}]"
                )

    success = (
        len(configuration.groups) == len(EXPECTED_GROUP_COUNTS)
        and successful_groups == len(configuration.groups)
        and total_full_parameters == sum(EXPECTED_GROUP_COUNTS)
        and total_cached_parameters == total_full_parameters
    )

    print("\n" + "=" * 100)

    if success:

        print("All configuration groups test: SUCCESS")

    else:

        print("All configuration groups test: CHECK REQUIRED")

    print("=" * 100)

    return success


async def main():

    ip_address = input("Heat pump IP address: ").strip()
    device_id = input("Device ID: ").strip()
    local_key = getpass.getpass("Local key: ")

    device = TuyaDevice33(ip_address, device_id, local_key)
    collector = HeatPumpResponseCollector()

    device.add_dps_callback(collector.process_dps)
    device.add_error_callback(on_communication_error)

    collector.add_page_callback(on_page_received)
    collector.add_completed_callback(on_response_completed)

    full_results = {}
    cached_results = {}

    try:

        print("\nConnecting to heat pump...")

        await device.connect()
        await device.start_communication()

        print("Connected.")

        total_started = time.perf_counter()

        # ============================================================
        # STEP 1 - GLOBAL CONFIGURATION DEFINITIONS
        # ============================================================

        print("\n" + "=" * 100)
        print("STEP 1 - READING GLOBAL CONFIGURATION DEFINITIONS")
        print("=" * 100)

        configuration, definitions_elapsed = await read_configuration_definitions(
            device, collector
        )

        dictionary = HeatmiConfigurationDictionary(
            configuration=configuration
        )

        print(f"\nConfiguration loaded: {configuration.is_loaded}")
        print(f"Parameter groups: {len(configuration.groups)}")
        print(f"ENUM dictionaries: {len(configuration.enum_dictionaries)}")
        print(f"ENUM items: {configuration.enum_item_count}")
        print(f"Definitions read time: {definitions_elapsed:.3f} seconds")

        if not configuration.is_loaded:

            raise RuntimeError("Configuration definitions are incomplete.")

        await asyncio.sleep(REQUEST_DELAY)

        # ============================================================
        # STEP 2 - FULL READ OF ALL GROUPS
        # ============================================================

        print("\n" + "=" * 100)
        print("STEP 2 - FULL READ OF ALL PARAMETER GROUPS")
        print("=" * 100)

        full_stage_started = time.perf_counter()

        for group_index, group in enumerate(configuration.groups):

            print(
                f"\nReading group {group.number:02d}/"
                f"{len(configuration.groups):02d}: {group.name}"
            )

            result = await read_parameter_group(
                device,
                collector,
                dictionary,
                group_index,
                values_only=False,
            )

            full_results[group_index] = result

            print_group_result(group, result)

            await asyncio.sleep(REQUEST_DELAY)

        full_stage_elapsed = time.perf_counter() - full_stage_started

        print("\nFull configuration read completed.")

        print(f"Cached groups: {len(dictionary.parameter_groups)}")

        cached_definition_count = sum(
            len(parameters)
            for parameters in dictionary.parameter_groups.values()
        )

        print(f"Cached parameter definitions: {cached_definition_count}")
        print(f"Full read stage time: {full_stage_elapsed:.3f} seconds")

        # ============================================================
        # STEP 3 - VALUES ONLY READ OF ALL GROUPS
        # ============================================================

        print("\n" + "=" * 100)
        print("STEP 3 - VALUES ONLY READ OF ALL PARAMETER GROUPS")
        print("=" * 100)

        cached_stage_started = time.perf_counter()

        for group_index, group in enumerate(configuration.groups):

            print(
                f"\nReading cached group {group.number:02d}/"
                f"{len(configuration.groups):02d}: {group.name}"
            )

            result = await read_parameter_group(
                device,
                collector,
                dictionary,
                group_index,
                values_only=True,
            )

            cached_results[group_index] = result

            print_group_result(group, result)

            await asyncio.sleep(REQUEST_DELAY)

        cached_stage_elapsed = time.perf_counter() - cached_stage_started

        # ============================================================
        # FINAL SUMMARY
        # ============================================================

        print_summary(
            configuration,
            full_results,
            cached_results,
        )

        total_elapsed = time.perf_counter() - total_started

        print(f"\nGlobal definitions time: {definitions_elapsed:.3f} seconds")
        print(f"Full read stage time: {full_stage_elapsed:.3f} seconds")
        print(f"Cached read stage time: {cached_stage_elapsed:.3f} seconds")
        print(f"Total integration test time: {total_elapsed:.3f} seconds")

    finally:

        await device.disconnect()

        collector.clear()

        print("\nDisconnected.")


if __name__ == "__main__":

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    asyncio.run(main())
