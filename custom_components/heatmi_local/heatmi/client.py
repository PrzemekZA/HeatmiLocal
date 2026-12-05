"""Read-only Heatmi session coordinator."""
import asyncio
import base64
import logging
from contextlib import suppress

from .collector import HeatPumpResponseCollector
from .decoders.basic import HeatPumpBasicDecoder
from .decoders.configuration import HeatPumpConfigurationDecoder
from .decoders.system_status import HeatPumpSystemStatusDecoder
from .decoders.module_status import HeatPumpModuleStatusDecoder
from .dictionary_resolver import HeatmiDictionaryResolver
from .request_queue import HeatmiRequestQueue, HeatmiRequestPriority as Priority
from .requests import HeatmiRequestBuilder as Builder
from .state import HeatmiState

_LOGGER = logging.getLogger(__name__)


class HeatmiClient:
    """Own one device connection; all methods use one event loop."""

    def __init__(self, device, dictionary_storage, overrides_storage):
        self.device = device
        self.dictionary_storage = dictionary_storage
        self.overrides_storage = overrides_storage
        self.state = HeatmiState()
        self.queue = HeatmiRequestQueue()
        self.collector = HeatPumpResponseCollector()
        self.resolver = None
        self._task = None
        self._lock = asyncio.Lock()
        self._lost = asyncio.Event()
        self._basic = asyncio.Event()
        self._error = None
        self._active_tx = None
        self._external = set()
        self._external_task = None
        self._recent = set()

    async def start(self):
        async with self._lock:
            if self._task is not None and not self._task.done():
                return
            dictionary = await self.dictionary_storage.load()
            overrides = await self.overrides_storage.load()
            self.resolver = HeatmiDictionaryResolver(dictionary, overrides)
            self.state.set_dictionary_resolver(self.resolver)
            self._task = asyncio.create_task(self._run(), name="heatmi-client")

    async def stop(self):
        async with self._lock:
            if self._task is not None:
                self._task.cancel()
                with suppress(asyncio.CancelledError):
                    await self._task
                self._task = None
            self.state.set_disconnected(self.state.session_id)

    def _on_error(self, error):
        self._error = str(error)
        self._lost.set()
        self.state.set_disconnected(self.state.session_id, self._error, True)

    def _on_dps(self, response):
        if self._lost.is_set() or not self.state.is_connected:
            return
        session = self.state.session_id
        try:
            basic = HeatPumpBasicDecoder.decode_dps(response)
            self.state.update_basic(basic, session)
            if self.state.zone1.available and self.state.dhw.available:
                self._basic.set()
        except ValueError:
            _LOGGER.exception("Invalid basic report")
        # Only collect pages belonging to our active transaction. Unknown
        # parameter reports trigger a fresh group read, not a partial merge.
        for key, value in response.get("dps", {}).items():
            try:
                dps = int(key)
                if not 118 <= dps <= 123 or not isinstance(value, str):
                    continue
                data = base64.b64decode(value, validate=True)
                if len(data) < 9 or not data[4] or data[5] >= data[4]:
                    continue
                tx = int.from_bytes(data[:4], "big")
                if tx == self._active_tx:
                    self.collector.process_page(dps, data)
                elif tx not in self._recent and data[6] == 5:
                    self._external.add(data[7])
                    if self.state.is_ready and (self._external_task is None or self._external_task.done()):
                        self._external_task = asyncio.create_task(self._refresh_external())
            except (ValueError, TypeError):
                _LOGGER.debug("Invalid response page")

    async def _refresh_external(self):
        while self._external and self.state.is_ready:
            index = self._external.pop()
            if not self.resolver.dictionary.has_parameter_group(index):
                continue
            try:
                await self.read_parameter_group(index, Priority.EXTERNAL_CHANGE)
            except Exception:
                _LOGGER.exception("External group refresh failed")

    async def _exchange(self, requests, decode):
        tx = requests[0].transaction_id
        self._active_tx = tx
        try:
            for i, request in enumerate(requests):
                if i:
                    await asyncio.sleep(1)
                await self.device.set_dps(request.dps_id, request.payload)
            types = tuple(t for request in requests for t in request.response_types)
            await self.collector.wait_for_responses(tx, types, timeout=30)
            if self._lost.is_set():
                raise ConnectionError("Connection lost")
            return decode(tx)
        finally:
            self._active_tx = None
            self.collector.remove_transaction(tx)
            self._recent.add(tx)
            if len(self._recent) > 1024:
                self._recent.pop()

    async def _commit(self, dictionary):
        await self.dictionary_storage.save(dictionary)
        if self._lost.is_set():
            raise ConnectionError("Connection lost")
        self.resolver.replace_dictionary(dictionary)
        self.state.notify_dictionary_changed()

    async def _definitions(self):
        dictionary = self.resolver.dictionary.clone()
        configuration = await self._exchange(Builder.configuration_definitions(), lambda tx: HeatPumpConfigurationDecoder.decode(self.collector, tx))
        dictionary.update_configuration_definitions(configuration)
        await self._commit(dictionary)

    async def _group(self, index):
        dictionary = self.resolver.dictionary.clone()
        session = self.state.session_id
        if dictionary.has_parameter_group(index):
            try:
                values = await self._exchange((Builder.parameter_group(index, True),), lambda tx: HeatPumpConfigurationDecoder.decode_parameter_group_values(self.collector, tx, index, dictionary.configuration))
            except (ValueError, TimeoutError):
                values = None
        else:
            values = None
        if values is None:
            values = await self._exchange((Builder.parameter_group(index),), lambda tx: HeatPumpConfigurationDecoder.decode_parameter_group(self.collector, tx, index, dictionary.configuration.configuration))
            dictionary.update_parameter_group(index, values)
            await self._commit(dictionary)
        self.state.update_parameter_group(index, values, session)
        return values

    async def _system(self):
        dictionary = self.resolver.dictionary.clone()
        session = self.state.session_id
        def decode(tx):
            values = HeatPumpSystemStatusDecoder.decode(self.collector, tx)
            enums = HeatPumpSystemStatusDecoder.decode_system_status_enums(self.collector, tx)
            return values, enums
        values, enums = await self._exchange((Builder.system_status(),), decode)
        dictionary.update_system_status_definitions(values, enums)
        if not self.resolver.dictionary.has_system_status_definitions or dictionary.system_status != self.resolver.dictionary.system_status:
            await self._commit(dictionary)
        self.state.update_system_status(values, session)
        return values

    async def _module(self):
        dictionary = self.resolver.dictionary.clone()
        session = self.state.session_id
        def decode(tx):
            return (HeatPumpModuleStatusDecoder.decode(self.collector, tx), HeatPumpModuleStatusDecoder.decode_module_status_definitions(self.collector, tx))
        values, definitions = await self._exchange((Builder.module_status(),), decode)
        dictionary.update_module_status_definitions(definitions)
        if not self.resolver.dictionary.has_module_status_definitions or dictionary.module_status != self.resolver.dictionary.module_status:
            await self._commit(dictionary)
        self.state.update_module_status(values, session)
        return values

    async def _read(self, section, operation, priority):
        if not self.state.is_connected or self._lost.is_set():
            raise ConnectionError("Heatmi is disconnected")
        session = self.state.session_id
        async def run():
            try:
                return await operation()
            except Exception as error:
                if section != "configuration":
                    self.state.set_section_error(section, str(error), session)
                raise
        return await self.queue.execute(section, run, priority, key=section)

    async def read_system_status(self, priority=Priority.MANUAL_REFRESH):
        return await self._read(self.state.SECTION_SYSTEM_STATUS, self._system, priority)

    async def read_module_status(self, priority=Priority.MANUAL_REFRESH):
        return await self._read(self.state.SECTION_MODULE_STATUS, self._module, priority)

    async def read_parameter_group(self, index, priority=Priority.MANUAL_REFRESH):
        return await self._read(self.state.parameter_group_section(index), lambda: self._group(index), priority)

    async def _synchronize(self):
        await self.device.get_dps()
        await asyncio.wait_for(self._basic.wait(), 30)
        await self._read("configuration", self._definitions, Priority.BACKGROUND)
        await self.read_system_status()
        await self.read_module_status()
        for group in self.resolver.dictionary.configuration.configuration.groups:
            await self.read_parameter_group(group.index, Priority.BACKGROUND)
            await asyncio.sleep(1)

    async def _run(self):
        delays = (2, 5, 10, 30, 60)
        attempt = 0
        self.device.add_dps_callback(self._on_dps)
        self.device.add_error_callback(self._on_error)
        try:
            while True:
                sync = lost = None
                self._lost.clear()
                self._basic.clear()
                self._error = None
                self.state.set_connecting(attempt > 0)
                try:
                    await self.device.connect(timeout=3)
                    session = self.state.start_session()
                    await self.queue.start()
                    await self.device.start_communication()
                    sync = asyncio.create_task(self._synchronize())
                    lost = asyncio.create_task(self._lost.wait())
                    await asyncio.wait((sync, lost), return_when=asyncio.FIRST_COMPLETED)
                    if self._lost.is_set():
                        raise ConnectionError(self._error or "Connection lost")
                    await sync
                    self.state.set_ready(session)
                    attempt = 0
                    if self._external:
                        self._external_task = asyncio.create_task(self._refresh_external())
                    await lost
                    raise ConnectionError(self._error or "Connection lost")
                except Exception as error:
                    self._error = str(error)
                    _LOGGER.warning("Heatmi session failed: %s", error)
                finally:
                    self._lost.set()
                    self.state.set_disconnected(self.state.session_id, self._error, True)
                    tasks = [t for t in (sync, lost, self._external_task) if t is not None]
                    for task in tasks:
                        task.cancel()
                    await self.queue.stop()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await self.device.disconnect()
                    self.collector.clear()
                    self._external.clear()
                    self._recent.clear()
                    self._external_task = None
                await asyncio.sleep(delays[min(attempt, len(delays)-1)])
                attempt += 1
        finally:
            self.device.remove_dps_callback(self._on_dps)
            self.device.remove_error_callback(self._on_error)
            self.state.set_disconnected(self.state.session_id, self._error)
