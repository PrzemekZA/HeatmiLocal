"""Resolve original and user-defined Heatmi dictionary names."""

from dataclasses import dataclass

from .dictionary import HeatmiDictionary
from .dictionary_overrides import (
    HeatmiDictionaryOverrides,
    HeatmiDictionarySection,
)


@dataclass(frozen=True, slots=True)
class HeatmiResolvedName:
    """Resolved dictionary name."""

    section: HeatmiDictionarySection
    key: str
    original_name: str
    custom_name: str | None = None

    @property
    def display_name(self) -> str:
        return self.custom_name or self.original_name

    @property
    def has_override(self) -> bool:
        return self.custom_name is not None


class HeatmiDictionaryResolver:
    """Resolve names without modifying dictionary data."""

    def __init__(
        self,
        dictionary: HeatmiDictionary,
        overrides: HeatmiDictionaryOverrides,
    ) -> None:

        self._validate_devices(dictionary, overrides)

        self._dictionary = dictionary
        self._overrides = overrides

    @staticmethod
    def _validate_devices(
        dictionary: HeatmiDictionary,
        overrides: HeatmiDictionaryOverrides,
    ) -> None:

        if dictionary.device_id != overrides.device_id:
            raise ValueError(
                "Dictionary and overrides belong to different devices."
            )

    @property
    def dictionary(self) -> HeatmiDictionary:
        return self._dictionary

    @property
    def overrides(self) -> HeatmiDictionaryOverrides:
        return self._overrides

    def replace_dictionary(
        self,
        dictionary: HeatmiDictionary,
    ) -> None:

        self._validate_devices(dictionary, self._overrides)

        self._dictionary = dictionary

    def replace_overrides(
        self,
        overrides: HeatmiDictionaryOverrides,
    ) -> None:

        self._validate_devices(self._dictionary, overrides)

        self._overrides = overrides

    def _resolve(
        self,
        section: HeatmiDictionarySection,
        key: str,
        original_name: str,
    ) -> HeatmiResolvedName:

        custom_name = self._overrides.get_override(section, key)

        return HeatmiResolvedName(
            section=section,
            key=key,
            original_name=original_name,
            custom_name=custom_name,
        )

    def resolve_group(
        self,
        group_id: int,
    ) -> HeatmiResolvedName | None:

        key = self._overrides.group_key(group_id)

        for group in self._dictionary.configuration.configuration.groups:

            if group.id == group_id:

                return self._resolve(
                    HeatmiDictionarySection.GROUP_NAMES,
                    key,
                    group.name,
                )

        return None

    def resolve_parameter(
        self,
        parameter_id: int,
    ) -> HeatmiResolvedName | None:

        key = self._overrides.parameter_key(parameter_id)

        for parameters in self._dictionary.configuration.parameter_groups.values():

            for parameter in parameters:

                if parameter.id == parameter_id:

                    return self._resolve(
                        HeatmiDictionarySection.PARAMETER_NAMES,
                        key,
                        parameter.name,
                    )

        return None

    def resolve_configuration_enum(
        self,
        dictionary_id: int,
        index: int,
    ) -> HeatmiResolvedName | None:

        key = self._overrides.configuration_enum_key(dictionary_id, index)

        items = self._dictionary.configuration.configuration.enum_dictionaries.get(
            dictionary_id, []
        )

        for item in items:

            if item.index == index:

                return self._resolve(
                    HeatmiDictionarySection.CONFIGURATION_ENUMS,
                    key,
                    item.name,
                )

        return None

    def resolve_system_status(
        self,
        index: int,
        parameter_format: int,
    ) -> HeatmiResolvedName | None:

        key = self._overrides.system_status_key(index, parameter_format)

        for definition in self._dictionary.system_status.definitions:

            if (
                definition.index == index
                and definition.format == parameter_format
            ):

                return self._resolve(
                    HeatmiDictionarySection.SYSTEM_STATUS_NAMES,
                    key,
                    definition.name,
                )

        return None

    def resolve_system_enum(
        self,
        item_id: int,
    ) -> HeatmiResolvedName | None:

        key = self._overrides.system_enum_key(item_id)

        original_name = self._dictionary.system_status.enums.get(item_id)

        if original_name is None:
            return None

        return self._resolve(
            HeatmiDictionarySection.SYSTEM_STATUS_ENUMS,
            key,
            original_name,
        )

    def resolve_module_status(
        self,
        parameter_id: int,
    ) -> HeatmiResolvedName | None:

        key = self._overrides.module_status_key(parameter_id)

        original_name = self._dictionary.module_status.definitions.get(
            parameter_id
        )

        if original_name is None:
            return None

        return self._resolve(
            HeatmiDictionarySection.MODULE_STATUS_NAMES,
            key,
            original_name,
        )

    def get_group_name(
        self,
        group_id: int,
        fallback: str | None = None,
    ) -> str | None:

        result = self.resolve_group(group_id)

        return result.display_name if result else fallback

    def get_parameter_name(
        self,
        parameter_id: int,
        fallback: str | None = None,
    ) -> str | None:

        result = self.resolve_parameter(parameter_id)

        return result.display_name if result else fallback

    def get_configuration_enum_name(
        self,
        dictionary_id: int,
        index: int,
        fallback: str | None = None,
    ) -> str | None:

        result = self.resolve_configuration_enum(dictionary_id, index)

        return result.display_name if result else fallback

    def get_system_status_name(
        self,
        index: int,
        parameter_format: int,
        fallback: str | None = None,
    ) -> str | None:

        result = self.resolve_system_status(index, parameter_format)

        return result.display_name if result else fallback

    def get_system_enum_name(
        self,
        item_id: int,
        fallback: str | None = None,
    ) -> str | None:

        result = self.resolve_system_enum(item_id)

        return result.display_name if result else fallback

    def get_module_status_name(
        self,
        parameter_id: int,
        fallback: str | None = None,
    ) -> str | None:

        result = self.resolve_module_status(parameter_id)

        return result.display_name if result else fallback

    def get_entries(
        self,
        section: HeatmiDictionarySection,
    ) -> list[HeatmiResolvedName]:
        """Return all original definitions in the selected section."""

        section = HeatmiDictionarySection(section)

        result: list[HeatmiResolvedName] = []

        configuration = self._dictionary.configuration.configuration

        if section == HeatmiDictionarySection.GROUP_NAMES:

            for group in configuration.groups:

                result.append(
                    self._resolve(
                        section,
                        self._overrides.group_key(group.id),
                        group.name,
                    )
                )

        elif section == HeatmiDictionarySection.PARAMETER_NAMES:

            for group_index in sorted(self._dictionary.configuration.parameter_groups):

                parameters = self._dictionary.configuration.parameter_groups[group_index]

                for parameter in parameters:

                    result.append(
                        self._resolve(
                            section,
                            self._overrides.parameter_key(parameter.id),
                            parameter.name,
                        )
                    )

        elif section == HeatmiDictionarySection.CONFIGURATION_ENUMS:

            for dictionary_id in sorted(configuration.enum_dictionaries):

                for item in configuration.enum_dictionaries[dictionary_id]:

                    result.append(
                        self._resolve(
                            section,
                            self._overrides.configuration_enum_key(dictionary_id, item.index),
                            item.name,
                        )
                    )

        elif section == HeatmiDictionarySection.SYSTEM_STATUS_NAMES:

            for definition in self._dictionary.system_status.definitions:

                result.append(
                    self._resolve(
                        section,
                        self._overrides.system_status_key(definition.index, definition.format),
                        definition.name,
                    )
                )

        elif section == HeatmiDictionarySection.SYSTEM_STATUS_ENUMS:

            for item_id, name in sorted(self._dictionary.system_status.enums.items()):

                result.append(
                    self._resolve(
                        section,
                        self._overrides.system_enum_key(item_id),
                        name,
                    )
                )

        elif section == HeatmiDictionarySection.MODULE_STATUS_NAMES:

            for parameter_id, name in sorted(self._dictionary.module_status.definitions.items()):

                result.append(
                    self._resolve(
                        section,
                        self._overrides.module_status_key(parameter_id),
                        name,
                    )
                )

        return result

    def get_all_entries(
        self,
    ) -> dict[HeatmiDictionarySection, list[HeatmiResolvedName]]:

        return {
            section: self.get_entries(section)
            for section in HeatmiDictionarySection
        }

    def get_orphaned_overrides(
        self,
        section: HeatmiDictionarySection,
    ) -> dict[str, str]:
        """Return custom names without corresponding original definitions."""

        existing_keys = {
            entry.key
            for entry in self.get_entries(section)
        }

        return {
            key: name
            for key, name in self._overrides.get_section(section).items()
            if key not in existing_keys
        }

    @property
    def active_override_count(self) -> int:

        return sum(
            entry.has_override
            for section in HeatmiDictionarySection
            for entry in self.get_entries(section)
        )

    @property
    def orphaned_override_count(self) -> int:

        return sum(
            len(self.get_orphaned_overrides(section))
            for section in HeatmiDictionarySection
        )