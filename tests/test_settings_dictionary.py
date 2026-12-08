"""Settings and recovery regressions independent of Home Assistant and the network."""

import asyncio
import base64
from unittest.mock import AsyncMock

import pytest

from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.dictionary import HeatmiDictionary
from custom_components.heatmi_local.heatmi.dictionary_overrides import (
    HeatmiDictionaryOverrides as Overrides,
    HeatmiDictionarySection as Section,
)
from custom_components.heatmi_local.heatmi.dictionary_overrides_storage import (
    HeatmiDictionaryOverridesRecoveryError,
    HeatmiJsonDictionaryOverridesStorage,
)
from custom_components.heatmi_local.heatmi.dictionary_resolver import HeatmiDictionaryResolver
from custom_components.heatmi_local.heatmi.settings import apply_edits, dictionary_groups, import_overrides, override_diff


@pytest.fixture
def resolver():
    data = HeatmiDictionary(device_id="test-device").to_dict()
    data["configuration"]["groups"] = [
        {"index": 0, "id": 396, "name": "Parametry", "flags": 0},
        {"index": 1, "id": 397, "name": "EEV", "flags": 0},
    ]
    data["configuration"]["parameter_groups"] = {
        "0": [{"index": 0, "id": 411, "name": "Tryb"}],
        "1": [{"index": 0, "id": 459, "name": "Tryb"}],
    }
    data["configuration"]["enum_dictionaries"] = {"0": [{"index": 0, "id": 1179, "name": "BAK"}]}
    data["module_status"]["definitions"] = {"325": "BAK"}
    data["system_status"] = {"definitions": [{"index": 1, "format": 257, "name": "TR"}], "enums": {"372": "ON"}}
    dictionary = HeatmiDictionary.from_dict(data)
    return HeatmiDictionaryResolver(dictionary, Overrides(device_id="test-device"))


def test_group_order_and_keys(resolver):
    groups = dictionary_groups(resolver)
    assert [g["key"] for g in groups] == ["module", "system", "parameter:0", "parameter:1", "enums", "energy_statistics_names", "error_descriptions"]
    assert groups[2]["number"] == "01"
    assert groups[3]["number"] == "02"
    assert groups[2]["rows"][1]["key"] == "019B"
    assert groups[4]["rows"][0]["key"] == "00:0"
    assert groups[4]["rows"][1]["key"] == "0174"
    assert len({(r["section"], r["key"]) for g in groups for r in g["rows"]}) == 8


def test_edit_preserves_original_and_schema(resolver):
    before = resolver.dictionary.to_dict()
    updated = apply_edits(resolver, [{"section": "parameter_names", "key": "019B", "name": " Tryb pracy "}])
    assert updated.get_override(Section.PARAMETER_NAMES, "019B") == "Tryb pracy"
    assert resolver.dictionary.to_dict() == before
    assert resolver.overrides.is_empty
    assert set(updated.to_dict()) == set(resolver.overrides.to_dict())
    resolver.replace_overrides(updated)
    removed = apply_edits(resolver, [{"section": "parameter_names", "key": "019B", "name": ""}])
    assert removed.is_empty


@pytest.mark.parametrize("edits", [[{"section": "parameter_names", "key": "FFFF", "name": "x"}], [{"section": "module_status_names", "key": "019B", "name": "x"}], [{"section": "parameter_names", "key": "019B", "name": "x"}]*2])
def test_reject_invalid_edits(resolver, edits):
    with pytest.raises(ValueError):
        apply_edits(resolver, edits)
    assert resolver.overrides.is_empty


@pytest.mark.parametrize("mode,expected,keep", [("fill", "old", True), ("merge", "new", True), ("replace", "new", False)])
def test_import_modes(resolver, mode, expected, keep):
    current = resolver.overrides
    current.set_override(Section.PARAMETER_NAMES, "019B", "old")
    current.set_override(Section.PARAMETER_NAMES, "FFFF", "orphan")
    incoming = Overrides(device_id=current.device_id)
    incoming.set_override(Section.PARAMETER_NAMES, "019B", "new")
    incoming.set_override(Section.MODULE_STATUS_NAMES, "0145", "module")
    updated = import_overrides(current, incoming.to_dict(), mode)
    assert updated.get_override(Section.PARAMETER_NAMES, "019B") == expected
    assert updated.has_override(Section.PARAMETER_NAMES, "FFFF") == keep
    assert current.get_override(Section.PARAMETER_NAMES, "019B") == "old"
    assert len(override_diff(current, updated)) == (1 if mode == "fill" else 2 if mode == "merge" else 3)


def test_import_rejects_foreign_and_invalid(resolver):
    for document in (Overrides(device_id="other").to_dict(), {"schema_version": 99}):
        with pytest.raises(ValueError):
            import_overrides(resolver.overrides, document, "replace")


@pytest.mark.asyncio
async def test_explicit_recovery_preserves_files(tmp_path):
    main = tmp_path / "overrides.json"
    storage = HeatmiJsonDictionaryOverridesStorage(main, "test-device")
    main.write_bytes(b"corrupt-main\xff")
    storage.backup_path.write_bytes(b"corrupt-backup")
    with pytest.raises(HeatmiDictionaryOverridesRecoveryError):
        await storage.save(Overrides(device_id="test-device"))
    assert base64.b64decode((await storage.read_preserved())[main.name]) == b"corrupt-main\xff"
    replacement = Overrides(device_id="test-device")
    replacement.set_override(Section.GROUP_NAMES, "018C", "Recovered")
    await storage.recover(replacement)
    assert (await storage.load()).to_dict() == replacement.to_dict()
    assert {p.read_bytes() for p in tmp_path.glob("*.recovery")} == {b"corrupt-main\xff", b"corrupt-backup"}


@pytest.mark.asyncio
async def test_client_can_start_with_unrecoverable_overrides(tmp_path):
    storage = HeatmiJsonDictionaryOverridesStorage(tmp_path / "overrides.json", "test-device")
    storage.file_path.write_bytes(b"broken")
    original = AsyncMock()
    original.load.return_value = HeatmiDictionary(device_id="test-device")
    client = HeatmiClient(AsyncMock(), original, storage)
    client._run = AsyncMock(side_effect=lambda: None)
    await client.start()
    await asyncio.sleep(0)
    assert client.overrides_error
    assert client.resolver.overrides.is_empty
    assert storage.file_path.read_bytes() == b"broken"
    await client.stop()
