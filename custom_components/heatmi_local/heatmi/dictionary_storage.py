"""Persistent storage for original Heatmi dictionaries."""

import asyncio
import logging
import os
import shutil
import tempfile

from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from .dictionary import (
    HeatmiDictionary,
    HeatmiDictionaryError,
    HeatmiDictionaryVersionError,
)


_LOGGER = logging.getLogger(__name__)


class HeatmiDictionaryStorageError(RuntimeError):
    """Heatmi dictionary storage operation failed."""


class HeatmiDictionaryDeviceMismatchError(HeatmiDictionaryStorageError):
    """Dictionary belongs to another device."""


class HeatmiDictionaryStorage(Protocol):
    """Common asynchronous dictionary storage interface."""

    async def load(self) -> HeatmiDictionary:
        """Load the dictionary."""
        ...

    async def save(self, dictionary: HeatmiDictionary) -> None:
        """Save the dictionary."""
        ...


class HeatmiJsonDictionaryStorage:
    """File-based dictionary storage for standalone applications."""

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

    def _create_empty_dictionary(self) -> HeatmiDictionary:
        return HeatmiDictionary(device_id=self._device_id)

    def _validate_device(
        self,
        dictionary: HeatmiDictionary,
    ) -> None:

        if not dictionary.matches_device(self._device_id):
            raise HeatmiDictionaryDeviceMismatchError(
                "Dictionary belongs to another device. "
                f"Expected: {self._device_id}, "
                f"received: {dictionary.device_id}."
            )

    def _read_dictionary(self, path: Path) -> HeatmiDictionary:
        content = path.read_text(encoding="utf-8")

        dictionary = HeatmiDictionary.from_json(content)

        self._validate_device(dictionary)

        return dictionary

    @staticmethod
    def _preserve_corrupted_file(path: Path) -> Path:
        timestamp = datetime.now(timezone.utc).strftime(
            "%Y%m%d_%H%M%S_%f"
        )

        corrupted_path = path.with_name(
            f"{path.name}.{timestamp}.corrupted"
        )

        os.replace(path, corrupted_path)

        _LOGGER.warning(
            "Corrupted dictionary preserved: %s",
            corrupted_path,
        )

        return corrupted_path

    @staticmethod
    def _atomic_write(path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)

        temporary_path: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f"{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:

                temporary_path = Path(temporary_file.name)

                temporary_file.write(content)
                temporary_file.flush()

                os.fsync(temporary_file.fileno())

            os.replace(temporary_path, path)

        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    @staticmethod
    def _atomic_copy(source: Path, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)

        temporary_path: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(
                dir=destination.parent,
                prefix=f"{destination.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:

                temporary_path = Path(temporary_file.name)

            shutil.copyfile(source, temporary_path)

            with temporary_path.open("r+b") as temporary_file:
                os.fsync(temporary_file.fileno())

            os.replace(temporary_path, destination)

        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def _load_sync(self) -> HeatmiDictionary:
        if self._file_path.exists():

            try:
                return self._read_dictionary(self._file_path)

            except (
                HeatmiDictionaryVersionError,
                HeatmiDictionaryDeviceMismatchError,
            ):
                raise

            except (HeatmiDictionaryError, UnicodeError) as error:
                _LOGGER.warning(
                    "Cannot decode dictionary %s: %s",
                    self._file_path,
                    error,
                )

                self._preserve_corrupted_file(self._file_path)

        if self.backup_path.exists():

            try:
                dictionary = self._read_dictionary(
                    self.backup_path
                )

            except (
                HeatmiDictionaryVersionError,
                HeatmiDictionaryDeviceMismatchError,
            ):
                raise

            except (HeatmiDictionaryError, UnicodeError) as error:
                _LOGGER.warning(
                    "Cannot decode backup dictionary %s: %s",
                    self.backup_path,
                    error,
                )

                self._preserve_corrupted_file(self.backup_path)

            else:
                self._atomic_copy(
                    self.backup_path,
                    self._file_path,
                )

                _LOGGER.info(
                    "Dictionary restored from backup: %s",
                    self._file_path,
                )

                return dictionary

        return self._create_empty_dictionary()

    def _save_sync(self, content: str) -> None:
        # Validate existing files before replacing them.
        # Unsupported versions and foreign dictionaries
        # must never be overwritten automatically.

        if self._file_path.exists():

            try:
                self._read_dictionary(self._file_path)

            except (
                HeatmiDictionaryVersionError,
                HeatmiDictionaryDeviceMismatchError,
            ):
                raise

            except (HeatmiDictionaryError, UnicodeError):
                self._preserve_corrupted_file(self._file_path)

        if self.backup_path.exists():

            try:
                self._read_dictionary(self.backup_path)

            except (
                HeatmiDictionaryVersionError,
                HeatmiDictionaryDeviceMismatchError,
            ):
                raise

            except (HeatmiDictionaryError, UnicodeError):
                self._preserve_corrupted_file(self.backup_path)

        if self._file_path.exists():
            self._atomic_copy(
                self._file_path,
                self.backup_path,
            )

        self._atomic_write(self._file_path, content)

    @staticmethod
    async def _run_io(function, *args):
        """Keep the storage lock until background I/O finishes."""

        task = asyncio.create_task(
            asyncio.to_thread(function, *args)
        )

        try:
            return await asyncio.shield(task)

        except asyncio.CancelledError:
            try:
                await task
            except Exception:
                _LOGGER.exception(
                    "Dictionary I/O failed during cancellation."
                )

            raise

    async def load(self) -> HeatmiDictionary:
        """Load or recover the original dictionary."""

        async with self._lock:

            try:
                return await self._run_io(self._load_sync)

            except OSError as error:
                raise HeatmiDictionaryStorageError(
                    f"Cannot load dictionary: {self._file_path}"
                ) from error

    async def save(self, dictionary: HeatmiDictionary) -> None:
        """Validate and atomically save the dictionary."""

        async with self._lock:

            self._validate_device(dictionary)

            snapshot = dictionary.clone()
            snapshot.touch()

            content = snapshot.to_json()

            try:
                await self._run_io(self._save_sync, content)

            except OSError as error:
                raise HeatmiDictionaryStorageError(
                    f"Cannot save dictionary: {self._file_path}"
                ) from error

            dictionary.updated_at = snapshot.updated_at