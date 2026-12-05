"""User-defined names for Heatmi dictionary definitions."""

import json

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar

from .dictionary import (
    HeatmiDictionaryError,
    HeatmiDictionaryVersionError,
    parse_datetime,
    utc_now,
)


class HeatmiDictionaryOverrideError(HeatmiDictionaryError):
    """Invalid dictionary override."""


class HeatmiDictionarySection(StrEnum):
    """Supported dictionary sections."""

    GROUP_NAMES = "group_names"
    PARAMETER_NAMES = "parameter_names"
    CONFIGURATION_ENUMS = "configuration_enums"
    SYSTEM_STATUS_NAMES = "system_status_names"
    SYSTEM_STATUS_ENUMS = "system_status_enums"
    MODULE_STATUS_NAMES = "module_status_names"


@dataclass(slots=True)
class HeatmiDictionaryOverrides:
    """User-defined names independent of original definitions."""

    SCHEMA_VERSION: ClassVar[int] = 1

    device_id: str = ""

    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    group_names: dict[str, str] = field(default_factory=dict)
    parameter_names: dict[str, str] = field(default_factory=dict)
    configuration_enums: dict[str, str] = field(default_factory=dict)
    system_status_names: dict[str, str] = field(default_factory=dict)
    system_status_enums: dict[str, str] = field(default_factory=dict)
    module_status_names: dict[str, str] = field(default_factory=dict)

    @property
    def schema_version(self) -> int:
        return self.SCHEMA_VERSION

    @property
    def total_override_count(self) -> int:
        return sum(
            len(self._get_section(section))
            for section in HeatmiDictionarySection
        )

    @property
    def is_empty(self) -> bool:
        return self.total_override_count == 0

    def touch(self) -> None:
        self.updated_at = utc_now()

    @staticmethod
    def _validate_integer(value: int, minimum: int, maximum: int) -> None:
        if type(value) is not int or not minimum <= value <= maximum:
            raise HeatmiDictionaryOverrideError(
                f"Invalid identifier: {value}."
            )

    @classmethod
    def group_key(cls, group_id: int) -> str:
        cls._validate_integer(group_id, 0, 0xFFFF)
        return f"{group_id:04X}"

    @classmethod
    def parameter_key(cls, parameter_id: int) -> str:
        cls._validate_integer(parameter_id, 0, 0xFFFF)
        return f"{parameter_id:04X}"

    @classmethod
    def configuration_enum_key(cls, dictionary_id: int, index: int) -> str:
        cls._validate_integer(dictionary_id, 0, 0xFF)
        cls._validate_integer(index, 0, 0xFFFF)

        return f"{dictionary_id:02X}:{index}"

    @classmethod
    def system_status_key(cls, index: int, parameter_format: int) -> str:
        cls._validate_integer(index, 1, 0xFFFF)
        cls._validate_integer(parameter_format, 0, 0xFFFF)

        return f"{index}:{parameter_format:04X}"

    @classmethod
    def system_enum_key(cls, item_id: int) -> str:
        cls._validate_integer(item_id, 0, 0xFFFF)
        return f"{item_id:04X}"

    @classmethod
    def module_status_key(cls, parameter_id: int) -> str:
        cls._validate_integer(parameter_id, 0, 0xFFFF)
        return f"{parameter_id:04X}"

    def _get_section(
        self,
        section: HeatmiDictionarySection,
    ) -> dict[str, str]:

        try:
            section = HeatmiDictionarySection(section)

        except (ValueError, TypeError) as error:
            raise HeatmiDictionaryOverrideError(
                f"Unknown dictionary section: {section}."
            ) from error

        return getattr(self, section.value)

    @classmethod
    def _validate_key(
        cls,
        section: HeatmiDictionarySection,
        key: str,
    ) -> None:

        if not isinstance(key, str):
            raise HeatmiDictionaryOverrideError(
                "Override key must be a string."
            )

        try:
            section = HeatmiDictionarySection(section)

            if section == HeatmiDictionarySection.CONFIGURATION_ENUMS:

                dictionary_id, index = key.split(":")

                expected = cls.configuration_enum_key(
                    int(dictionary_id, 16), int(index)
                )

            elif section == HeatmiDictionarySection.SYSTEM_STATUS_NAMES:

                index, parameter_format = key.split(":")

                expected = cls.system_status_key(
                    int(index), int(parameter_format, 16)
                )

            else:

                expected = cls.parameter_key(int(key, 16))

        except (ValueError, TypeError) as error:
            raise HeatmiDictionaryOverrideError(
                f"Invalid override key: {key}."
            ) from error

        if key != expected:
            raise HeatmiDictionaryOverrideError(
                f"Invalid override key format: {key}."
            )

    def get_override(
        self,
        section: HeatmiDictionarySection,
        key: str,
    ) -> str | None:

        self._validate_key(section, key)

        return self._get_section(section).get(key)

    def has_override(
        self,
        section: HeatmiDictionarySection,
        key: str,
    ) -> bool:

        return self.get_override(section, key) is not None

    def set_override(
        self,
        section: HeatmiDictionarySection,
        key: str,
        name: str | None,
    ) -> None:
        """Set a custom name or remove it when empty."""

        self._validate_key(section, key)

        if name is not None and not isinstance(name, str):
            raise HeatmiDictionaryOverrideError(
                "Override name must be a string."
            )

        normalized = name.strip() if name is not None else ""

        if not normalized:
            self.remove_override(section, key)
            return

        overrides = self._get_section(section)

        if overrides.get(key) == normalized:
            return

        overrides[key] = normalized

        self.touch()

    def remove_override(
        self,
        section: HeatmiDictionarySection,
        key: str,
    ) -> bool:

        self._validate_key(section, key)

        overrides = self._get_section(section)

        if key not in overrides:
            return False

        del overrides[key]

        self.touch()

        return True

    def clear_section(
        self,
        section: HeatmiDictionarySection,
    ) -> None:

        overrides = self._get_section(section)

        if overrides:
            overrides.clear()
            self.touch()

    def clear(self) -> None:
        """Remove all custom names."""

        if self.is_empty:
            return

        for section in HeatmiDictionarySection:
            self._get_section(section).clear()

        self.touch()

    def section_count(
        self,
        section: HeatmiDictionarySection,
    ) -> int:

        return len(self._get_section(section))

    def get_section(
        self,
        section: HeatmiDictionarySection,
    ) -> dict[str, str]:
        """Return an independent copy of a section."""

        return dict(self._get_section(section))

    def matches_device(self, device_id: str) -> bool:
        return bool(device_id) and self.device_id == device_id

    def validate(self) -> None:
        """Validate all stored overrides."""

        if not isinstance(self.device_id, str):
            raise HeatmiDictionaryOverrideError(
                "Invalid device ID."
            )

        for section in HeatmiDictionarySection:

            overrides = self._get_section(section)

            if not isinstance(overrides, dict):
                raise HeatmiDictionaryOverrideError(
                    f"Invalid section: {section.value}."
                )

            for key, name in overrides.items():

                self._validate_key(section, key)

                if (
                    not isinstance(name, str)
                    or not name.strip()
                    or name != name.strip()
                ):
                    raise HeatmiDictionaryOverrideError(
                        f"Invalid override name for {key}."
                    )

        for timestamp in (self.created_at, self.updated_at):

            if (
                not isinstance(timestamp, datetime)
                or timestamp.utcoffset() is None
            ):
                raise HeatmiDictionaryOverrideError(
                    "Invalid override timestamp."
                )

    def to_dict(self) -> dict[str, Any]:
        """Serialize overrides to a JSON-compatible dictionary."""

        self.validate()

        return {
            "schema_version": self.schema_version,
            "device_id": self.device_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),

            "overrides": {
                section.value: self.get_section(section)
                for section in HeatmiDictionarySection
            },
        }

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
    ) -> "HeatmiDictionaryOverrides":

        if not isinstance(data, dict):
            raise HeatmiDictionaryOverrideError(
                "Override root must be an object."
            )

        version = data.get("schema_version")

        if type(version) is not int or version != cls.SCHEMA_VERSION:
            raise HeatmiDictionaryVersionError(
                f"Unsupported override schema version: {version}."
            )

        try:

            result = cls(
                device_id=data["device_id"],
                created_at=parse_datetime(data["created_at"]),
                updated_at=parse_datetime(data["updated_at"]),
            )

            overrides = data["overrides"]

            if not isinstance(overrides, dict):
                raise HeatmiDictionaryOverrideError(
                    "Invalid overrides object."
                )

            for section_name, values in overrides.items():

                section = HeatmiDictionarySection(section_name)

                if not isinstance(values, dict):
                    raise HeatmiDictionaryOverrideError(
                        f"Invalid section: {section_name}."
                    )

                setattr(result, section.value, dict(values))

            result.validate()

            return result

        except HeatmiDictionaryOverrideError:
            raise

        except (KeyError, ValueError, TypeError, AttributeError) as error:
            raise HeatmiDictionaryOverrideError(
                f"Invalid override data: {error}"
            ) from error

    def to_json(self, indent: int = 2) -> str:

        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            indent=indent,
        )

    @classmethod
    def from_json(cls, value: str) -> "HeatmiDictionaryOverrides":

        try:
            data = json.loads(value)

        except (json.JSONDecodeError, TypeError) as error:
            raise HeatmiDictionaryOverrideError(
                f"Invalid override JSON: {error}"
            ) from error

        return cls.from_dict(data)

    def clone(self) -> "HeatmiDictionaryOverrides":

        return self.from_dict(self.to_dict())