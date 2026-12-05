"""Combined Heatmi dictionary and serialization."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ClassVar

from .decoders.configuration import (
    HeatmiConfigurationDictionary,
    HeatPumpConfiguration,
    HeatPumpConfigurationParameter,
    HeatPumpEnumItem,
    HeatPumpParameterGroup,
)
from .decoders.system_status import (
    HeatmiSystemStatusDefinition,
    HeatmiSystemStatusDictionary,
    HeatPumpStatusParameter,
)
from .decoders.module_status import HeatmiModuleStatusDictionary


class HeatmiDictionaryError(ValueError):
    """Invalid Heatmi dictionary."""


class HeatmiDictionaryVersionError(HeatmiDictionaryError):
    """Unsupported Heatmi dictionary schema version."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_datetime(value: str) -> datetime:
    result = datetime.fromisoformat(value)

    if result.tzinfo is None:
        raise HeatmiDictionaryError("Dictionary timestamp has no timezone.")

    return result.astimezone(timezone.utc)


@dataclass(slots=True)
class HeatmiDictionary:
    """Combined original definitions received from the heat pump."""

    SCHEMA_VERSION: ClassVar[int] = 1

    device_id: str = ""
    model_id: str = ""
    firmware_version: str = ""
    language: str = ""

    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    configuration: HeatmiConfigurationDictionary = field(
        default_factory=HeatmiConfigurationDictionary
    )

    system_status: HeatmiSystemStatusDictionary = field(
        default_factory=lambda: HeatmiSystemStatusDictionary(
            definitions=(),
            enums={},
        )
    )

    module_status: HeatmiModuleStatusDictionary = field(
        default_factory=lambda: HeatmiModuleStatusDictionary(
            definitions={},
        )
    )

    energy_statistics_names: dict[int, str] = field(default_factory=dict)
    error_descriptions: dict[int, str] = field(default_factory=dict)

    completed_sections: set[str] = field(default_factory=set)

    @property
    def schema_version(self) -> int:
        return self.SCHEMA_VERSION

    @property
    def group_count(self) -> int:
        return len(self.configuration.configuration.groups)

    @property
    def enum_dictionary_count(self) -> int:
        return len(self.configuration.configuration.enum_dictionaries)

    @property
    def enum_item_count(self) -> int:
        return self.configuration.configuration.enum_item_count

    @property
    def parameter_count(self) -> int:
        return sum(
            len(parameters)
            for parameters in self.configuration.parameter_groups.values()
        )

    @property
    def system_status_count(self) -> int:
        return len(self.system_status.definitions)

    @property
    def system_status_enum_count(self) -> int:
        return len(self.system_status.enums)

    @property
    def module_status_count(self) -> int:
        return len(self.module_status.definitions)

    @property
    def total_definition_count(self) -> int:
        return (
            self.group_count
            + self.enum_item_count
            + self.parameter_count
            + self.system_status_count
            + self.system_status_enum_count
            + self.module_status_count
        )

    def touch(self) -> None:
        """Update dictionary modification time."""

        self.updated_at = utc_now()

    def is_section_complete(self, section: str) -> bool:
        return section in self.completed_sections

    def mark_section_complete(self, section: str) -> None:
        self.completed_sections.add(section)
        self.touch()

    def invalidate_section(self, section: str) -> None:
        self.completed_sections.discard(section)
        self.touch()

    @staticmethod
    def parameter_group_section(group_index: int) -> str:
        return f"parameter_group_{group_index}"

    @property
    def has_configuration_definitions(self) -> bool:
        return (
            self.configuration.is_complete
            and self.is_section_complete("group_names")
            and self.is_section_complete("enum_dictionaries")
        )

    @property
    def has_system_status_definitions(self) -> bool:
        return (
            self.system_status.is_complete
            and self.is_section_complete("system_status_names")
            and self.is_section_complete("system_status_enums")
        )

    @property
    def has_module_status_definitions(self) -> bool:
        return (
            self.module_status.is_complete
            and self.is_section_complete("module_status_names")
        )

    def has_parameter_group(self, group_index: int) -> bool:
        return (
            self.is_section_complete(
                self.parameter_group_section(group_index)
            )
            and self.configuration.has_parameter_group(group_index)
            and bool(
                self.configuration.parameter_groups.get(group_index)
            )
        )

    @property
    def has_all_parameter_groups(self) -> bool:
        if not self.has_configuration_definitions:
            return False

        return all(
            self.has_parameter_group(group.index)
            for group in self.configuration.configuration.groups
        )

    @property
    def is_complete(self) -> bool:
        """Return whether all currently supported dictionaries exist."""

        return (
            self.has_configuration_definitions
            and self.has_all_parameter_groups
            and self.has_system_status_definitions
            and self.has_module_status_definitions
        )

    def update_configuration_definitions(
        self,
        configuration: HeatPumpConfiguration,
    ) -> None:
        """Store configuration groups and ENUM dictionaries."""

        if not configuration.is_loaded:
            raise HeatmiDictionaryError(
                "Configuration definitions are incomplete."
            )

        groups = sorted(
            configuration.groups,
            key=lambda group: group.index,
        )

        if [group.index for group in groups] != list(range(len(groups))):
            raise HeatmiDictionaryError(
                "Invalid configuration group indexes."
            )

        if len({group.id for group in groups}) != len(groups):
            raise HeatmiDictionaryError(
                "Duplicate configuration group IDs."
            )

        enum_dictionaries: dict[int, list[HeatPumpEnumItem]] = {}

        for dictionary_id, items in configuration.enum_dictionaries.items():
            ordered = sorted(items, key=lambda item: item.index)

            if not ordered:
                raise HeatmiDictionaryError(
                    f"Empty ENUM dictionary: {dictionary_id}."
                )

            if any(item.dictionary_id != dictionary_id for item in ordered):
                raise HeatmiDictionaryError(
                    "Invalid ENUM dictionary ID."
                )

            if [item.index for item in ordered] != list(range(len(ordered))):
                raise HeatmiDictionaryError(
                    "Invalid ENUM item indexes."
                )

            if len({item.id for item in ordered}) != len(ordered):
                raise HeatmiDictionaryError(
                    "Duplicate ENUM item IDs."
                )

            enum_dictionaries[dictionary_id] = ordered

        previous_groups = {
            group.index: group.id
            for group in self.configuration.configuration.groups
        }

        new_groups = {
            group.index: group.id
            for group in groups
        }

        # Invalidate cached parameters when the group identity changes.
        for group_index in tuple(self.configuration.parameter_groups):
            if (
                group_index not in new_groups
                or previous_groups.get(group_index) != new_groups[group_index]
            ):
                self.invalidate_parameter_group(group_index)

        self.configuration.configuration = HeatPumpConfiguration(
            groups=list(groups),
            enum_dictionaries=enum_dictionaries,
            read_time=configuration.read_time,
        )

        self.mark_section_complete("group_names")
        self.mark_section_complete("enum_dictionaries")

    def update_parameter_group(
        self,
        group_index: int,
        parameters: Iterable[HeatPumpConfigurationParameter],
    ) -> None:
        """Store parameter definitions without current values."""

        if not self.has_configuration_definitions:
            raise HeatmiDictionaryError(
                "Configuration definitions must be loaded first."
            )

        valid_group_indexes = {
            group.index
            for group in self.configuration.configuration.groups
        }

        if group_index not in valid_group_indexes:
            raise HeatmiDictionaryError(
                f"Unknown configuration group: {group_index}."
            )

        parameters = tuple(parameters)

        if not parameters:
            raise HeatmiDictionaryError(
                f"Empty configuration group: {group_index}."
            )

        self.configuration.store_parameter_group(
            group_index, parameters
        )

        self.mark_section_complete(
            self.parameter_group_section(group_index)
        )

    def invalidate_parameter_group(self, group_index: int) -> None:
        self.configuration.remove_parameter_group(group_index)

        self.invalidate_section(
            self.parameter_group_section(group_index)
        )

    def update_system_status_definitions(
        self,
        parameters: Iterable[HeatPumpStatusParameter],
        enums: dict[int, str],
    ) -> None:
        """Store system status definitions and ENUM names."""

        dictionary = HeatmiSystemStatusDictionary.from_parameters(
            parameters, enums
        )

        if not dictionary.is_complete:
            raise HeatmiDictionaryError(
                "System status definitions are incomplete."
            )

        if (
            any(item.format == 0xFFFE for item in dictionary.definitions)
            and not dictionary.enums
        ):
            raise HeatmiDictionaryError(
                "System status ENUM dictionary is missing."
            )

        self.system_status = dictionary

        self.mark_section_complete("system_status_names")
        self.mark_section_complete("system_status_enums")

    def update_module_status_definitions(
        self,
        definitions: dict[int, str],
    ) -> None:
        """Store module status parameter names."""

        dictionary = HeatmiModuleStatusDictionary(
            definitions=definitions
        )

        if not dictionary.is_complete:
            raise HeatmiDictionaryError(
                "Module status definitions are incomplete."
            )

        self.module_status = dictionary

        self.mark_section_complete("module_status_names")

    def matches_device(
        self,
        device_id: str,
        model_id: str = "",
        firmware_version: str = "",
    ) -> bool:
        """Check whether the dictionary belongs to the expected device."""

        if not device_id or self.device_id != device_id:
            return False

        if model_id and self.model_id != model_id:
            return False

        if firmware_version and self.firmware_version != firmware_version:
            return False

        return True

    def to_dict(self) -> dict[str, Any]:
        """Serialize original definitions to a JSON-compatible dictionary."""

        configuration = self.configuration.configuration

        return {
            "schema_version": self.schema_version,
            "device_id": self.device_id,
            "model_id": self.model_id,
            "firmware_version": self.firmware_version,
            "language": self.language,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),

            "configuration": {
                "read_time": configuration.read_time.isoformat(),

                "groups": [
                    {
                        "index": group.index,
                        "id": group.id,
                        "name": group.name,
                        "flags": group.flags,
                    }
                    for group in configuration.groups
                ],

                "enum_dictionaries": {
                    str(dictionary_id): [
                        {
                            "id": item.id,
                            "index": item.index,
                            "name": item.name,
                        }
                        for item in items
                    ]
                    for dictionary_id, items
                    in configuration.enum_dictionaries.items()
                },

                "parameter_groups": {
                    str(group_index): [
                        {
                            "index": parameter.index,
                            "id": parameter.id,
                            "name": parameter.name,
                        }
                        for parameter in parameters
                    ]
                    for group_index, parameters
                    in self.configuration.parameter_groups.items()
                },
            },

            "system_status": {
                "definitions": [
                    {
                        "index": definition.index,
                        "name": definition.name,
                        "format": definition.format,
                    }
                    for definition in self.system_status.definitions
                ],

                "enums": {
                    str(item_id): name
                    for item_id, name in self.system_status.enums.items()
                },
            },

            "module_status": {
                "definitions": {
                    str(parameter_id): name
                    for parameter_id, name
                    in self.module_status.definitions.items()
                },
            },

            "energy_statistics_names": {
                str(parameter_id): name
                for parameter_id, name
                in self.energy_statistics_names.items()
            },

            "error_descriptions": {
                str(error_id): name
                for error_id, name
                in self.error_descriptions.items()
            },

            "completed_sections": sorted(self.completed_sections),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HeatmiDictionary":
        """Deserialize and validate a dictionary."""

        if not isinstance(data, dict):
            raise HeatmiDictionaryError(
                "Dictionary root must be an object."
            )

        version = data.get("schema_version")

        if type(version) is not int or version != cls.SCHEMA_VERSION:
            raise HeatmiDictionaryVersionError(
                f"Unsupported dictionary schema version: {version}."
            )

        try:
            return cls._from_dict(data)

        except HeatmiDictionaryError:
            raise

        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise HeatmiDictionaryError(
                f"Invalid dictionary data: {error}"
            ) from error

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> "HeatmiDictionary":
        result = cls(
            device_id=data["device_id"],
            model_id=data["model_id"],
            firmware_version=data["firmware_version"],
            language=data["language"],
        )

        for value in (
            result.device_id,
            result.model_id,
            result.firmware_version,
            result.language,
        ):
            if not isinstance(value, str):
                raise HeatmiDictionaryError(
                    "Invalid dictionary metadata."
                )

        configuration_data = data["configuration"]

        groups = [
            HeatPumpParameterGroup(
                index=item["index"],
                id=item["id"],
                name=item["name"],
                flags=item["flags"],
            )
            for item in configuration_data["groups"]
        ]

        enum_dictionaries = {
            int(dictionary_id): [
                HeatPumpEnumItem(
                    id=item["id"],
                    dictionary_id=int(dictionary_id),
                    index=item["index"],
                    name=item["name"],
                )
                for item in items
            ]
            for dictionary_id, items
            in configuration_data["enum_dictionaries"].items()
        }

        configuration = HeatPumpConfiguration(
            groups=groups,
            enum_dictionaries=enum_dictionaries,
            read_time=parse_datetime(
                configuration_data["read_time"]
            ),
        )

        if configuration.is_loaded:
            result.update_configuration_definitions(configuration)

        elif groups or enum_dictionaries:
            raise HeatmiDictionaryError(
                "Incomplete global configuration definitions."
            )

        else:
            result.configuration.configuration = configuration

        for group_index, items in configuration_data["parameter_groups"].items():
            group_index = int(group_index)

            parameters = [
                HeatPumpConfigurationParameter(
                    group_index=group_index,
                    index=item["index"],
                    id=item["id"],
                    name=item["name"],
                )
                for item in items
            ]

            result.update_parameter_group(group_index, parameters)

        system_data = data["system_status"]

        result.system_status = HeatmiSystemStatusDictionary(
            definitions=tuple(
                HeatmiSystemStatusDefinition(
                    index=item["index"],
                    name=item["name"],
                    format=item["format"],
                )
                for item in system_data["definitions"]
            ),

            enums={
                int(item_id): name
                for item_id, name in system_data["enums"].items()
            },
        )

        result.module_status = HeatmiModuleStatusDictionary(
            definitions={
                int(parameter_id): name
                for parameter_id, name
                in data["module_status"]["definitions"].items()
            }
        )

        result.energy_statistics_names = {
            int(parameter_id): name
            for parameter_id, name
            in data.get("energy_statistics_names", {}).items()
        }

        result.error_descriptions = {
            int(error_id): name
            for error_id, name
            in data.get("error_descriptions", {}).items()
        }

        sections = data["completed_sections"]

        if (
            not isinstance(sections, list)
            or any(not isinstance(section, str) for section in sections)
        ):
            raise HeatmiDictionaryError(
                "Invalid completed sections."
            )

        result.completed_sections = set(sections)

        result.created_at = parse_datetime(data["created_at"])
        result.updated_at = parse_datetime(data["updated_at"])

        result.validate()

        return result

    @staticmethod
    def _validate_uint16(value: int) -> None:
        if type(value) is not int or not 0 <= value <= 0xFFFF:
            raise HeatmiDictionaryError(
                f"Invalid unsigned 16-bit value: {value}."
            )

    @staticmethod
    def _validate_name(name: str) -> None:
        if not isinstance(name, str) or not name.strip():
            raise HeatmiDictionaryError(
                "Invalid dictionary definition name."
            )

    def validate(self) -> None:
        """Validate dictionary structure and completion markers."""

        configuration = self.configuration.configuration

        for group in configuration.groups:
            self._validate_uint16(group.id)
            self._validate_uint16(group.flags)
            self._validate_name(group.name)

        for dictionary_id, items in configuration.enum_dictionaries.items():
            if not 0 <= dictionary_id <= 0xFF:
                raise HeatmiDictionaryError(
                    "Invalid ENUM dictionary ID."
                )

            for item in items:
                self._validate_uint16(item.id)
                self._validate_name(item.name)

        for parameters in self.configuration.parameter_groups.values():
            for parameter in parameters:
                self._validate_uint16(parameter.id)
                self._validate_name(parameter.name)

        if self.system_status.definitions and not self.system_status.is_complete:
            raise HeatmiDictionaryError(
                "Invalid system status definition indexes."
            )

        for definition in self.system_status.definitions:
            self._validate_uint16(definition.format)
            self._validate_name(definition.name)

        for definitions in (
            self.system_status.enums,
            self.module_status.definitions,
            self.energy_statistics_names,
            self.error_descriptions,
        ):
            for item_id, name in definitions.items():
                self._validate_uint16(item_id)
                self._validate_name(name)

        if (
            self.is_section_complete("group_names")
            and not configuration.groups
        ):
            raise HeatmiDictionaryError(
                "Completed group names section is empty."
            )

        if (
            self.is_section_complete("enum_dictionaries")
            and not configuration.enum_dictionaries
        ):
            raise HeatmiDictionaryError(
                "Completed ENUM dictionaries section is empty."
            )

        if (
            self.is_section_complete("system_status_names")
            and not self.system_status.is_complete
        ):
            raise HeatmiDictionaryError(
                "Completed system status section is incomplete."
            )

        if (
            self.is_section_complete("system_status_enums")
            and any(
                item.format == 0xFFFE
                for item in self.system_status.definitions
            )
            and not self.system_status.enums
        ):
            raise HeatmiDictionaryError(
                "Completed system status ENUM section is empty."
            )

        if (
            self.is_section_complete("module_status_names")
            and not self.module_status.is_complete
        ):
            raise HeatmiDictionaryError(
                "Completed module status section is empty."
            )

        for section in self.completed_sections:
            if section.startswith("parameter_group_"):
                group_index = int(
                    section.removeprefix("parameter_group_")
                )

                if not self.has_parameter_group(group_index):
                    raise HeatmiDictionaryError(
                        f"Completed parameter group is missing: {group_index}."
                    )

    def to_json(self, indent: int = 2) -> str:
        """Serialize dictionary to JSON."""

        self.validate()

        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            indent=indent,
        )

    @classmethod
    def from_json(cls, value: str) -> "HeatmiDictionary":
        """Deserialize dictionary from JSON."""

        try:
            data = json.loads(value)

        except (json.JSONDecodeError, TypeError) as error:
            raise HeatmiDictionaryError(
                f"Invalid dictionary JSON: {error}"
            ) from error

        return cls.from_dict(data)

    def clone(self) -> "HeatmiDictionary":
        """Create an independent copy of the dictionary."""

        return self.from_dict(self.to_dict())