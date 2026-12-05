"""Live integration test for persistent Heatmi dictionaries."""

import asyncio
import logging
import time

from getpass import getpass
from pathlib import Path
from tempfile import mkdtemp

from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.collector import HeatPumpResponseCollector

from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary

from custom_components.heatmi_local.heatmi.dictionary_storage import (
    HeatmiJsonDictionaryStorage,
)

from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrides,
    HeatmiDictionarySection,
)

from custom_components.heatmi_local.heatmi.dictionary_overrides_storage import (
    HeatmiJsonDictionaryOverridesStorage,
)

from custom_components.heatmi_local.heatmi.dictionary_resolver import (
    HeatmiDictionaryResolver,
)

from custom_components.heatmi_local.heatmi.decoders.system_status import (
    HeatPumpSystemStatusDecoder,
)

from custom_components.heatmi_local.heatmi.decoders.module_status import (
    HeatPumpModuleStatusDecoder,
)

from scripts.test_all_configuration_groups import (
    EXPECTED_GROUP_COUNTS,
    REQUEST_DELAY,
    read_configuration_definitions,
    read_parameter_group,
    compare_parameters,
    print_group_result,
)

from scripts.test_system_status_connection import (
    create_system_status_request,
)

from scripts.test_module_status_connection import (
    create_module_status_request,
)


SECTION = HeatmiDictionarySection

EXPECTED_COUNTS = {
    SECTION.GROUP_NAMES: 15,
    SECTION.PARAMETER_NAMES: 625,
    SECTION.CONFIGURATION_ENUMS: 207,
    SECTION.SYSTEM_STATUS_NAMES: 7,
    SECTION.SYSTEM_STATUS_ENUMS: 2,
    SECTION.MODULE_STATUS_NAMES: 47,
}

EXPECTED_TOTAL = sum(EXPECTED_COUNTS.values())

RESPONSE_TIMEOUT = 30.0


def print_header(title: str) -> None:

    print("\n" + "=" * 100)
    print(title)
    print("=" * 100)


def require(condition: bool, message: str) -> None:

    if not condition:
        raise RuntimeError(message)


async def connect_device(
    ip_address: str,
    device_id: str,
    local_key: str,
):

    device = TuyaDevice33(ip_address, device_id, local_key)
    collector = HeatPumpResponseCollector()

    communication_errors = []

    def on_communication_error(error: Exception) -> None:

        communication_errors.append(error)

        print(f"\nCommunication error: {error}")

    device.add_dps_callback(collector.process_dps)
    device.add_error_callback(on_communication_error)

    try:

        print("\nConnecting to heat pump...")

        await device.connect()
        await device.start_communication()
        await device.get_dps()

        await asyncio.sleep(2)

        print("Connected.")

        return device, collector, communication_errors

    except BaseException:

        await device.disconnect()
        collector.clear()

        raise


async def disconnect_device(device, collector) -> None:

    try:

        await device.disconnect()

    finally:

        collector.clear()

        print("\nDisconnected.")


async def read_system_status(
    device,
    collector,
    dictionary: HeatmiDictionary,
    use_cache: bool = False,
):

    transaction_id, payload = create_system_status_request()

    started = time.perf_counter()

    try:

        await device.set_dps(137, payload)

        await collector.wait_for_responses(
            transaction_id,
            (0x0B, 0x0C, 0x0D),
            timeout=RESPONSE_TIMEOUT,
        )

        full_parameters = HeatPumpSystemStatusDecoder.decode(
            collector, transaction_id
        )

        enums = HeatPumpSystemStatusDecoder.decode_system_status_enums(
            collector, transaction_id
        )

        if use_cache:

            parameters = HeatPumpSystemStatusDecoder.decode_values_only(
                collector, transaction_id, dictionary.system_status
            )

            require(
                parameters == full_parameters,
                "Cached system status decoding differs from full decoding.",
            )

            require(
                dictionary.system_status.enums == enums,
                "System status ENUM definitions have changed.",
            )

        else:

            parameters = full_parameters

            dictionary.update_system_status_definitions(
                parameters, enums
            )

        elapsed = time.perf_counter() - started

        print(
            f"System status: "
            f"{len(parameters)} values, "
            f"{len(enums)} ENUM definitions, "
            f"{elapsed:.3f} s"
        )

        if use_cache:
            print("System status cached decoding: OK")

        return parameters

    finally:

        collector.remove_transaction(transaction_id)


async def read_module_status(
    device,
    collector,
    dictionary: HeatmiDictionary,
    use_cache: bool = False,
):

    transaction_id, payload = create_module_status_request()

    started = time.perf_counter()

    try:

        await device.set_dps(117, payload)

        await collector.wait_for_responses(
            transaction_id,
            (0x06, 0x07),
            timeout=RESPONSE_TIMEOUT,
        )

        definitions = (
            HeatPumpModuleStatusDecoder.decode_module_status_definitions(
                collector, transaction_id
            )
        )

        full_parameters = HeatPumpModuleStatusDecoder.decode(
            collector, transaction_id
        )

        if use_cache:

            parameters = HeatPumpModuleStatusDecoder.decode_values_only(
                collector, transaction_id, dictionary.module_status
            )

            require(
                parameters == full_parameters,
                "Cached module status decoding differs from full decoding.",
            )

            require(
                dictionary.module_status.definitions == definitions,
                "Module status definitions have changed.",
            )

        else:

            parameters = full_parameters

            dictionary.update_module_status_definitions(definitions)

        elapsed = time.perf_counter() - started

        print(
            f"Module status: "
            f"{len(definitions)} definitions, "
            f"{len(parameters)} values, "
            f"{elapsed:.3f} s"
        )

        if use_cache:
            print("Module status cached decoding: OK")

        return parameters

    finally:

        collector.remove_transaction(transaction_id)


def validate_dictionary(
    dictionary: HeatmiDictionary,
    overrides: HeatmiDictionaryOverrides,
) -> None:

    print_header("DICTIONARY VALIDATION")

    dictionary.validate()
    overrides.validate()

    resolver = HeatmiDictionaryResolver(dictionary, overrides)

    all_entries = resolver.get_all_entries()

    total = 0

    for section, expected in EXPECTED_COUNTS.items():

        entries = all_entries[section]

        count = len(entries)

        unique_keys = {
            entry.key for entry in entries
        }

        success = (
            count == expected
            and len(unique_keys) == count
        )

        print(
            f"{section.value:<30} "
            f"Expected: {expected:>3} | "
            f"Received: {count:>3} | "
            f"{'OK' if success else 'ERROR'}"
        )

        require(
            success,
            f"Invalid definition count or duplicate keys: {section.value}",
        )

        total += count

    print(f"\nTotal definitions: {total}")
    print(f"Expected definitions: {EXPECTED_TOTAL}")
    print(f"Dictionary complete: {dictionary.is_complete}")

    require(
        total == EXPECTED_TOTAL,
        "Unexpected total definition count.",
    )

    require(
        dictionary.total_definition_count == EXPECTED_TOTAL,
        "Dictionary definition count differs from resolver count.",
    )

    require(
        dictionary.is_complete,
        "Dictionary is incomplete.",
    )

    print("Dictionary validation: SUCCESS")


def create_test_overrides(
    dictionary: HeatmiDictionary,
) -> HeatmiDictionaryOverrides:

    print_header("CREATING TEST OVERRIDES")

    overrides = HeatmiDictionaryOverrides(
        device_id=dictionary.device_id
    )

    resolver = HeatmiDictionaryResolver(dictionary, overrides)

    custom_names = {
        SECTION.GROUP_NAMES: "Testowa nazwa grupy",
        SECTION.PARAMETER_NAMES: "Testowa nazwa parametru",
        SECTION.CONFIGURATION_ENUMS: "Testowa wartość ENUM",
        SECTION.SYSTEM_STATUS_NAMES: "Testowa nazwa stanu systemu",
        SECTION.SYSTEM_STATUS_ENUMS: "Testowy stan ENUM",
        SECTION.MODULE_STATUS_NAMES: "Testowa nazwa stanu modułu",
    }

    for section, custom_name in custom_names.items():

        entries = resolver.get_entries(section)

        require(
            bool(entries),
            f"No definitions available for {section.value}.",
        )

        entry = entries[0]

        overrides.set_override(
            section, entry.key, custom_name
        )

        print(
            f"{section.value:<30} "
            f"{entry.key:<10} "
            f"{entry.original_name} -> {custom_name}"
        )

    require(
        overrides.total_override_count == 6,
        "Expected six test overrides.",
    )

    require(
        resolver.active_override_count == 6,
        "Not all test overrides are active.",
    )

    require(
        resolver.orphaned_override_count == 0,
        "Unexpected orphaned overrides.",
    )

    return overrides


def validate_overrides(
    dictionary: HeatmiDictionary,
    overrides: HeatmiDictionaryOverrides,
) -> None:

    print_header("VALIDATING CUSTOM NAMES")

    resolver = HeatmiDictionaryResolver(dictionary, overrides)

    require(
        overrides.total_override_count == 6,
        "Unexpected override count.",
    )

    require(
        resolver.active_override_count == 6,
        "Unexpected active override count.",
    )

    require(
        resolver.orphaned_override_count == 0,
        "Unexpected orphaned override count.",
    )

    for section in SECTION:

        entries = resolver.get_entries(section)

        custom_entries = [
            entry for entry in entries
            if entry.has_override
        ]

        require(
            len(custom_entries) == 1,
            f"Expected one custom name in {section.value}.",
        )

        entry = custom_entries[0]

        require(
            entry.display_name == entry.custom_name,
            f"Custom name not resolved for {entry.key}.",
        )

        print(
            f"{section.value:<30} "
            f"{entry.key:<10} "
            f"{entry.original_name} -> {entry.display_name}"
        )

    print("\nCustom name validation: SUCCESS")


async def full_read(
    device,
    collector,
    dictionary: HeatmiDictionary,
):

    print_header("READING GLOBAL CONFIGURATION DEFINITIONS")

    configuration, elapsed = await read_configuration_definitions(
        device, collector
    )

    require(
        configuration.is_loaded,
        "Global configuration definitions are incomplete.",
    )

    dictionary.update_configuration_definitions(configuration)

    print(f"Parameter groups: {len(configuration.groups)}")
    print(f"ENUM dictionaries: {len(configuration.enum_dictionaries)}")
    print(f"ENUM items: {configuration.enum_item_count}")
    print(f"Read time: {elapsed:.3f} s")

    require(
        len(configuration.groups) == len(EXPECTED_GROUP_COUNTS),
        "Unexpected configuration group count.",
    )

    await asyncio.sleep(REQUEST_DELAY)

    print_header("READING ALL CONFIGURATION GROUPS")

    results = {}

    for group_index, group in enumerate(configuration.groups):

        result = await read_parameter_group(
            device,
            collector,
            dictionary.configuration,
            group_index,
            values_only=False,
        )

        parameters = result["parameters"]

        require(
            len(parameters) == EXPECTED_GROUP_COUNTS[group_index],
            f"Unexpected parameter count in group {group.number}.",
        )

        dictionary.update_parameter_group(
            group_index, parameters
        )

        results[group_index] = result

        print_group_result(group, result)

        await asyncio.sleep(REQUEST_DELAY)

    print_header("READING SYSTEM STATUS")

    await read_system_status(
        device, collector, dictionary
    )

    await asyncio.sleep(REQUEST_DELAY)

    print_header("READING MODULE STATUS")

    await read_module_status(
        device, collector, dictionary
    )

    return results


async def cached_read(
    device,
    collector,
    dictionary: HeatmiDictionary,
    full_results,
):

    print_header("READING CONFIGURATION VALUES USING DISK CACHE")

    results = {}

    configuration = dictionary.configuration.configuration

    for group_index, group in enumerate(configuration.groups):

        result = await read_parameter_group(
            device,
            collector,
            dictionary.configuration,
            group_index,
            values_only=True,
        )

        comparison = compare_parameters(
            full_results[group_index]["parameters"],
            result["parameters"],
        )

        require(
            comparison["definitions_match"],
            f"Cached definitions differ in group {group.number}.",
        )

        require(
            len(result["parameters"]) == EXPECTED_GROUP_COUNTS[group_index],
            f"Unexpected cached parameter count in group {group.number}.",
        )

        require(
            result["name_pages"] == 0,
            f"Unexpected name pages in cached group {group.number}.",
        )

        require(
            result["value_pages"] > 0,
            f"No value pages in cached group {group.number}.",
        )

        results[group_index] = result

        print_group_result(group, result)

        print(
            f"  Definitions: OK | "
            f"Changed values: {len(comparison['changed_values'])} | "
            f"Changed ranges: {len(comparison['changed_ranges'])}"
        )

        await asyncio.sleep(REQUEST_DELAY)

    print_header("READING SYSTEM STATUS USING DISK CACHE")

    await read_system_status(
        device, collector, dictionary, use_cache=True
    )

    await asyncio.sleep(REQUEST_DELAY)

    print_header("READING MODULE STATUS USING DISK CACHE")

    await read_module_status(
        device, collector, dictionary, use_cache=True
    )

    return results


def test_dictionary_replacement(
    dictionary: HeatmiDictionary,
    overrides: HeatmiDictionaryOverrides,
) -> None:

    print_header("TESTING ORIGINAL DICTIONARY REPLACEMENT")

    resolver = HeatmiDictionaryResolver(dictionary, overrides)

    original_overrides = overrides.to_dict()

    original_names = {
        (entry.section, entry.key): entry.display_name
        for entries in resolver.get_all_entries().values()
        for entry in entries
    }

    replacement = HeatmiDictionary.from_json(
        dictionary.to_json()
    )

    resolver.replace_dictionary(replacement)

    replacement_names = {
        (entry.section, entry.key): entry.display_name
        for entries in resolver.get_all_entries().values()
        for entry in entries
    }

    require(
        original_names == replacement_names,
        "Resolved names changed after dictionary replacement.",
    )

    require(
        overrides.to_dict() == original_overrides,
        "Dictionary replacement modified custom names.",
    )

    require(
        resolver.active_override_count == 6,
        "Custom names lost after dictionary replacement.",
    )

    print("Original dictionary replacement: SUCCESS")


def print_performance_summary(
    full_results,
    cached_results,
    full_elapsed: float,
    cached_elapsed: float,
) -> None:

    print_header("PERFORMANCE SUMMARY")

    full_pages = sum(
        result["total_pages"]
        for result in full_results.values()
    )

    cached_pages = sum(
        result["total_pages"]
        for result in cached_results.values()
    )

    full_group_time = sum(
        result["elapsed"]
        for result in full_results.values()
    )

    cached_group_time = sum(
        result["elapsed"]
        for result in cached_results.values()
    )

    full_count = sum(
        len(result["parameters"])
        for result in full_results.values()
    )

    cached_count = sum(
        len(result["parameters"])
        for result in cached_results.values()
    )

    print(f"{'Metric':<35} {'Full read':>15} {'Cached read':>15}")
    print("-" * 70)

    print(
        f"{'Configuration parameters':<35} "
        f"{full_count:>15} {cached_count:>15}"
    )

    print(
        f"{'Configuration response pages':<35} "
        f"{full_pages:>15} {cached_pages:>15}"
    )

    print(
        f"{'Configuration communication time':<35} "
        f"{full_group_time:>14.3f}s "
        f"{cached_group_time:>14.3f}s"
    )

    print(
        f"{'Total read stage time':<35} "
        f"{full_elapsed:>14.3f}s "
        f"{cached_elapsed:>14.3f}s"
    )

    if full_pages > 0:

        page_reduction = (
            (full_pages - cached_pages) / full_pages * 100
        )

        print(f"\nResponse page reduction: {page_reduction:.1f}%")

    if full_group_time > 0:

        time_reduction = (
            (full_group_time - cached_group_time)
            / full_group_time * 100
        )

        print(f"Configuration read time reduction: {time_reduction:.1f}%")


async def main() -> None:

    ip_address = input("Heat pump IP address: ").strip()
    device_id = input("Device ID: ").strip()
    local_key = getpass("Local key: ")

    total_started = time.perf_counter()

    # Each test run uses a separate directory.
    # Existing dictionaries will never be overwritten.

    test_root = Path("data/dictionary_test")

    test_root.mkdir(parents=True, exist_ok=True)

    test_directory = Path(
        mkdtemp(prefix="run_", dir=test_root)
    )

    dictionary_path = test_directory / "HeatmiDictionary.json"

    overrides_path = test_directory / "HeatmiDictionaryOverrides.json"

    dictionary_storage = HeatmiJsonDictionaryStorage(
        dictionary_path, device_id
    )

    overrides_storage = HeatmiJsonDictionaryOverridesStorage(
        overrides_path, device_id
    )

    print_header("HEATMI DICTIONARY INTEGRATION TEST")

    print(f"Test directory: {test_directory.resolve()}")
    print(f"Expected definitions: {EXPECTED_TOTAL}")

    # ============================================================
    # STAGE 1 - FIRST CONNECTION AND FULL DICTIONARY READ
    # ============================================================

    print_header("STAGE 1 - FIRST CONNECTION")

    dictionary = await dictionary_storage.load()

    empty_overrides = await overrides_storage.load()

    require(
        dictionary.total_definition_count == 0,
        "Expected an empty original dictionary.",
    )

    require(
        empty_overrides.is_empty,
        "Expected empty custom names.",
    )

    device, collector, errors = await connect_device(
        ip_address, device_id, local_key
    )

    try:

        started = time.perf_counter()

        full_results = await full_read(
            device, collector, dictionary
        )

        full_elapsed = time.perf_counter() - started

    finally:

        await disconnect_device(device, collector)

    require(
        not errors,
        "Communication errors occurred during the first connection.",
    )

    validate_dictionary(dictionary, empty_overrides)

    # ============================================================
    # STAGE 2 - SAVE DICTIONARIES TO DISK
    # ============================================================

    print_header("STAGE 2 - SAVING DICTIONARIES")

    overrides = create_test_overrides(dictionary)

    await dictionary_storage.save(dictionary)

    await overrides_storage.save(overrides)

    require(
        dictionary_path.exists(),
        "Original dictionary file was not created.",
    )

    require(
        overrides_path.exists(),
        "Override dictionary file was not created.",
    )

    expected_dictionary = dictionary.to_dict()

    expected_overrides = overrides.to_dict()

    print(f"\nOriginal dictionary: {dictionary_path.stat().st_size:,} bytes")
    print(f"Custom names: {overrides_path.stat().st_size:,} bytes")

    # Remove references to the original dictionary objects.

    del dictionary
    del overrides
    del empty_overrides
    del dictionary_storage
    del overrides_storage

    # ============================================================
    # STAGE 3 - RECREATE STORAGE AND LOAD DICTIONARIES
    # ============================================================

    print_header("STAGE 3 - RELOADING DICTIONARIES FROM DISK")

    dictionary_storage = HeatmiJsonDictionaryStorage(
        dictionary_path, device_id
    )

    overrides_storage = HeatmiJsonDictionaryOverridesStorage(
        overrides_path, device_id
    )

    dictionary = await dictionary_storage.load()

    overrides = await overrides_storage.load()

    require(
        dictionary.to_dict() == expected_dictionary,
        "Original dictionary differs after disk round trip.",
    )

    require(
        overrides.to_dict() == expected_overrides,
        "Custom names differ after disk round trip.",
    )

    print("Original dictionary round trip: OK")
    print("Custom names round trip: OK")

    validate_dictionary(dictionary, overrides)

    validate_overrides(dictionary, overrides)

    # ============================================================
    # STAGE 4 - SECOND CONNECTION USING DISK CACHE
    # ============================================================

    print_header("STAGE 4 - SECOND CONNECTION USING DISK CACHE")

    device, collector, errors = await connect_device(
        ip_address, device_id, local_key
    )

    try:

        started = time.perf_counter()

        cached_results = await cached_read(
            device, collector, dictionary, full_results
        )

        cached_elapsed = time.perf_counter() - started

    finally:

        await disconnect_device(device, collector)

    require(
        not errors,
        "Communication errors occurred during the second connection.",
    )

    require(
        dictionary.to_dict() == expected_dictionary,
        "Reading values unexpectedly modified the original dictionary.",
    )

    require(
        overrides.to_dict() == expected_overrides,
        "Reading values unexpectedly modified custom names.",
    )

    # ============================================================
    # STAGE 5 - DICTIONARY REPLACEMENT AND BACKUP VALIDATION
    # ============================================================

    print_header("STAGE 5 - DICTIONARY REPLACEMENT AND BACKUP")

    test_dictionary_replacement(dictionary, overrides)

    original_overrides_file = overrides_path.read_bytes()

    await dictionary_storage.save(dictionary)

    require(
        dictionary_storage.backup_path.exists(),
        "Original dictionary backup was not created.",
    )

    require(
        overrides_path.read_bytes() == original_overrides_file,
        "Saving original dictionary modified the custom names file.",
    )

    backup = HeatmiDictionary.from_json(
        dictionary_storage.backup_path.read_text(encoding="utf-8")
    )

    require(
        backup.to_dict() == expected_dictionary,
        "Original dictionary backup contains unexpected data.",
    )

    print("Original dictionary backup: OK")
    print("Custom names file unchanged: OK")

    validate_overrides(dictionary, overrides)

    # ============================================================
    # FINAL SUMMARY
    # ============================================================

    print_performance_summary(
        full_results,
        cached_results,
        full_elapsed,
        cached_elapsed,
    )

    total_elapsed = time.perf_counter() - total_started

    print_header("FINAL TEST SUMMARY")

    print(f"Original definitions: {dictionary.total_definition_count}")
    print(f"Custom names: {overrides.total_override_count}")
    print(f"Configuration groups: {len(full_results)}")
    print(f"Dictionary complete: {dictionary.is_complete}")
    print(f"Full read time: {full_elapsed:.3f} seconds")
    print(f"Cached read time: {cached_elapsed:.3f} seconds")
    print(f"Total test time: {total_elapsed:.3f} seconds")
    print(f"Test directory: {test_directory.resolve()}")

    print()
    print("Full dictionary read: SUCCESS")
    print("Dictionary serialization: SUCCESS")
    print("Dictionary storage: SUCCESS")
    print("Custom name storage: SUCCESS")
    print("Dictionary resolver: SUCCESS")
    print("Cached configuration decoding: SUCCESS")
    print("Cached system status decoding: SUCCESS")
    print("Cached module status decoding: SUCCESS")
    print("Dictionary replacement: SUCCESS")
    print("Backup validation: SUCCESS")

    print("\nHEATMI DICTIONARY INTEGRATION TEST: SUCCESS")


if __name__ == "__main__":

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:

        asyncio.run(main())

    except KeyboardInterrupt:

        print("\nTest stopped by user.")