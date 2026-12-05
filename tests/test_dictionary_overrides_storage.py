"""Tests for persistent user-defined Heatmi dictionary names."""

import asyncio
import json
import os

import pytest

from custom_components.heatmi_local.heatmi.dictionary import (
    HeatmiDictionaryVersionError,
)

from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrideError,
    HeatmiDictionaryOverrides,
    HeatmiDictionarySection,
)

from custom_components.heatmi_local.heatmi.dictionary_storage import (
    HeatmiDictionaryDeviceMismatchError,
    HeatmiDictionaryStorageError,
)

from custom_components.heatmi_local.heatmi.dictionary_overrides_storage import (
    HeatmiDictionaryOverridesRecoveryError,
    HeatmiJsonDictionaryOverridesStorage,
)


DEVICE_ID = "test-device"

SECTION = HeatmiDictionarySection.PARAMETER_NAMES

PARAMETER_KEY = "01B5"


@pytest.fixture
def storage(tmp_path):

    return HeatmiJsonDictionaryOverridesStorage(
        tmp_path / "HeatmiDictionaryOverrides.json",
        DEVICE_ID,
    )


def create_overrides(
    name: str = "Krzywa grzewcza strefy 1",
    device_id: str = DEVICE_ID,
) -> HeatmiDictionaryOverrides:

    overrides = HeatmiDictionaryOverrides(
        device_id=device_id
    )

    overrides.set_override(
        SECTION, PARAMETER_KEY, name
    )

    return overrides


def get_name(
    overrides: HeatmiDictionaryOverrides,
) -> str | None:

    return overrides.get_override(
        SECTION, PARAMETER_KEY
    )


@pytest.mark.parametrize("device_id", ["", " ", None, 123])
def test_invalid_device_id(tmp_path, device_id):

    with pytest.raises(ValueError):

        HeatmiJsonDictionaryOverridesStorage(
            tmp_path / "overrides.json",
            device_id,
        )


def test_storage_properties(storage):

    assert storage.device_id == DEVICE_ID

    assert (
        storage.file_path.name
        == "HeatmiDictionaryOverrides.json"
    )

    assert (
        storage.backup_path.name
        == "HeatmiDictionaryOverrides.json.bak"
    )


@pytest.mark.asyncio
async def test_load_missing_overrides(storage):

    overrides = await storage.load()

    assert overrides.device_id == DEVICE_ID
    assert overrides.is_empty

    assert not storage.file_path.exists()
    assert not storage.backup_path.exists()


@pytest.mark.asyncio
async def test_save_overrides(storage):

    await storage.save(create_overrides())

    assert storage.file_path.exists()
    assert not storage.backup_path.exists()


@pytest.mark.asyncio
async def test_save_and_load_overrides(storage):

    overrides = create_overrides()

    await storage.save(overrides)

    restored = await storage.load()

    assert restored.to_dict() == overrides.to_dict()


@pytest.mark.asyncio
async def test_save_creates_parent_directories(tmp_path):

    storage = HeatmiJsonDictionaryOverridesStorage(
        tmp_path / "nested" / "data" / "overrides.json",
        DEVICE_ID,
    )

    await storage.save(create_overrides())

    assert storage.file_path.exists()


@pytest.mark.asyncio
async def test_unicode_preserved(storage):

    await storage.save(
        create_overrides("Temperatura źródła ciepła")
    )

    content = storage.file_path.read_text(
        encoding="utf-8"
    )

    assert "Temperatura źródła ciepła" in content


@pytest.mark.asyncio
async def test_save_updates_timestamp(storage):

    overrides = create_overrides()

    previous = overrides.updated_at

    await storage.save(overrides)

    restored = await storage.load()

    assert overrides.updated_at >= previous

    assert (
        restored.updated_at
        == overrides.updated_at
    )


@pytest.mark.asyncio
async def test_creation_timestamp_preserved(storage):

    overrides = create_overrides()

    created_at = overrides.created_at

    await storage.save(overrides)

    restored = await storage.load()

    assert restored.created_at == created_at


@pytest.mark.asyncio
async def test_second_save_creates_backup(storage):

    await storage.save(create_overrides("First"))
    await storage.save(create_overrides("Second"))

    assert storage.backup_path.exists()

    backup = HeatmiDictionaryOverrides.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    current = await storage.load()

    assert get_name(backup) == "First"
    assert get_name(current) == "Second"


@pytest.mark.asyncio
async def test_backup_contains_previous_version(storage):

    await storage.save(create_overrides("First"))
    await storage.save(create_overrides("Second"))
    await storage.save(create_overrides("Third"))

    backup = HeatmiDictionaryOverrides.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    current = await storage.load()

    assert get_name(backup) == "Second"
    assert get_name(current) == "Third"


@pytest.mark.asyncio
async def test_no_temporary_files_after_save(storage):

    await storage.save(create_overrides("First"))
    await storage.save(create_overrides("Second"))

    temporary_files = list(
        storage.file_path.parent.glob("*.tmp")
    )

    assert temporary_files == []


@pytest.mark.asyncio
async def test_restore_missing_main_from_backup(storage):

    await storage.save(create_overrides("First"))
    await storage.save(create_overrides("Second"))

    storage.file_path.unlink()

    restored = await storage.load()

    assert get_name(restored) == "First"

    assert storage.file_path.exists()
    assert storage.backup_path.exists()


@pytest.mark.asyncio
async def test_restore_corrupted_main_from_backup(storage):

    await storage.save(create_overrides("First"))
    await storage.save(create_overrides("Second"))

    storage.file_path.write_text(
        "invalid JSON",
        encoding="utf-8",
    )

    restored = await storage.load()

    assert get_name(restored) == "First"

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 1

    assert corrupted_files[0].read_text(
        encoding="utf-8"
    ) == "invalid JSON"


@pytest.mark.asyncio
async def test_corrupted_main_without_backup(storage):

    storage.file_path.write_text(
        "invalid JSON",
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryOverridesRecoveryError
    ):
        await storage.load()

    assert storage.file_path.exists()

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == "invalid JSON"


@pytest.mark.asyncio
async def test_corrupted_main_cannot_be_overwritten(storage):

    storage.file_path.write_text(
        "invalid JSON",
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryOverridesRecoveryError
    ):
        await storage.save(create_overrides())

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == "invalid JSON"


@pytest.mark.asyncio
async def test_both_files_corrupted(storage):

    storage.file_path.write_text(
        "invalid main",
        encoding="utf-8",
    )

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryOverridesRecoveryError
    ):
        await storage.load()

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == "invalid main"

    assert storage.backup_path.read_text(
        encoding="utf-8"
    ) == "invalid backup"


@pytest.mark.asyncio
async def test_both_corrupted_files_cannot_be_overwritten(storage):

    storage.file_path.write_text(
        "invalid main",
        encoding="utf-8",
    )

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryOverridesRecoveryError
    ):
        await storage.save(create_overrides())

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == "invalid main"

    assert storage.backup_path.read_text(
        encoding="utf-8"
    ) == "invalid backup"


@pytest.mark.asyncio
async def test_corrupted_backup_without_main(storage):

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryOverridesRecoveryError
    ):
        await storage.load()

    assert storage.backup_path.exists()
    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_invalid_utf8_preserved(storage):

    content = b"\xff\xfe\xff"

    storage.file_path.write_bytes(content)

    with pytest.raises(
        HeatmiDictionaryOverridesRecoveryError
    ):
        await storage.load()

    assert storage.file_path.read_bytes() == content


@pytest.mark.asyncio
async def test_valid_main_ignores_corrupted_backup(storage):

    await storage.save(create_overrides("First"))

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    restored = await storage.load()

    assert get_name(restored) == "First"


@pytest.mark.asyncio
async def test_save_preserves_corrupted_backup(storage):

    await storage.save(create_overrides("First"))

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    await storage.save(create_overrides("Second"))

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 1

    backup = HeatmiDictionaryOverrides.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    current = await storage.load()

    assert get_name(backup) == "First"
    assert get_name(current) == "Second"


@pytest.mark.asyncio
async def test_save_recovers_corrupted_main(storage):

    await storage.save(create_overrides("First"))
    await storage.save(create_overrides("Second"))

    storage.file_path.write_text(
        "invalid main",
        encoding="utf-8",
    )

    await storage.save(create_overrides("Third"))

    backup = HeatmiDictionaryOverrides.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    current = await storage.load()

    assert get_name(backup) == "First"
    assert get_name(current) == "Third"


@pytest.mark.asyncio
async def test_unsupported_schema_preserved(storage):

    data = create_overrides().to_dict()

    data["schema_version"] = 999

    content = json.dumps(data)

    storage.file_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryVersionError):
        await storage.load()

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == content


@pytest.mark.asyncio
async def test_unsupported_schema_cannot_be_overwritten(storage):

    data = create_overrides().to_dict()

    data["schema_version"] = 999

    content = json.dumps(data)

    storage.file_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryVersionError):
        await storage.save(create_overrides())

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == content


@pytest.mark.asyncio
async def test_unsupported_backup_schema_preserved(storage):

    data = create_overrides().to_dict()

    data["schema_version"] = 999

    content = json.dumps(data)

    storage.backup_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryVersionError):
        await storage.load()

    assert storage.backup_path.read_text(
        encoding="utf-8"
    ) == content


@pytest.mark.asyncio
async def test_unsupported_backup_cannot_be_overwritten(storage):

    await storage.save(create_overrides("First"))

    data = create_overrides().to_dict()

    data["schema_version"] = 999

    content = json.dumps(data)

    storage.backup_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryVersionError):
        await storage.save(create_overrides("Second"))

    restored = await storage.load()

    assert get_name(restored) == "First"

    assert storage.backup_path.read_text(
        encoding="utf-8"
    ) == content


@pytest.mark.asyncio
async def test_save_rejects_another_device(storage):

    overrides = create_overrides(
        device_id="other-device"
    )

    with pytest.raises(
        HeatmiDictionaryDeviceMismatchError
    ):
        await storage.save(overrides)

    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_load_rejects_another_device(storage):

    overrides = create_overrides(
        device_id="other-device"
    )

    storage.file_path.write_text(
        overrides.to_json(),
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryDeviceMismatchError
    ):
        await storage.load()

    assert storage.file_path.exists()


@pytest.mark.asyncio
async def test_foreign_device_cannot_be_overwritten(storage):

    overrides = create_overrides(
        device_id="other-device"
    )

    content = overrides.to_json()

    storage.file_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryDeviceMismatchError
    ):
        await storage.save(create_overrides())

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == content


@pytest.mark.asyncio
async def test_foreign_backup_cannot_be_loaded(storage):

    overrides = create_overrides(
        device_id="other-device"
    )

    storage.backup_path.write_text(
        overrides.to_json(),
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryDeviceMismatchError
    ):
        await storage.load()

    assert not storage.file_path.exists()
    assert storage.backup_path.exists()


@pytest.mark.asyncio
async def test_foreign_backup_cannot_be_overwritten(storage):

    await storage.save(create_overrides("First"))

    overrides = create_overrides(
        device_id="other-device"
    )

    storage.backup_path.write_text(
        overrides.to_json(),
        encoding="utf-8",
    )

    with pytest.raises(
        HeatmiDictionaryDeviceMismatchError
    ):
        await storage.save(create_overrides("Second"))

    restored = await storage.load()

    assert get_name(restored) == "First"


@pytest.mark.asyncio
async def test_invalid_overrides_cannot_be_saved(storage):

    overrides = create_overrides()

    overrides.parameter_names[PARAMETER_KEY] = ""

    with pytest.raises(HeatmiDictionaryOverrideError):
        await storage.save(overrides)

    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_empty_overrides_can_be_saved(storage):

    await storage.save(create_overrides())

    overrides = await storage.load()

    overrides.clear()

    await storage.save(overrides)

    restored = await storage.load()

    assert restored.is_empty

    backup = HeatmiDictionaryOverrides.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    assert not backup.is_empty


@pytest.mark.asyncio
async def test_failed_write_preserves_previous_data(
    storage,
    monkeypatch,
):

    await storage.save(create_overrides("First"))

    original_replace = os.replace

    def failing_replace(source, destination):

        if destination == storage.file_path:
            raise OSError("Simulated write failure")

        return original_replace(source, destination)

    monkeypatch.setattr(
        os, "replace", failing_replace
    )

    with pytest.raises(HeatmiDictionaryStorageError):
        await storage.save(create_overrides("Second"))

    restored = await storage.load()

    assert get_name(restored) == "First"

    temporary_files = list(
        storage.file_path.parent.glob("*.tmp")
    )

    assert temporary_files == []


@pytest.mark.asyncio
async def test_failed_save_preserves_timestamp(
    storage,
    monkeypatch,
):

    overrides = create_overrides()

    previous_timestamp = overrides.updated_at

    def failing_save(*args):
        raise OSError("Simulated write failure")

    monkeypatch.setattr(
        storage, "_save_sync", failing_save
    )

    with pytest.raises(HeatmiDictionaryStorageError):
        await storage.save(overrides)

    assert overrides.updated_at == previous_timestamp


@pytest.mark.asyncio
async def test_read_permission_error(storage, monkeypatch):

    await storage.save(create_overrides())

    def failing_read(*args):
        raise PermissionError("Access denied")

    monkeypatch.setattr(
        storage, "_read_overrides", failing_read
    )

    with pytest.raises(HeatmiDictionaryStorageError):
        await storage.load()

    assert storage.file_path.exists()


@pytest.mark.asyncio
async def test_concurrent_saves(storage):

    overrides = [
        create_overrides("First"),
        create_overrides("Second"),
        create_overrides("Third"),
    ]

    await asyncio.gather(
        *(storage.save(item) for item in overrides)
    )

    restored = await storage.load()

    assert get_name(restored) in {
        "First",
        "Second",
        "Third",
    }

    assert storage.backup_path.exists()

    assert list(
        storage.file_path.parent.glob("*.tmp")
    ) == []


@pytest.mark.asyncio
async def test_concurrent_load_and_save(storage):

    await storage.save(create_overrides("First"))

    results = await asyncio.gather(
        storage.save(create_overrides("Second")),
        storage.load(),
        storage.load(),
    )

    for overrides in results[1:]:

        assert get_name(overrides) in {
            "First",
            "Second",
        }

    restored = await storage.load()

    assert get_name(restored) == "Second"


@pytest.mark.asyncio
async def test_loaded_overrides_are_independent(storage):

    await storage.save(create_overrides("First"))

    first = await storage.load()
    second = await storage.load()

    first.set_override(
        SECTION, PARAMETER_KEY, "Changed"
    )

    assert get_name(second) == "First"


@pytest.mark.asyncio
async def test_all_sections_preserved(storage):

    overrides = HeatmiDictionaryOverrides(
        device_id=DEVICE_ID
    )

    entries = [
        (HeatmiDictionarySection.GROUP_NAMES, "018C"),
        (HeatmiDictionarySection.PARAMETER_NAMES, "01B5"),
        (HeatmiDictionarySection.CONFIGURATION_ENUMS, "23:5"),
        (HeatmiDictionarySection.SYSTEM_STATUS_NAMES, "1:0101"),
        (HeatmiDictionarySection.SYSTEM_STATUS_ENUMS, "0174"),
        (HeatmiDictionarySection.MODULE_STATUS_NAMES, "0159"),
    ]

    for section, key in entries:

        overrides.set_override(
            section, key, f"Custom {key}"
        )

    await storage.save(overrides)

    restored = await storage.load()

    assert restored.total_override_count == 6

    assert restored.to_dict() == overrides.to_dict()