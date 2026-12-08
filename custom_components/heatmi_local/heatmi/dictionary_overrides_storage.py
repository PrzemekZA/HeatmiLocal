"""Persistent storage for user-defined Heatmi dictionary names."""

import asyncio
import logging
from uuid import uuid4

from pathlib import Path
from typing import Protocol

from .dictionary import (
    HeatmiDictionaryError,
    HeatmiDictionaryVersionError,
)

from .dictionary_overrides import HeatmiDictionaryOverrides

from .dictionary_storage import (
    HeatmiDictionaryStorageError,
    HeatmiDictionaryDeviceMismatchError,
    HeatmiJsonDictionaryStorage,
)


_LOGGER = logging.getLogger(__name__)


class HeatmiDictionaryOverridesRecoveryError(
    HeatmiDictionaryStorageError
):
    """User-defined names cannot be safely recovered."""


class HeatmiDictionaryOverridesStorage(Protocol):
    """Common asynchronous override storage interface."""

    async def load(self) -> HeatmiDictionaryOverrides:
        ...

    async def save(self, overrides: HeatmiDictionaryOverrides) -> None:
        ...


class HeatmiJsonDictionaryOverridesStorage:
    """File-based storage for user-defined dictionary names."""

    def __init__(
        self,
        file_path: str | Path,
        device_id: str,
    ) -> None:

        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("Device ID must not be empty.")

        self._file_path = Path(file_path)
        self._device_id = device_id
        self._lock = asyncio.Lock()

    @property
    def file_path(self) -> Path:
        return self._file_path

    @property
    def backup_path(self) -> Path:
        return self._file_path.with_name(
            self._file_path.name + ".bak"
        )

    @property
    def device_id(self) -> str:
        return self._device_id

    def _create_empty_overrides(self) -> HeatmiDictionaryOverrides:

        return HeatmiDictionaryOverrides(
            device_id=self._device_id
        )

    def _validate_device(
        self,
        overrides: HeatmiDictionaryOverrides,
    ) -> None:

        if not overrides.matches_device(self._device_id):
            raise HeatmiDictionaryDeviceMismatchError(
                "Dictionary overrides belong to another device."
            )

    def _read_overrides(
        self,
        path: Path,
    ) -> HeatmiDictionaryOverrides:

        content = path.read_text(encoding="utf-8")

        overrides = HeatmiDictionaryOverrides.from_json(content)

        self._validate_device(overrides)

        return overrides

    def _load_sync(self) -> HeatmiDictionaryOverrides:

        main_exists = self._file_path.exists()
        backup_exists = self.backup_path.exists()

        if not main_exists and not backup_exists:
            return self._create_empty_overrides()

        main_corrupted = False

        if main_exists:

            try:
                return self._read_overrides(self._file_path)

            except (
                HeatmiDictionaryVersionError,
                HeatmiDictionaryDeviceMismatchError,
            ):
                raise

            except (HeatmiDictionaryError, UnicodeError) as error:

                main_corrupted = True

                _LOGGER.warning(
                    "Cannot decode dictionary overrides (%s).",
                    type(error).__name__,
                )

        if backup_exists:

            try:
                overrides = self._read_overrides(self.backup_path)

            except (
                HeatmiDictionaryVersionError,
                HeatmiDictionaryDeviceMismatchError,
            ):
                raise

            except (HeatmiDictionaryError, UnicodeError):

                raise HeatmiDictionaryOverridesRecoveryError(
                    "Dictionary overrides backup is corrupted. "
                    "Existing files have been preserved."
                ) from None

            if main_corrupted:

                HeatmiJsonDictionaryStorage._preserve_corrupted_file(
                    self._file_path
                )

            HeatmiJsonDictionaryStorage._atomic_copy(
                self.backup_path, self._file_path
            )

            _LOGGER.info("Dictionary overrides restored from backup.")

            return overrides

        raise HeatmiDictionaryOverridesRecoveryError(
            "Dictionary overrides are corrupted and no backup exists. "
            "The original file has been preserved."
        )

    def _save_sync(self, content: str) -> None:

        # Ensure existing user-defined names can be safely loaded.
        # This also restores a valid backup when necessary.
        self._load_sync()

        if self.backup_path.exists():

            try:
                self._read_overrides(self.backup_path)

            except (
                HeatmiDictionaryVersionError,
                HeatmiDictionaryDeviceMismatchError,
            ):
                raise

            except (HeatmiDictionaryError, UnicodeError):

                # The main file was successfully validated above.
                # Preserve the corrupted backup before replacing it.
                HeatmiJsonDictionaryStorage._preserve_corrupted_file(
                    self.backup_path
                )

        if self._file_path.exists():

            HeatmiJsonDictionaryStorage._atomic_copy(
                self._file_path, self.backup_path
            )

        HeatmiJsonDictionaryStorage._atomic_write(
            self._file_path, content
        )

    async def load(self) -> HeatmiDictionaryOverrides:
        """Load or safely recover user-defined names."""

        async with self._lock:

            try:

                return await HeatmiJsonDictionaryStorage._run_io(
                    self._load_sync
                )

            except OSError:

                raise HeatmiDictionaryStorageError(
                    "Cannot load dictionary overrides."
                ) from None

    async def save(
        self,
        overrides: HeatmiDictionaryOverrides,
    ) -> None:
        """Validate and atomically save user-defined names."""

        async with self._lock:

            self._validate_device(overrides)

            snapshot = overrides.clone()
            snapshot.touch()

            content = snapshot.to_json()

            try:

                await HeatmiJsonDictionaryStorage._run_io(
                    self._save_sync, content
                )

            except OSError:

                raise HeatmiDictionaryStorageError(
                    "Cannot save dictionary overrides."
                ) from None

            overrides.updated_at = snapshot.updated_at

    def _recover_sync(self, content: str) -> None:
        # Explicit recovery only. Copy both original files before replacing either.
        suffix = f".{uuid4().hex}.recovery"
        for path in (self._file_path, self.backup_path):
            if path.exists():
                HeatmiJsonDictionaryStorage._atomic_copy(path, path.with_name(path.name + suffix))
        HeatmiJsonDictionaryStorage._atomic_write(self.backup_path, content)
        HeatmiJsonDictionaryStorage._atomic_write(self._file_path, content)

    async def recover(self, overrides: HeatmiDictionaryOverrides) -> None:
        """Explicitly replace unreadable overlays, preserving original bytes."""
        async with self._lock:
            self._validate_device(overrides)
            snapshot = overrides.clone()
            snapshot.touch()
            await HeatmiJsonDictionaryStorage._run_io(self._recover_sync, snapshot.to_json())
            overrides.updated_at = snapshot.updated_at

    async def read_preserved(self) -> dict[str, str]:
        """Return raw bytes of active files for admin recovery downloads."""
        import base64

        def read():
            result = {}
            for path in (self._file_path, self.backup_path):
                if path.exists():
                    with path.open("rb") as stream:
                        data = stream.read(2_000_001)
                    if len(data) > 2_000_000:
                        raise ValueError("Dictionary file too large.")
                    result[path.name] = base64.b64encode(data).decode("ascii")
            return result

        async with self._lock:
            return await HeatmiJsonDictionaryStorage._run_io(read)
