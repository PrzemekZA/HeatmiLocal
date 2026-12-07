"""Runtime state of a Heatmi heat pump."""

import logging

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
from types import MappingProxyType
from typing import Generic, TypeVar

from .decoders.basic import (
    HeatPumpBasicState,
    HeatPumpDhwState,
    HeatPumpZoneState,
    get_allowed_heating_curves,
)
from .decoders.configuration import (
    HeatPumpConfigurationParameter,
    HeatPumpParameterGroup,
)
from .decoders.system_status import HeatPumpStatusParameter
from .decoders.module_status import HeatPumpModuleStatusParameter
from .dictionary_resolver import HeatmiDictionaryResolver


_LOGGER = logging.getLogger(__name__)

T = TypeVar("T")

StateCallback = Callable[[frozenset[str]], None]


class HeatmiConnectionStatus(StrEnum):
    """Current connection status."""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    SYNCHRONIZING = "synchronizing"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    AUTHENTICATION_FAILED = "authentication_failed"
    UNSUPPORTED_DEVICE = "unsupported_device"


@dataclass(frozen=True, slots=True)
class HeatmiStateSection(Generic[T]):
    """Data and availability of an individual state section."""

    data: T | None = None
    available: bool = False
    last_updated: datetime | None = None
    last_error: str | None = None
    session_id: int = 0

    @property
    def has_data(self) -> bool:
        return self.data is not None

    @property
    def is_stale(self) -> bool:
        return self.has_data and not self.available


@dataclass(frozen=True, slots=True)
class HeatmiParameterGroupInfo:
    """Configuration group information."""

    index: int
    id: int | None
    original_name: str | None
    custom_name: str | None
    flags: int | None
    state: HeatmiStateSection[
        tuple[HeatPumpConfigurationParameter, ...]
    ]

    @property
    def number(self) -> int:
        return self.index + 1

    @property
    def display_name(self) -> str:
        return (
            self.custom_name
            or self.original_name
            or f"Group {self.number:02d}"
        )

    @property
    def is_visible(self) -> bool:
        return (
            self.flags is not None
            and not bool(self.flags & 0x1000)
        )

    @property
    def available(self) -> bool:
        return self.state.available

    @property
    def last_updated(self) -> datetime | None:
        return self.state.last_updated

    @property
    def last_error(self) -> str | None:
        return self.state.last_error

    @property
    def parameters(
        self,
    ) -> tuple[HeatPumpConfigurationParameter, ...]:
        return self.state.data or ()

    @property
    def parameter_count(self) -> int:
        return len(self.parameters)

    @property
    def visible_parameters(
        self,
    ) -> tuple[HeatPumpConfigurationParameter, ...]:

        if not self.is_visible:
            return ()

        return tuple(
            parameter
            for parameter in self.parameters
            if parameter.is_visible
        )

    @property
    def visible_parameter_count(self) -> int:
        return len(self.visible_parameters)


class HeatmiState:
    """Central runtime state of a Heatmi heat pump.

    All operations must be performed in the same asyncio event loop.
    This class does not perform network communication.
    """

    SECTION_CONNECTION = "connection"
    SECTION_ZONE1 = "zone1"
    SECTION_ZONE2 = "zone2"
    SECTION_DHW = "dhw"
    SECTION_SYSTEM_STATUS = "system_status"
    SECTION_MODULE_STATUS = "module_status"
    SECTION_DICTIONARY = "dictionary"

    PARAMETER_GROUP_PREFIX = "parameter_group:"

    ZONE1_HEATING_CURVE_ID = 0x01B5
    ZONE2_HEATING_CURVE_ID = 0x01B7

    def __init__(
        self,
        resolver: HeatmiDictionaryResolver | None = None,
    ) -> None:

        self._resolver = resolver

        self._connection_status = (
            HeatmiConnectionStatus.DISCONNECTED
        )

        self._session_id = 0

        self._connected_at: datetime | None = None
        self._disconnected_at: datetime | None = None
        self._last_connection_error: str | None = None

        self._zone1 = HeatmiStateSection[HeatPumpZoneState]()
        self._zone2 = HeatmiStateSection[HeatPumpZoneState]()
        self._dhw = HeatmiStateSection[HeatPumpDhwState]()

        self._system_status = HeatmiStateSection[
            tuple[HeatPumpStatusParameter, ...]
        ]()

        self._module_status = HeatmiStateSection[
            tuple[HeatPumpModuleStatusParameter, ...]
        ]()

        self._parameter_groups: dict[
            int,
            HeatmiStateSection[
                tuple[HeatPumpConfigurationParameter, ...]
            ],
        ] = {}

        self._group_identities = self._get_group_identities()

        self._callbacks: list[StateCallback] = []

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _validate_group_index(group_index: int) -> None:

        if type(group_index) is not int:
            raise ValueError("Invalid parameter group index.")

        if not 0 <= group_index <= 255:
            raise ValueError("Invalid parameter group index.")

    @staticmethod
    def _validate_zone_number(zone_number: int) -> None:

        if type(zone_number) is not int or zone_number not in (1, 2):
            raise ValueError("Invalid heating zone number.")

    @classmethod
    def parameter_group_section(cls, group_index: int) -> str:

        cls._validate_group_index(group_index)

        return f"{cls.PARAMETER_GROUP_PREFIX}{group_index}"

    @property
    def connection_status(self) -> HeatmiConnectionStatus:
        return self._connection_status

    @property
    def session_id(self) -> int:
        return self._session_id

    @property
    def is_connected(self) -> bool:
        return self._connection_status in (
            HeatmiConnectionStatus.SYNCHRONIZING,
            HeatmiConnectionStatus.CONNECTED,
        )

    @property
    def is_ready(self) -> bool:
        return (
            self._connection_status
            == HeatmiConnectionStatus.CONNECTED
        )

    @property
    def connected_at(self) -> datetime | None:
        return self._connected_at

    @property
    def disconnected_at(self) -> datetime | None:
        return self._disconnected_at

    @property
    def last_connection_error(self) -> str | None:
        return self._last_connection_error

    @property
    def zone1(self) -> HeatmiStateSection[HeatPumpZoneState]:
        return self._zone1

    @property
    def zone2(self) -> HeatmiStateSection[HeatPumpZoneState]:
        return self._zone2

    @property
    def dhw(self) -> HeatmiStateSection[HeatPumpDhwState]:
        return self._dhw

    @property
    def system_status(
        self,
    ) -> HeatmiStateSection[tuple[HeatPumpStatusParameter, ...]]:
        return self._system_status

    @property
    def module_status(
        self,
    ) -> HeatmiStateSection[
        tuple[HeatPumpModuleStatusParameter, ...]
    ]:
        return self._module_status

    @property
    def parameter_groups(
        self,
    ) -> Mapping[
        int,
        HeatmiStateSection[
            tuple[HeatPumpConfigurationParameter, ...]
        ],
    ]:
        return MappingProxyType(self._parameter_groups)

    @property
    def dictionary_resolver(
        self,
    ) -> HeatmiDictionaryResolver | None:
        return self._resolver

    def add_callback(self, callback: StateCallback) -> None:

        if callback not in self._callbacks:
            self._callbacks.append(callback)

    def remove_callback(self, callback: StateCallback) -> None:

        if callback in self._callbacks:
            self._callbacks.remove(callback)

    def _notify(self, sections: Iterable[str]) -> None:

        changed = frozenset(sections)

        if not changed:
            return

        for callback in tuple(self._callbacks):

            try:
                callback(changed)

            except Exception:
                _LOGGER.error("Heatmi state callback failed.")

    def _accept_session(self, session_id: int) -> bool:

        return (
            self.is_connected
            and session_id == self._session_id
        )

    def _create_section(
        self,
        data: T,
        timestamp: datetime | None = None,
    ) -> HeatmiStateSection[T]:

        return HeatmiStateSection(
            data=data,
            available=True,
            last_updated=timestamp or self._utc_now(),
            last_error=None,
            session_id=self._session_id,
        )

    def _invalidate_all(
        self,
        error: str | None = None,
    ) -> set[str]:

        self._zone1 = replace(
            self._zone1, available=False, last_error=error
        )

        self._zone2 = replace(
            self._zone2, available=False, last_error=error
        )

        self._dhw = replace(
            self._dhw, available=False, last_error=error
        )

        self._system_status = replace(
            self._system_status,
            available=False,
            last_error=error,
        )

        self._module_status = replace(
            self._module_status,
            available=False,
            last_error=error,
        )

        changed = {
            self.SECTION_ZONE1,
            self.SECTION_ZONE2,
            self.SECTION_DHW,
            self.SECTION_SYSTEM_STATUS,
            self.SECTION_MODULE_STATUS,
        }

        for group_index, section in self._parameter_groups.items():

            self._parameter_groups[group_index] = replace(
                section,
                available=False,
                last_error=error,
            )

            changed.add(
                self.parameter_group_section(group_index)
            )

        return changed

    def set_connecting(
        self,
        reconnecting: bool = False,
    ) -> None:

        self._connection_status = (
            HeatmiConnectionStatus.RECONNECTING
            if reconnecting
            else HeatmiConnectionStatus.CONNECTING
        )

        changed = self._invalidate_all(
            self._last_connection_error
        )

        changed.add(self.SECTION_CONNECTION)

        self._notify(changed)

    def start_session(self) -> int:
        """Start a new communication session."""

        self._session_id += 1

        self._connection_status = (
            HeatmiConnectionStatus.SYNCHRONIZING
        )

        self._connected_at = self._utc_now()
        self._last_connection_error = None

        changed = self._invalidate_all()

        changed.add(self.SECTION_CONNECTION)

        self._notify(changed)

        return self._session_id

    def set_ready(self, session_id: int) -> bool:

        if not self._accept_session(session_id):
            return False

        self._connection_status = (
            HeatmiConnectionStatus.CONNECTED
        )

        self._notify({self.SECTION_CONNECTION})

        return True

    def set_disconnected(
        self,
        session_id: int,
        error: str | None = None,
        reconnecting: bool = False,
    ) -> bool:

        if session_id != self._session_id:
            return False

        self._connection_status = (
            HeatmiConnectionStatus.RECONNECTING
            if reconnecting
            else HeatmiConnectionStatus.DISCONNECTED
        )

        self._disconnected_at = self._utc_now()
        self._last_connection_error = error

        changed = self._invalidate_all(error)

        changed.add(self.SECTION_CONNECTION)

        self._notify(changed)

        return True

    def set_connection_failure(self, session_id: int, status: HeatmiConnectionStatus, error: str) -> bool:
        """Invalidate all sections and publish a terminal connection failure."""
        if not isinstance(status, HeatmiConnectionStatus) or status not in (HeatmiConnectionStatus.AUTHENTICATION_FAILED, HeatmiConnectionStatus.UNSUPPORTED_DEVICE):
            raise ValueError("Invalid terminal connection status.")
        if session_id != self._session_id:
            return False
        self._connection_status = status
        self._disconnected_at = self._utc_now()
        self._last_connection_error = error
        changed = self._invalidate_all(error)
        changed.add(self.SECTION_CONNECTION)
        self._notify(changed)
        return True

    def update_basic(
        self,
        state: HeatPumpBasicState,
        session_id: int,
    ) -> bool:

        if not self._accept_session(session_id):
            return False

        if state.zone1 is not None and state.zone1.zone_number != 1:
            raise ValueError("Invalid zone 1 state.")

        if state.zone2 is not None and state.zone2.zone_number != 2:
            raise ValueError("Invalid zone 2 state.")

        changed: set[str] = set()

        timestamp = self._utc_now()

        if state.zone1 is not None:

            self._zone1 = self._create_section(
                state.zone1, timestamp
            )

            changed.add(self.SECTION_ZONE1)

        if state.zone2 is not None:

            self._zone2 = self._create_section(
                state.zone2, timestamp
            )

            changed.add(self.SECTION_ZONE2)

        if state.dhw is not None:

            self._dhw = self._create_section(
                state.dhw, timestamp
            )

            changed.add(self.SECTION_DHW)

        self._notify(changed)

        return bool(changed)

    def update_system_status(
        self,
        parameters: Iterable[HeatPumpStatusParameter],
        session_id: int,
    ) -> bool:

        if not self._accept_session(session_id):
            return False

        items = tuple(
            sorted(parameters, key=lambda item: item.index)
        )

        if not items:
            raise ValueError("Empty system status.")

        if [item.index for item in items] != list(
            range(1, len(items) + 1)
        ):
            raise ValueError("Invalid system status indexes.")

        self._system_status = self._create_section(items)

        self._notify({self.SECTION_SYSTEM_STATUS})

        return True

    def update_module_status(
        self,
        parameters: Iterable[HeatPumpModuleStatusParameter],
        session_id: int,
    ) -> bool:

        if not self._accept_session(session_id):
            return False

        items = tuple(
            sorted(parameters, key=lambda item: item.id)
        )

        if not items:
            raise ValueError("Empty module status.")

        if len({item.id for item in items}) != len(items):
            raise ValueError("Duplicate module status IDs.")

        self._module_status = self._create_section(items)

        self._notify({self.SECTION_MODULE_STATUS})

        return True

    def update_parameter_group(
        self,
        group_index: int,
        parameters: Iterable[HeatPumpConfigurationParameter],
        session_id: int,
    ) -> bool:

        if not self._accept_session(session_id):
            return False

        self._validate_group_index(group_index)

        items = tuple(
            sorted(parameters, key=lambda item: item.index)
        )

        if not items:
            raise ValueError("Empty parameter group.")

        if any(item.group_index != group_index for item in items):
            raise ValueError("Invalid parameter group index.")

        if [item.index for item in items] != list(range(len(items))):
            raise ValueError("Invalid parameter indexes.")

        if len({item.id for item in items}) != len(items):
            raise ValueError("Duplicate parameter IDs.")

        if any(not item.has_value for item in items):
            raise ValueError("Missing parameter values.")

        if self._resolver is not None:

            dictionary = self._resolver.dictionary

            if dictionary.has_parameter_group(group_index):

                definitions = (
                    dictionary.configuration.parameter_groups[
                        group_index
                    ]
                )

                expected_ids = tuple(
                    item.id for item in definitions
                )

                received_ids = tuple(
                    item.id for item in items
                )

                if expected_ids != received_ids:
                    raise ValueError(
                        "Parameter group does not match definitions."
                    )

        self._parameter_groups[group_index] = (
            self._create_section(items)
        )

        self._notify({
            self.parameter_group_section(group_index)
        })

        return True

    def set_section_error(
        self,
        section_name: str,
        error: str,
        session_id: int,
    ) -> bool:

        if not self._accept_session(session_id):
            return False

        attributes = {
            self.SECTION_ZONE1: "_zone1",
            self.SECTION_ZONE2: "_zone2",
            self.SECTION_DHW: "_dhw",
            self.SECTION_SYSTEM_STATUS: "_system_status",
            self.SECTION_MODULE_STATUS: "_module_status",
        }

        if section_name in attributes:

            attribute = attributes[section_name]

            section = getattr(self, attribute)

            setattr(
                self,
                attribute,
                replace(
                    section,
                    available=False,
                    last_error=error,
                ),
            )

        elif section_name.startswith(self.PARAMETER_GROUP_PREFIX):

            group_index = int(
                section_name[len(self.PARAMETER_GROUP_PREFIX):]
            )

            section = self.get_parameter_group(group_index)

            self._parameter_groups[group_index] = replace(
                section,
                available=False,
                last_error=error,
            )

        else:
            raise ValueError(f"Unknown section: {section_name}")

        self._notify({section_name})

        return True

    def get_zone(
        self,
        zone_number: int,
    ) -> HeatmiStateSection[HeatPumpZoneState]:

        self._validate_zone_number(zone_number)

        return self._zone1 if zone_number == 1 else self._zone2

    def is_zone_temperature_writable(self, zone_number: int) -> bool:
        """Return whether the reported zone limits allow manual adjustment."""

        zone = self.get_zone(zone_number)

        if not self.is_ready or not zone.available or zone.data is None:
            return False

        if zone.session_id != self.session_id:
            return False

        minimum = zone.data.min_temperature
        maximum = zone.data.max_temperature

        return (
            type(minimum) is int
            and type(maximum) is int
            and minimum < maximum
        )

    def get_parameter_group(
        self,
        group_index: int,
    ) -> HeatmiStateSection[
        tuple[HeatPumpConfigurationParameter, ...]
    ]:

        self._validate_group_index(group_index)

        return self._parameter_groups.get(
            group_index, HeatmiStateSection()
        )

    def get_parameter(
        self,
        group_index: int,
        parameter_index: int,
        available_only: bool = True,
    ) -> HeatPumpConfigurationParameter | None:

        section = self.get_parameter_group(group_index)

        if available_only and not section.available:
            return None

        for parameter in section.data or ():

            if parameter.index == parameter_index:
                return parameter

        return None

    def get_parameter_by_id(
        self,
        parameter_id: int,
        available_only: bool = True,
    ) -> HeatPumpConfigurationParameter | None:

        for section in self._parameter_groups.values():

            if available_only and not section.available:
                continue

            for parameter in section.data or ():

                if parameter.id == parameter_id:
                    return parameter

        return None

    def get_system_parameter(
        self,
        index: int,
        available_only: bool = True,
    ) -> HeatPumpStatusParameter | None:

        if available_only and not self._system_status.available:
            return None

        for parameter in self._system_status.data or ():

            if parameter.index == index:
                return parameter

        return None

    def get_module_parameter(
        self,
        parameter_id: int,
        available_only: bool = True,
    ) -> HeatPumpModuleStatusParameter | None:

        if available_only and not self._module_status.available:
            return None

        for parameter in self._module_status.data or ():

            if parameter.id == parameter_id:
                return parameter

        return None

    def _get_group_definitions(
        self,
    ) -> tuple[HeatPumpParameterGroup, ...]:

        if self._resolver is None:
            return ()

        return tuple(
            self._resolver.dictionary.configuration.configuration.groups
        )

    def _get_group_identities(self) -> dict[int, int]:

        return {
            group.index: group.id
            for group in self._get_group_definitions()
        }

    def _get_group_definition(
        self,
        group_index: int,
    ) -> HeatPumpParameterGroup | None:

        for group in self._get_group_definitions():

            if group.index == group_index:
                return group

        return None

    def set_dictionary_resolver(
        self,
        resolver: HeatmiDictionaryResolver | None,
    ) -> None:

        if self._resolver is not None and resolver is not None:

            if (
                self._resolver.dictionary.device_id
                != resolver.dictionary.device_id
            ):
                raise ValueError(
                    "Resolver belongs to a different device."
                )

        self._resolver = resolver

        self.notify_dictionary_changed()

    def notify_dictionary_changed(self) -> None:
        """Notify listeners after dictionary or override changes."""

        identities = self._get_group_identities()

        changed = {
            self.SECTION_DICTIONARY,
            self.SECTION_SYSTEM_STATUS,
            self.SECTION_MODULE_STATUS,
        }

        indexes = (
            set(self._group_identities)
            | set(identities)
            | set(self._parameter_groups)
        )

        for group_index in indexes:

            old_id = self._group_identities.get(group_index)
            new_id = identities.get(group_index)

            if old_id is not None and old_id != new_id:

                self._parameter_groups.pop(
                    group_index, None
                )

            changed.add(
                self.parameter_group_section(group_index)
            )

        self._group_identities = identities

        self._notify(changed)

    def get_parameter_group_info(
        self,
        group_index: int,
    ) -> HeatmiParameterGroupInfo:

        self._validate_group_index(group_index)

        group = self._get_group_definition(group_index)

        original_name = group.name if group else None
        custom_name = None

        if group is not None and self._resolver is not None:

            resolved = self._resolver.resolve_group(group.id)

            if resolved is not None:
                original_name = resolved.original_name
                custom_name = resolved.custom_name

        return HeatmiParameterGroupInfo(
            index=group_index,
            id=group.id if group else None,
            original_name=original_name,
            custom_name=custom_name,
            flags=group.flags if group else None,
            state=self.get_parameter_group(group_index),
        )

    def get_parameter_group_name(
        self,
        group_index: int,
    ) -> str:

        return self.get_parameter_group_info(
            group_index
        ).display_name

    def get_parameter_groups_info(
        self,
    ) -> tuple[HeatmiParameterGroupInfo, ...]:

        indexes = set(self._parameter_groups)

        indexes.update(
            group.index
            for group in self._get_group_definitions()
        )

        return tuple(
            self.get_parameter_group_info(group_index)
            for group_index in sorted(indexes)
        )

    def is_parameter_group_visible(
        self,
        group_index: int,
    ) -> bool:

        group = self._get_group_definition(group_index)

        return group is not None and group.is_visible

    def get_visible_parameter_groups(
        self,
    ) -> tuple[HeatmiParameterGroupInfo, ...]:

        return tuple(
            group
            for group in self.get_parameter_groups_info()
            if group.is_visible
        )

    def get_visible_parameters(
        self,
        group_index: int,
        available_only: bool = True,
    ) -> tuple[HeatPumpConfigurationParameter, ...]:

        if not self.is_parameter_group_visible(group_index):
            return ()

        section = self.get_parameter_group(group_index)

        if available_only and not section.available:
            return ()

        return tuple(
            parameter
            for parameter in section.data or ()
            if parameter.is_visible
        )

    def is_parameter_visible(
        self,
        parameter_id: int,
    ) -> bool:

        parameter = self.get_parameter_by_id(
            parameter_id,
            available_only=False,
        )

        return (
            parameter is not None
            and parameter.is_visible
            and self.is_parameter_group_visible(
                parameter.group_index
            )
        )

    def is_parameter_writable(
        self,
        parameter_id: int,
    ) -> bool:

        if not self.is_ready:
            return False

        parameter = self.get_parameter_by_id(parameter_id)

        if parameter is None:
            return False

        if not self.is_parameter_visible(parameter_id):
            return False

        if parameter.is_read_only:
            return False

        if parameter_id == self.ZONE1_HEATING_CURVE_ID:

            return bool(
                self.get_allowed_heating_curves(1)
            )

        if parameter_id == self.ZONE2_HEATING_CURVE_ID:

            return bool(
                self.get_allowed_heating_curves(2)
            )

        return True

    def get_heating_curve(
        self,
        zone_number: int,
        available_only: bool = True,
    ) -> int | None:
        """Return the actual configured heating curve."""

        self._validate_zone_number(zone_number)

        parameter_id = (
            self.ZONE1_HEATING_CURVE_ID
            if zone_number == 1
            else self.ZONE2_HEATING_CURVE_ID
        )

        parameter = self.get_parameter_by_id(
            parameter_id,
            available_only=available_only,
        )

        return (
            parameter.raw_value
            if parameter is not None
            else None
        )

    def get_allowed_heating_curves(
        self,
        zone_number: int,
    ) -> tuple[int, ...]:

        zone = self.get_zone(zone_number)

        if not zone.available or zone.data is None:
            return ()

        return get_allowed_heating_curves(
            zone.data.heating_emitter_type
        )

    def is_heating_curve_allowed(
        self,
        zone_number: int,
        raw_value: int,
    ) -> bool:

        return (
            type(raw_value) is int
            and raw_value in self.get_allowed_heating_curves(
                zone_number
            )
        )

    def is_current_heating_curve_compatible(
        self,
        zone_number: int,
    ) -> bool | None:

        current = self.get_heating_curve(zone_number)

        allowed = self.get_allowed_heating_curves(zone_number)

        if current is None or not allowed:
            return None

        return current in allowed

    def has_all_parameter_groups(
        self,
        group_indexes: Iterable[int],
        available_only: bool = True,
    ) -> bool:

        for group_index in group_indexes:

            section = self.get_parameter_group(group_index)

            if not section.has_data:
                return False

            if available_only and not section.available:
                return False

        return True

    @property
    def available_parameter_group_count(self) -> int:

        return sum(
            section.available
            for section in self._parameter_groups.values()
        )

    @property
    def parameter_count(self) -> int:

        return sum(
            len(section.data or ())
            for section in self._parameter_groups.values()
        )

    @property
    def available_parameter_count(self) -> int:

        return sum(
            len(section.data or ())
            for section in self._parameter_groups.values()
            if section.available
        )