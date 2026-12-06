"""Asynchronous communication with Tuya 3.3 devices."""

import asyncio
import json
import logging
import socket
import time

from collections.abc import Callable
from typing import Any

from .crypto import TuyaCrypto
from .packet import TuyaPacket33


_LOGGER = logging.getLogger(__name__)


class TuyaDeviceError(Exception):
    """Base Tuya device error."""


class TuyaConnectionError(TuyaDeviceError):
    """Tuya connection error."""


class TuyaResponseError(TuyaDeviceError):
    """Invalid Tuya device response."""


class TuyaSendLockTimeoutError(TimeoutError):
    """Timeout while waiting for the shared send lock."""


class TuyaDevice33:
    """Asynchronous Tuya 3.3 TCP client."""

    CMD_CONTROL = 0x07
    CMD_STATUS = 0x08
    CMD_HEARTBEAT = 0x09
    CMD_DP_QUERY = 0x0A
    CMD_REFRESH_DPS = 0x12

    VERSION_HEADER = b"3.3" + bytes(12)

    def __init__(
        self,
        ip_address: str,
        device_id: str,
        local_key: str,
        port: int = 6668,
        heartbeat_interval: float = 10.0,
        receive_timeout: float = 30.0,
    ) -> None:
        """Initialize the Tuya device."""

        self._ip_address = ip_address
        self._device_id = device_id
        self._local_key = local_key.encode("utf-8")
        self._port = port

        if len(self._local_key) != 16:
            raise ValueError("Local key must contain exactly 16 bytes.")

        if heartbeat_interval <= 0 or receive_timeout <= 0:
            raise ValueError("Communication intervals must be positive.")

        self._heartbeat_interval = heartbeat_interval
        self._receive_timeout = receive_timeout

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

        self._sequence = 1
        self._communication_failed = False

        self._send_lock = asyncio.Lock()
        self._lifecycle_lock = asyncio.Lock()

        self._receive_task: asyncio.Task | None = None
        self._heartbeat_task: asyncio.Task | None = None

        self._dps_callbacks: list[Callable[[dict[str, Any]], None]] = []
        self._error_callbacks: list[Callable[[Exception], None]] = []

    @property
    def is_connected(self) -> bool:
        """Return whether the TCP connection is available."""

        return (
            not self._communication_failed
            and self._reader is not None
            and self._writer is not None
            and not self._writer.is_closing()
        )

    @property
    def is_communication_running(self) -> bool:
        """Return whether the communication tasks are running."""

        return (
            self.is_connected
            and self._receive_task is not None
            and not self._receive_task.done()
            and self._heartbeat_task is not None
            and not self._heartbeat_task.done()
        )

    def add_dps_callback(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Register a DPS callback."""

        if callback not in self._dps_callbacks:
            self._dps_callbacks.append(callback)

    def remove_dps_callback(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Remove a DPS callback."""

        if callback in self._dps_callbacks:
            self._dps_callbacks.remove(callback)

    def add_error_callback(self, callback: Callable[[Exception], None]) -> None:
        """Register a communication error callback."""

        if callback not in self._error_callbacks:
            self._error_callbacks.append(callback)

    def remove_error_callback(self, callback: Callable[[Exception], None]) -> None:
        """Remove a communication error callback."""

        if callback in self._error_callbacks:
            self._error_callbacks.remove(callback)

    def _notify_dps(self, response: dict[str, Any]) -> None:
        """Notify registered DPS callbacks."""

        for callback in tuple(self._dps_callbacks):
            try:
                callback(response)
            except Exception:
                _LOGGER.exception("DPS callback failed")

    def _notify_error(self, error: Exception) -> None:
        """Notify registered error callbacks."""

        for callback in tuple(self._error_callbacks):
            try:
                callback(error)
            except Exception:
                _LOGGER.exception("Communication error callback failed")

    async def connect(self, timeout: float = 3.0) -> None:
        """Establish a TCP connection."""

        async with self._lifecycle_lock:
            await self._disconnect_internal()

            _LOGGER.debug("Connecting to %s:%s", self._ip_address, self._port)

            try:
                async with asyncio.timeout(timeout):
                    self._reader, self._writer = await asyncio.open_connection(
                        self._ip_address, self._port
                    )

                tcp_socket = self._writer.get_extra_info("socket")

                if tcp_socket is not None:
                    tcp_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

                self._sequence = 1
                self._communication_failed = False

                _LOGGER.debug("TCP connection established")

            except BaseException:
                await self._disconnect_internal()
                raise

    async def disconnect(self) -> None:
        """Stop communication and close the TCP connection."""

        async with self._lifecycle_lock:
            await self._disconnect_internal()

    async def _disconnect_internal(self) -> None:
        """Close the connection and cancel communication tasks."""

        current_task = asyncio.current_task()

        tasks = [
            task
            for task in (self._receive_task, self._heartbeat_task)
            if task is not None and task is not current_task
        ]

        self._receive_task = None
        self._heartbeat_task = None

        writer = self._writer

        self._reader = None
        self._writer = None

        for task in tasks:
            task.cancel()

        if writer is not None:
            writer.close()

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        if writer is not None:
            try:
                async with asyncio.timeout(3.0):
                    await writer.wait_closed()
            except (OSError, TimeoutError):
                pass

        _LOGGER.debug("TCP connection closed")

    async def start_communication(self) -> None:
        """Start the receive and heartbeat tasks."""

        async with self._lifecycle_lock:
            if not self.is_connected:
                raise TuyaConnectionError("No active TCP connection.")

            if self._receive_task is not None or self._heartbeat_task is not None:
                raise TuyaConnectionError("Communication is already running.")

            self._receive_task = asyncio.create_task(
                self._receive_loop(), name="tuya33_receive"
            )

            self._heartbeat_task = asyncio.create_task(
                self._heartbeat_loop(), name="tuya33_heartbeat"
            )

            _LOGGER.debug("Communication started")

    async def stop_communication(self) -> None:
        """Stop communication and disconnect."""

        await self.disconnect()

    async def _send_packet(
        self, command: int, payload: bytes = b"", timeout: float = 5.0
    ) -> int:
        """Send a Tuya packet using the shared send lock."""

        writer = self._writer

        if writer is None or writer.is_closing() or self._communication_failed:
            raise TuyaConnectionError("No active TCP connection.")

        transmission_started = False

        try:
            async with asyncio.timeout(timeout):
                async with self._send_lock:

                    if (
                        writer is not self._writer
                        or writer.is_closing()
                        or self._communication_failed
                    ):
                        raise TuyaConnectionError("TCP connection is no longer available.")

                    sequence = self._sequence
                    self._sequence = (self._sequence + 1) & 0xFFFFFFFF

                    packet = TuyaPacket33.build(sequence, command, payload)

                    _LOGGER.debug(
                        "TX CMD: 0x%02X, SEQ: %d, LEN: %d",
                        command, sequence, len(packet)
                    )

                    transmission_started = True

                    writer.write(packet)
                    await writer.drain()

                    return sequence

        except asyncio.CancelledError:
            raise

        except TimeoutError as error:

            if not transmission_started:
                raise TuyaSendLockTimeoutError(
                    "Timeout while waiting for the send lock."
                ) from error

            if writer is self._writer:
                self._handle_communication_error(error)

            raise

        except OSError as error:

            if transmission_started and writer is self._writer:
                self._handle_communication_error(error)

            raise

    async def _receive_packet(self) -> TuyaPacket33:
        """Receive a complete Tuya packet."""

        reader = self._reader

        if reader is None:
            raise TuyaConnectionError("No active TCP connection.")

        async with asyncio.timeout(self._receive_timeout):
            packet = await TuyaPacket33.read_async(reader)

        _LOGGER.debug(
            "RX CMD: 0x%02X, SEQ: %d, LEN: %d",
            packet.command, packet.sequence, len(packet.payload)
        )

        return packet

    @staticmethod
    def _encode_json(data: dict[str, Any]) -> bytes:
        """Serialize a JSON request."""

        return json.dumps(
            data, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")

    def _decode_response(self, packet: TuyaPacket33) -> dict[str, Any] | None:
        """Decode a Tuya 3.3 response."""

        payload = packet.payload

        if len(payload) < 4:
            raise TuyaResponseError("Response does not contain a return code.")

        return_code = TuyaPacket33.read_uint32(payload, 0)

        if return_code != 0:
            raise TuyaResponseError(f"Device returned error: {return_code}")

        data = payload[4:]

        if len(data) >= 15 and data.startswith(b"3.3"):
            data = data[15:]

        if not data:
            return None

        try:
            if not data.startswith(b"{"):
                data = TuyaCrypto.decrypt_ecb(self._local_key, data)

            response = json.loads(data.decode("utf-8"))

        except (ValueError, UnicodeError) as error:
            raise TuyaResponseError("Unable to decode Tuya response.") from error

        if not isinstance(response, dict):
            raise TuyaResponseError("Tuya response must be a JSON object.")

        return response

    async def get_dps(self, timeout: float = 5.0) -> int:
        """Request the current DPS state."""

        request = {
            "gwId": self._device_id,
            "devId": self._device_id,
            "uid": self._device_id,
            "t": str(int(time.time())),
        }

        encrypted = TuyaCrypto.encrypt_ecb(
            self._local_key, self._encode_json(request)
        )

        return await self._send_packet(self.CMD_DP_QUERY, encrypted, timeout)

    async def set_dps(self, dps_id: int, value: Any, timeout: float = 5.0) -> int:
        """Send a DPS control command."""

        request = {
            "devId": self._device_id,
            "uid": self._device_id,
            "t": str(int(time.time())),
            "dps": {
                str(dps_id): value,
            },
        }

        encrypted = TuyaCrypto.encrypt_ecb(
            self._local_key, self._encode_json(request)
        )

        payload = self.VERSION_HEADER + encrypted

        return await self._send_packet(self.CMD_CONTROL, payload, timeout)

    async def refresh_dps(self, dps_ids: list[int], timeout: float = 5.0) -> int:
        """Request a refresh of selected DPS values."""

        request = {
            "dpId": dps_ids,
        }

        encrypted = TuyaCrypto.encrypt_ecb(
            self._local_key, self._encode_json(request)
        )

        return await self._send_packet(self.CMD_REFRESH_DPS, encrypted, timeout)

    async def send_heartbeat(self, timeout: float = 3.0) -> int:
        """Send a heartbeat packet."""

        return await self._send_packet(self.CMD_HEARTBEAT, b"", timeout)

    async def _receive_loop(self) -> None:
        """Continuously receive and process Tuya packets."""

        try:
            while self.is_connected:
                packet = await self._receive_packet()

                if packet.command == self.CMD_HEARTBEAT:
                    _LOGGER.debug("Heartbeat response received")
                    continue

                try:
                    response = self._decode_response(packet)

                except TuyaResponseError as error:
                    _LOGGER.warning("Invalid Tuya response: %s", error)
                    continue

                if response is not None and isinstance(response.get("dps"), dict):
                    self._notify_dps(response)

        except asyncio.CancelledError:
            raise

        except Exception as error:
            self._handle_communication_error(error)

        finally:
            _LOGGER.debug("Receive loop stopped")

    async def _heartbeat_loop(self) -> None:
        """Periodically send heartbeat packets."""

        try:
            while self.is_connected:
                await asyncio.sleep(self._heartbeat_interval)

                if not self.is_connected:
                    break

                try:
                    await self.send_heartbeat()

                except TuyaSendLockTimeoutError:
                    _LOGGER.warning("Heartbeat skipped: send lock timeout")

        except asyncio.CancelledError:
            raise

        except Exception as error:
            self._handle_communication_error(error)

        finally:
            _LOGGER.debug("Heartbeat loop stopped")

    def _handle_communication_error(self, error: Exception) -> None:
        """Abort the connection after a communication failure."""

        if self._communication_failed or self._writer is None:
            return

        self._communication_failed = True

        _LOGGER.warning("Tuya communication error: %s", error)

        current_task = asyncio.current_task()

        self._writer.close()

        for task in (self._receive_task, self._heartbeat_task):
            if task is not None and task is not current_task:
                task.cancel()

        self._notify_error(error)