"""Tests for persistent Heatmi dictionary storage."""

import asyncio
import json
import os

import pytest

from custom_components.heatmi_local.heatmi.dictionary import (
    HeatmiDictionary,
    HeatmiDictionaryError,
    HeatmiDictionaryVersionError,
)

from custom_components.heatmi_local.heatmi.dictionary_storage import (
    HeatmiDictionaryDeviceMismatchError,
    HeatmiDictionaryStorageError,
    HeatmiJsonDictionaryStorage,
)


DEVICE_ID = "test-device"


@pytest.fixture
def storage(tmp_path):
    return HeatmiJsonDictionaryStorage(
        tmp_path / "HeatmiDictionary.json",
        DEVICE_ID,
    )


def create_dictionary(
    language: str = "pl",
    device_id: str = DEVICE_ID,
) -> HeatmiDictionary:

    dictionary = HeatmiDictionary(
        device_id=device_id,
        model_id="test-model",
        firmware_version="1.0.0",
        language=language,
    )

    dictionary.update_module_status_definitions({
        0x0146: "Otwarcie zaworu EEV",
        0x0159: "Częstotliwość sprężarki",
    })

    return dictionary


@pytest.mark.parametrize("device_id", ["", " ", None, 123])
def test_invalid_device_id(tmp_path, device_id):
    with pytest.raises(ValueError):
        HeatmiJsonDictionaryStorage(
            tmp_path / "dictionary.json",
            device_id,
        )


def test_storage_properties(storage):
    assert storage.device_id == DEVICE_ID
    assert storage.file_path.name == "HeatmiDictionary.json"
    assert storage.backup_path.name == "HeatmiDictionary.json.bak"


@pytest.mark.asyncio
async def test_load_missing_dictionary(storage):
    dictionary = await storage.load()

    assert dictionary.device_id == DEVICE_ID
    assert not dictionary.is_complete
    assert dictionary.total_definition_count == 0
    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_save_dictionary(storage):
    dictionary = create_dictionary()

    await storage.save(dictionary)

    assert storage.file_path.exists()
    assert not storage.backup_path.exists()


@pytest.mark.asyncio
async def test_save_and_load_dictionary(storage):
    dictionary = create_dictionary()

    await storage.save(dictionary)

    restored = await storage.load()

    assert restored.to_dict() == dictionary.to_dict()


@pytest.mark.asyncio
async def test_save_creates_parent_directories(tmp_path):
    storage = HeatmiJsonDictionaryStorage(
        tmp_path / "nested" / "directory" / "dictionary.json",
        DEVICE_ID,
    )

    await storage.save(create_dictionary())

    assert storage.file_path.exists()


@pytest.mark.asyncio
async def test_save_preserves_unicode(storage):
    await storage.save(create_dictionary())

    content = storage.file_path.read_text(encoding="utf-8")

    assert "Częstotliwość sprężarki" in content
    assert "Otwarcie zaworu EEV" in content


@pytest.mark.asyncio
async def test_save_updates_timestamp(storage):
    dictionary = create_dictionary()

    previous_timestamp = dictionary.updated_at

    await storage.save(dictionary)

    assert dictionary.updated_at >= previous_timestamp

    restored = await storage.load()

    assert restored.updated_at == dictionary.updated_at


@pytest.mark.asyncio
async def test_save_preserves_creation_timestamp(storage):
    dictionary = create_dictionary()

    created_at = dictionary.created_at

    await storage.save(dictionary)

    restored = await storage.load()

    assert restored.created_at == created_at


@pytest.mark.asyncio
async def test_second_save_creates_backup(storage):
    await storage.save(create_dictionary("pl"))
    await storage.save(create_dictionary("en"))

    assert storage.backup_path.exists()

    backup = HeatmiDictionary.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    current = await storage.load()

    assert backup.language == "pl"
    assert current.language == "en"


@pytest.mark.asyncio
async def test_backup_contains_previous_version(storage):
    await storage.save(create_dictionary("pl"))
    await storage.save(create_dictionary("en"))
    await storage.save(create_dictionary("de"))

    backup = HeatmiDictionary.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    current = await storage.load()

    assert backup.language == "en"
    assert current.language == "de"


@pytest.mark.asyncio
async def test_save_leaves_no_temporary_files(storage):
    await storage.save(create_dictionary("pl"))
    await storage.save(create_dictionary("en"))

    temporary_files = list(
        storage.file_path.parent.glob("*.tmp")
    )

    assert temporary_files == []


@pytest.mark.asyncio
async def test_restore_missing_dictionary_from_backup(storage):
    await storage.save(create_dictionary("pl"))
    await storage.save(create_dictionary("en"))

    storage.file_path.unlink()

    restored = await storage.load()

    assert restored.language == "pl"
    assert storage.file_path.exists()
    assert storage.backup_path.exists()


@pytest.mark.asyncio
async def test_corrupted_dictionary_without_backup(storage):
    storage.file_path.write_text(
        "invalid JSON",
        encoding="utf-8",
    )

    dictionary = await storage.load()

    assert dictionary.device_id == DEVICE_ID
    assert dictionary.total_definition_count == 0
    assert not storage.file_path.exists()

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 1

    assert corrupted_files[0].read_text(
        encoding="utf-8"
    ) == "invalid JSON"


@pytest.mark.asyncio
async def test_corrupted_dictionary_restored_from_backup(storage):
    await storage.save(create_dictionary("pl"))
    await storage.save(create_dictionary("en"))

    storage.file_path.write_text(
        "invalid JSON",
        encoding="utf-8",
    )

    restored = await storage.load()

    assert restored.language == "pl"
    assert storage.file_path.exists()

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 1


@pytest.mark.asyncio
async def test_both_dictionary_files_corrupted(storage):
    storage.file_path.write_text(
        "invalid main",
        encoding="utf-8",
    )

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    restored = await storage.load()

    assert restored.device_id == DEVICE_ID
    assert restored.total_definition_count == 0

    assert not storage.file_path.exists()
    assert not storage.backup_path.exists()

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 2


@pytest.mark.asyncio
async def test_invalid_utf8_dictionary(storage):
    storage.file_path.write_bytes(b"\xff\xfe\xff")

    restored = await storage.load()

    assert restored.device_id == DEVICE_ID
    assert restored.total_definition_count == 0

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 1


@pytest.mark.asyncio
async def test_valid_dictionary_ignores_corrupted_backup(storage):
    await storage.save(create_dictionary("pl"))

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    restored = await storage.load()

    assert restored.language == "pl"
    assert storage.backup_path.exists()


@pytest.mark.asyncio
async def test_unsupported_schema_is_preserved(storage):
    data = create_dictionary().to_dict()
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
    data = create_dictionary().to_dict()
    data["schema_version"] = 999

    content = json.dumps(data)

    storage.file_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryVersionError):
        await storage.save(create_dictionary())

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == content


@pytest.mark.asyncio
async def test_unsupported_backup_schema_is_preserved(storage):
    data = create_dictionary().to_dict()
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

    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_unsupported_backup_cannot_be_overwritten(storage):
    await storage.save(create_dictionary("pl"))

    data = create_dictionary().to_dict()
    data["schema_version"] = 999

    content = json.dumps(data)

    storage.backup_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryVersionError):
        await storage.save(create_dictionary("en"))

    assert storage.backup_path.read_text(
        encoding="utf-8"
    ) == content

    restored = await storage.load()

    assert restored.language == "pl"


@pytest.mark.asyncio
async def test_save_rejects_another_device(storage):
    dictionary = create_dictionary(
        device_id="other-device"
    )

    with pytest.raises(HeatmiDictionaryDeviceMismatchError):
        await storage.save(dictionary)

    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_load_rejects_another_device(storage):
    dictionary = create_dictionary(
        device_id="other-device"
    )

    storage.file_path.write_text(
        dictionary.to_json(),
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryDeviceMismatchError):
        await storage.load()

    assert storage.file_path.exists()


@pytest.mark.asyncio
async def test_cannot_overwrite_another_device(storage):
    dictionary = create_dictionary(
        device_id="other-device"
    )

    content = dictionary.to_json()

    storage.file_path.write_text(
        content,
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryDeviceMismatchError):
        await storage.save(create_dictionary())

    assert storage.file_path.read_text(
        encoding="utf-8"
    ) == content


@pytest.mark.asyncio
async def test_load_rejects_backup_from_another_device(storage):
    dictionary = create_dictionary(
        device_id="other-device"
    )

    storage.backup_path.write_text(
        dictionary.to_json(),
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryDeviceMismatchError):
        await storage.load()

    assert storage.backup_path.exists()
    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_save_rejects_backup_from_another_device(storage):
    await storage.save(create_dictionary("pl"))

    dictionary = create_dictionary(
        device_id="other-device"
    )

    storage.backup_path.write_text(
        dictionary.to_json(),
        encoding="utf-8",
    )

    with pytest.raises(HeatmiDictionaryDeviceMismatchError):
        await storage.save(create_dictionary("en"))

    restored = await storage.load()

    assert restored.language == "pl"


@pytest.mark.asyncio
async def test_save_preserves_corrupted_dictionary(storage):
    storage.file_path.write_text(
        "invalid main",
        encoding="utf-8",
    )

    await storage.save(create_dictionary())

    restored = await storage.load()

    assert restored.language == "pl"

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 1


@pytest.mark.asyncio
async def test_save_preserves_corrupted_backup(storage):
    await storage.save(create_dictionary("pl"))

    storage.backup_path.write_text(
        "invalid backup",
        encoding="utf-8",
    )

    await storage.save(create_dictionary("en"))

    restored = await storage.load()

    assert restored.language == "en"

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert len(corrupted_files) == 1

    backup = HeatmiDictionary.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    assert backup.language == "pl"


@pytest.mark.asyncio
async def test_save_does_not_replace_valid_backup_with_corrupted_main(storage):
    await storage.save(create_dictionary("pl"))
    await storage.save(create_dictionary("en"))

    storage.file_path.write_text(
        "invalid main",
        encoding="utf-8",
    )

    await storage.save(create_dictionary("de"))

    backup = HeatmiDictionary.from_json(
        storage.backup_path.read_text(encoding="utf-8")
    )

    assert backup.language == "pl"

    restored = await storage.load()

    assert restored.language == "de"


@pytest.mark.asyncio
async def test_invalid_dictionary_cannot_be_saved(storage):
    dictionary = create_dictionary()

    dictionary.module_status.definitions[0x0159] = ""

    with pytest.raises(HeatmiDictionaryError):
        await storage.save(dictionary)

    assert not storage.file_path.exists()


@pytest.mark.asyncio
async def test_failed_write_preserves_previous_dictionary(
    storage,
    monkeypatch,
):
    await storage.save(create_dictionary("pl"))

    original_replace = os.replace

    def failing_replace(source, destination):

        if destination == storage.file_path:
            raise OSError("Simulated write failure")

        return original_replace(source, destination)

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(HeatmiDictionaryStorageError):
        await storage.save(create_dictionary("en"))

    restored = await storage.load()

    assert restored.language == "pl"

    temporary_files = list(
        storage.file_path.parent.glob("*.tmp")
    )

    assert temporary_files == []


@pytest.mark.asyncio
async def test_failed_save_does_not_update_timestamp(
    storage,
    monkeypatch,
):
    dictionary = create_dictionary()

    original_timestamp = dictionary.updated_at

    def failing_write(*args):
        raise OSError("Simulated write failure")

    monkeypatch.setattr(
        storage,
        "_atomic_write",
        failing_write,
    )

    with pytest.raises(HeatmiDictionaryStorageError):
        await storage.save(dictionary)

    assert dictionary.updated_at == original_timestamp


@pytest.mark.asyncio
async def test_read_permission_error(storage, monkeypatch):
    await storage.save(create_dictionary())

    def failing_read(*args):
        raise PermissionError("Access denied")

    monkeypatch.setattr(
        storage,
        "_read_dictionary",
        failing_read,
    )

    with pytest.raises(HeatmiDictionaryStorageError):
        await storage.load()

    assert storage.file_path.exists()

    corrupted_files = list(
        storage.file_path.parent.glob("*.corrupted")
    )

    assert corrupted_files == []


@pytest.mark.asyncio
async def test_concurrent_saves(storage):
    dictionaries = [
        create_dictionary("pl"),
        create_dictionary("en"),
        create_dictionary("de"),
    ]

    await asyncio.gather(
        *(storage.save(dictionary) for dictionary in dictionaries)
    )

    restored = await storage.load()

    assert restored.language in {"pl", "en", "de"}
    assert storage.backup_path.exists()

    temporary_files = list(
        storage.file_path.parent.glob("*.tmp")
    )

    assert temporary_files == []


@pytest.mark.asyncio
async def test_concurrent_load_and_save(storage):
    await storage.save(create_dictionary("pl"))

    results = await asyncio.gather(
        storage.save(create_dictionary("en")),
        storage.load(),
        storage.load(),
    )

    for dictionary in results[1:]:
        assert dictionary.device_id == DEVICE_ID
        assert dictionary.language in {"pl", "en"}

    restored = await storage.load()

    assert restored.language == "en"


@pytest.mark.asyncio
async def test_loaded_dictionary_is_independent(storage):
    await storage.save(create_dictionary("pl"))

    first = await storage.load()
    second = await storage.load()

    first.language = "en"
    first.module_status.definitions[0x0159] = "Changed"

    assert second.language == "pl"

    assert (
        second.module_status.definitions[0x0159]
        == "Częstotliwość sprężarki"
    )