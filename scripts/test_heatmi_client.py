"""Interactive Heatmi client read and control test."""

import asyncio
import getpass
import logging
import time

from pathlib import Path

from custom_components.heatmi_local.heatmi.scheduler import (
    HeatmiScheduler,
    HeatmiSchedulerConfig,
)
from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.device import TuyaDevice33
from custom_components.heatmi_local.heatmi.dictionary_storage import (
    HeatmiJsonDictionaryStorage,
)
from custom_components.heatmi_local.heatmi.dictionary_overrides_storage import (
    HeatmiJsonDictionaryOverridesStorage,
)


class HeatmiClientTest:
    """Interactive console for testing the Heatmi client."""

    def __init__(self, client: HeatmiClient) -> None:

        self.client = client
        self.state = client.state

        self.live_monitoring = False
        self.scheduler = HeatmiScheduler(client)
        self.scheduler_monitor = None

        self._last_connection_status = None
        self._last_group_count = -1
        self._sync_started = None

    @staticmethod
    def separator() -> None:

        print("=" * 100)

    @staticmethod
    def format_time(value) -> str:

        if value is None:
            return "-"

        return value.astimezone().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def format_value(value) -> str:

        if value is None:
            return "-"

        if isinstance(value, float):
            return f"{value:.1f}"

        return str(value)

    @staticmethod
    async def read_input(prompt: str) -> str:

        return (await asyncio.to_thread(input, prompt)).strip()

    # ------------------------------------------------------------------
    # State monitoring
    # ------------------------------------------------------------------

    def changed(self, sections: frozenset[str]) -> None:
        """Handle runtime state notifications."""

        status = self.state.connection_status

        if status != self._last_connection_status:

            self._last_connection_status = status

            print(f"\nConnection status: {status.value.upper()}", flush=True)

            if status.value == "synchronizing":

                self._sync_started = time.monotonic()
                self._last_group_count = -1

            elif status.value == "connected":

                print("\nSynchronization completed.")

                if self._sync_started is not None:

                    elapsed = time.monotonic() - self._sync_started

                    print(f"Synchronization time: {elapsed:.2f} s")

                print(f"Parameter groups: {self.state.available_parameter_group_count}")
                print(f"Parameters: {self.state.available_parameter_count}")

            elif status.value in ("disconnected", "reconnecting"):

                if self.state.last_connection_error:

                    print(f"Connection error: {self.state.last_connection_error}")

        if status.value == "synchronizing":

            group_count = self.state.available_parameter_group_count

            if group_count != self._last_group_count:

                self._last_group_count = group_count

                total = len(self.state.get_parameter_groups_info())

                if total > 0:

                    print(
                        f"Synchronizing groups: {group_count}/{total} "
                        f"({self.state.available_parameter_count} parameters)",
                        flush=True,
                    )

        if self.live_monitoring:

            timestamp = time.strftime("%H:%M:%S")

            print(f"[{timestamp}] Updated: {', '.join(sorted(sections))}", flush=True)

    async def wait_until_ready(self, timeout: float = 300.0) -> None:

        async with asyncio.timeout(timeout):

            while not self.state.is_ready:

                await asyncio.sleep(0.25)

    # ------------------------------------------------------------------
    # Main menu
    # ------------------------------------------------------------------

    def show_menu(self) -> None:

        self.separator()

        print("HEATMI LOCAL - CLIENT TEST")

        self.separator()

        print(f"Connection: {self.state.connection_status.value.upper()}")

        total_groups = len(self.state.get_parameter_groups_info())

        print(f"Groups: {self.state.available_parameter_group_count}/{total_groups}")

        print(
            f"Parameters: "
            f"{self.state.available_parameter_count}/"
            f"{self.state.parameter_count}"
        )

        print(f"Live monitoring: {'ON' if self.live_monitoring else 'OFF'}")
        print(f"Scheduler: {'ON' if self.scheduler.is_running else 'OFF'}")
        print(f"Scheduler monitoring: {'ON' if self.scheduler_monitor is not None else 'OFF'}")

        self.separator()

        print(" 1. Show basic state")
        print(" 2. Read system status")
        print(" 3. Read module status")
        print(" 4. Read parameter group")
        print(" 5. Show all parameter groups")
        print(" 6. Show queue statistics")
        print(" 7. Show connection information")
        print(" 8. Enable/disable live monitoring")
        print(" 9. Test client restart")
        print("10. Show dictionary information")
        print("11. Show cached system status")
        print("12. Show cached module status")
        print("13. Show cached parameter group")
        print("14. Show scheduler information")
        print("15. Change scheduler intervals")
        print("16. Start/stop scheduler")
        print("17. Enable/disable live scheduler monitoring")

        self.separator()

        print("DHW CONTROL")
        print("18. Enable DHW")
        print("19. Disable DHW")
        print("20. Set DHW target temperature")
        print("21. Set DHW enabled state and temperature")

        self.separator()

        print(" 0. Exit")

        self.separator()

    # ------------------------------------------------------------------
    # Heating zones
    # ------------------------------------------------------------------

    def show_zone(self, zone_number: int) -> None:

        section = self.state.get_zone(zone_number)

        self.separator()

        print(f"HEATING ZONE {zone_number}")
        print(f"Available: {section.available}")
        print(f"Last update: {self.format_time(section.last_updated)}")

        zone = section.data

        if zone is None:

            print("No data available.")
            return

        emitter = zone.heating_emitter_type

        if emitter is None:

            emitter_name = "Unknown"

        else:

            emitter_name = getattr(emitter, "name", str(emitter))

        print(f"Enabled: {zone.enabled}")
        print(f"Heating active: {zone.heating_active}")
        print(f"Emitter type: {emitter_name}")

        print(f"Target temperature: {self.format_value(zone.target_temperature)} °C")
        print(f"Measured temperature: {self.format_value(zone.measured_temperature)} °C")
        print(f"Additional temperature 1: {self.format_value(zone.additional_temperature_1)} °C")
        print(f"Additional temperature 2: {self.format_value(zone.additional_temperature_2)} °C")

        curve = self.state.get_heating_curve(zone_number)

        print(f"Heating curve RAW: {self.format_value(curve)}")

        allowed = self.state.get_allowed_heating_curves(zone_number)

        print(f"Allowed heating curves: {allowed}")

        compatible = self.state.is_current_heating_curve_compatible(zone_number)

        print(f"Current curve compatible: {compatible}")

    # ------------------------------------------------------------------
    # DHW state
    # ------------------------------------------------------------------

    def show_dhw(self) -> None:

        section = self.state.dhw

        self.separator()

        print("DOMESTIC HOT WATER")
        print(f"Available: {section.available}")
        print(f"Last update: {self.format_time(section.last_updated)}")

        dhw = section.data

        if dhw is None:

            print("No data available.")
            return

        print(f"Enabled: {dhw.enabled}")
        print(f"Heating active: {dhw.heating_active}")

        print(f"Target temperature: {self.format_value(dhw.target_temperature)} °C")
        print(f"Current temperature: {self.format_value(dhw.current_temperature)} °C")
        print(f"Minimum temperature: {self.format_value(dhw.min_temperature)} °C")
        print(f"Maximum temperature: {self.format_value(dhw.max_temperature)} °C")

    def show_basic_state(self) -> None:

        self.show_zone(1)
        self.show_zone(2)
        self.show_dhw()

        self.separator()

    # ------------------------------------------------------------------
    # DHW control
    # ------------------------------------------------------------------

    def check_dhw_control_available(self) -> bool:
        """Check whether DHW control is currently available."""

        if not self.state.is_ready:

            print("Client is not ready.")
            return False

        if not self.state.dhw.available:

            print("DHW state is not available.")
            return False

        if self.state.dhw.data is None:

            print("No DHW data available.")
            return False

        return True

    async def confirm_dhw_control(self) -> bool:
        """Ask the user to confirm a DHW control operation."""

        answer = await self.read_input("Confirm DHW change (y/N): ")

        if answer.lower() != "y":

            print("Operation cancelled.")
            return False

        return True

    async def read_dhw_temperature(self) -> int | None:
        """Read and validate a requested DHW temperature."""

        if not self.check_dhw_control_available():
            return None

        dhw = self.state.dhw.data

        minimum = dhw.min_temperature
        maximum = dhw.max_temperature

        if minimum is None or maximum is None or not 0 <= minimum <= maximum <= 0xFFFF:

            print("Invalid DHW temperature limits.")
            return None

        value = await self.read_input(
            f"Target temperature [{minimum}-{maximum} °C] "
            f"(Enter = cancel): "
        )

        if not value:
            return None

        try:

            temperature = int(value)

        except ValueError:

            print("Invalid temperature.")
            return None

        if not minimum <= temperature <= maximum:

            print(f"Temperature must be between {minimum} and {maximum} °C.")

            return None

        return temperature

    async def execute_dhw_control(
        self,
        enabled: bool | None = None,
        temperature: int | None = None,
    ) -> None:
        """Execute and display a DHW control operation."""

        if not self.check_dhw_control_available():
            return

        if enabled is None and temperature is None:

            print("No changes requested.")
            return

        session_id = self.state.session_id

        self.separator()

        print("REQUESTED DHW CHANGE")

        if enabled is not None:

            print(f"Enabled: {enabled}")

        else:

            print("Enabled: unchanged")

        if temperature is not None:

            print(f"Target temperature: {temperature} °C")

        else:

            print("Target temperature: unchanged")

        self.separator()

        if not await self.confirm_dhw_control():
            return

        if not self.check_dhw_control_available():
            return

        if self.state.session_id != session_id:

            print("Connection session changed. Operation cancelled.")
            return

        print("\nSending DHW command if required...")
        print("Waiting for confirmation from the heat pump...")

        started = time.monotonic()

        try:

            if enabled is not None and temperature is not None:

                await self.client.set_dhw(enabled, temperature)

            elif enabled is not None:

                await self.client.set_dhw_enabled(enabled)

            elif temperature is not None:

                await self.client.set_dhw_temperature(temperature)

        except Exception:

            elapsed = time.monotonic() - started

            print("\nDHW control failed.")
            print(f"Operation time: {elapsed:.3f} s")

            self.show_dhw()

            raise

        elapsed = time.monotonic() - started

        print("\nDHW operation completed successfully.")

        self.show_dhw()

        print(f"Operation time: {elapsed:.3f} s")

        self.separator()

    async def enable_dhw(self) -> None:
        """Enable domestic hot water."""

        if not self.check_dhw_control_available():
            return

        self.show_dhw()

        await self.execute_dhw_control(enabled=True)

    async def disable_dhw(self) -> None:
        """Disable domestic hot water."""

        if not self.check_dhw_control_available():
            return

        self.show_dhw()

        await self.execute_dhw_control(enabled=False)

    async def set_dhw_temperature(self) -> None:
        """Change DHW target temperature."""

        if not self.check_dhw_control_available():
            return

        self.show_dhw()

        temperature = await self.read_dhw_temperature()

        if temperature is None:

            print("Operation cancelled.")
            return

        await self.execute_dhw_control(temperature=temperature)

    async def set_dhw(self) -> None:
        """Change DHW enabled state and temperature together."""

        if not self.check_dhw_control_available():
            return

        self.show_dhw()

        value = await self.read_input(
            "DHW enabled (1 = enabled, 0 = disabled, Enter = cancel): "
        )

        if not value:

            print("Operation cancelled.")
            return

        if value not in ("0", "1"):

            print("Invalid enabled state.")
            return

        enabled = value == "1"

        temperature = await self.read_dhw_temperature()

        if temperature is None:

            print("Operation cancelled.")
            return

        await self.execute_dhw_control(enabled, temperature)

    # ------------------------------------------------------------------
    # System status
    # ------------------------------------------------------------------

    def show_system_status(self) -> None:

        section = self.state.system_status

        self.separator()

        print("SYSTEM STATUS")
        print(f"Available: {section.available}")
        print(f"Last update: {self.format_time(section.last_updated)}")
        print(f"Last error: {section.last_error or '-'}")

        self.separator()

        print(
            f"{'No.':>4} "
            f"{'Name':<45} "
            f"{'RAW':>8} "
            f"{'Value':>20} "
            f"{'Unit':<8}"
        )

        self.separator()

        for parameter in section.data or ():

            print(
                f"{parameter.index:>4} "
                f"{parameter.name:<45} "
                f"{parameter.raw_value:>8} "
                f"{self.format_value(parameter.value):>20} "
                f"{parameter.unit:<8}"
            )

        self.separator()

    # ------------------------------------------------------------------
    # Module status
    # ------------------------------------------------------------------

    def show_module_status(self) -> None:

        section = self.state.module_status

        self.separator()

        print("MODULE STATUS")
        print(f"Available: {section.available}")
        print(f"Last update: {self.format_time(section.last_updated)}")
        print(f"Last error: {section.last_error or '-'}")

        self.separator()

        print(
            f"{'ID':>6} "
            f"{'Name':<45} "
            f"{'RAW':>8} "
            f"{'Value':>15} "
            f"{'Unit':<8}"
        )

        self.separator()

        for parameter in section.data or ():

            print(
                f"{parameter.id:04X}   "
                f"{parameter.name:<45} "
                f"{parameter.raw_value:>8} "
                f"{self.format_value(parameter.value):>15} "
                f"{parameter.unit:<8}"
            )

        self.separator()

    # ------------------------------------------------------------------
    # Configuration parameters
    # ------------------------------------------------------------------

    def show_parameter_groups(self) -> None:

        self.separator()

        print("PARAMETER GROUPS")

        self.separator()

        print(
            f"{'No.':>4} "
            f"{'Name':<40} "
            f"{'Flags':>6} "
            f"{'Visible':>8} "
            f"{'Available':>10} "
            f"{'Count':>6}"
        )

        self.separator()

        for group in self.state.get_parameter_groups_info():

            flags = (
                f"{group.flags:04X}"
                if group.flags is not None
                else "-"
            )

            print(
                f"{group.number:>4} "
                f"{group.display_name:<40} "
                f"{flags:>6} "
                f"{str(group.is_visible):>8} "
                f"{str(group.available):>10} "
                f"{group.parameter_count:>6}"
            )

        self.separator()

    def show_parameter_group(self, group_index: int) -> None:

        group = self.state.get_parameter_group_info(group_index)

        self.separator()

        print(f"GROUP {group.number:02d}: {group.display_name}")
        print(f"Available: {group.available}")
        print(f"Visible: {group.is_visible}")
        print(f"Last update: {self.format_time(group.last_updated)}")
        print(f"Parameters: {group.parameter_count}")
        print(f"Visible parameters: {group.visible_parameter_count}")
        print(f"Last error: {group.last_error or '-'}")

        self.separator()

        print(
            f"{'No.':>3} "
            f"{'ID':>4} "
            f"{'Name':<40} "
            f"{'Value':>15} "
            f"{'Min':>8} "
            f"{'Max':>8} "
            f"{'Unit':<5} "
            f"{'RO':>3} "
            f"{'Vis':>3}"
        )

        self.separator()

        for parameter in group.parameters:

            print(
                f"{parameter.index:>3} "
                f"{parameter.id:04X} "
                f"{parameter.name:<40} "
                f"{self.format_value(parameter.value):>15} "
                f"{self.format_value(parameter.min_value):>8} "
                f"{self.format_value(parameter.max_value):>8} "
                f"{parameter.unit:<5} "
                f"{'Y' if parameter.is_read_only else 'N':>3} "
                f"{'Y' if parameter.is_visible else 'N':>3}"
            )

        self.separator()

    async def select_parameter_group(self) -> int | None:

        self.show_parameter_groups()

        value = await self.read_input("Enter group number (0 = cancel): ")

        try:

            number = int(value)

        except ValueError:

            print("Invalid group number.")
            return None

        if number == 0:
            return None

        group_index = number - 1

        indexes = {
            group.index
            for group in self.state.get_parameter_groups_info()
        }

        if group_index not in indexes:

            print("Group does not exist.")
            return None

        return group_index

    # ------------------------------------------------------------------
    # Manual refresh
    # ------------------------------------------------------------------

    async def read_system_status(self) -> None:

        print("\nReading system status...")

        started = time.monotonic()

        await self.client.read_system_status()

        elapsed = time.monotonic() - started

        self.show_system_status()

        print(f"Request time: {elapsed:.3f} s")

    async def read_module_status(self) -> None:

        print("\nReading module status...")

        started = time.monotonic()

        await self.client.read_module_status()

        elapsed = time.monotonic() - started

        self.show_module_status()

        print(f"Request time: {elapsed:.3f} s")

    async def read_parameter_group(self) -> None:

        group_index = await self.select_parameter_group()

        if group_index is None:
            return

        print(f"\nReading group {group_index + 1:02d}...")

        started = time.monotonic()

        await self.client.read_parameter_group(group_index)

        elapsed = time.monotonic() - started

        self.show_parameter_group(group_index)

        print(f"Request time: {elapsed:.3f} s")

    async def show_cached_parameter_group(self) -> None:

        group_index = await self.select_parameter_group()

        if group_index is not None:

            self.show_parameter_group(group_index)

    # ------------------------------------------------------------------
    # Queue diagnostics
    # ------------------------------------------------------------------

    def show_queue_statistics(self) -> None:

        queue = self.client.queue
        statistics = queue.statistics

        self.separator()

        print("REQUEST QUEUE")

        self.separator()

        print(f"Running: {queue.is_running}")
        print(f"Busy: {queue.is_busy}")
        print(f"Idle: {queue.is_idle}")
        print(f"Pending: {queue.pending_count}")

        print()

        print(f"Submitted: {statistics.submitted}")
        print(f"Completed: {statistics.completed}")
        print(f"Failed: {statistics.failed}")
        print(f"Cancelled: {statistics.cancelled}")
        print(f"Timed out: {statistics.timed_out}")
        print(f"Deduplicated: {statistics.deduplicated}")

        print()

        active = queue.active_request

        if active is not None:

            print(f"Active: {active.name} (priority {int(active.priority)})")

        else:

            print("Active: None")

        print("\nPending requests:")

        for request in queue.pending_requests:

            print(f"  {request.name} (priority {int(request.priority)})")

        self.separator()

    # ------------------------------------------------------------------
    # Connection diagnostics
    # ------------------------------------------------------------------

    def show_connection_information(self) -> None:

        self.separator()

        print("CONNECTION INFORMATION")

        self.separator()

        print(f"Status: {self.state.connection_status.value.upper()}")
        print(f"Session ID: {self.state.session_id}")
        print(f"Connected: {self.state.is_connected}")
        print(f"Ready: {self.state.is_ready}")
        print(f"TCP connected: {self.client.device.is_connected}")
        print(f"Communication running: {self.client.device.is_communication_running}")

        print(f"Connected at: {self.format_time(self.state.connected_at)}")
        print(f"Disconnected at: {self.format_time(self.state.disconnected_at)}")
        print(f"Last error: {self.state.last_connection_error or '-'}")

        self.separator()

    # ------------------------------------------------------------------
    # Dictionary diagnostics
    # ------------------------------------------------------------------

    def show_dictionary_information(self) -> None:

        resolver = self.client.resolver

        if resolver is None:

            print("Dictionary not loaded.")
            return

        dictionary = resolver.dictionary

        self.separator()

        print("DICTIONARY INFORMATION")

        self.separator()

        print(f"Device ID: {dictionary.device_id}")
        print(f"Model ID: {dictionary.model_id or '-'}")
        print(f"Firmware: {dictionary.firmware_version or '-'}")
        print(f"Language: {dictionary.language or '-'}")

        print(f"Created: {self.format_time(dictionary.created_at)}")
        print(f"Updated: {self.format_time(dictionary.updated_at)}")

        configuration = dictionary.configuration

        print(f"Configuration groups: {len(configuration.configuration.groups)}")
        print(f"Cached parameter groups: {len(configuration.parameter_groups)}")

        print(
            f"Cached parameter definitions: "
            f"{sum(len(group) for group in configuration.parameter_groups.values())}"
        )

        print(
            f"Configuration enum dictionaries: "
            f"{len(configuration.configuration.enum_dictionaries)}"
        )

        print()

        print("Dictionary file:")
        print(self.client.dictionary_storage.file_path)

        print()

        print("Overrides file:")
        print(self.client.overrides_storage.file_path)

        self.separator()

    # ------------------------------------------------------------------
    # Live state monitoring
    # ------------------------------------------------------------------

    def toggle_live_monitoring(self) -> None:

        self.live_monitoring = not self.live_monitoring

        print(f"\nLive monitoring: {'ON' if self.live_monitoring else 'OFF'}")

    # ------------------------------------------------------------------
    # Scheduler diagnostics
    # ------------------------------------------------------------------

    def show_scheduler_information(self) -> None:

        self.separator()

        print("SCHEDULER INFORMATION")
        print(f"Running: {self.scheduler.is_running}")
        print(f"Client ready: {self.state.is_ready}")

        for info in self.scheduler.get_all_refresh_info():

            if not self.scheduler.is_running:

                status = "STOPPED"

            elif not info.enabled:

                status = "DISABLED"

            elif not self.state.is_ready:

                status = "PAUSED"

            elif info.in_progress:

                status = "QUEUED / RUNNING"

            elif info.seconds_until_refresh is not None:

                status = f"{info.seconds_until_refresh:.1f} s"

            else:

                status = "WAITING"

            print(f"\n{info.section}: {status}")
            print(f"  Interval: {info.interval:g} s")
            print(f"  Last attempt: {self.format_time(info.last_attempt)}")
            print(f"  Last success: {self.format_time(info.last_success)}")
            print(f"  Last error: {info.last_error or '-'}")

        self.separator()

    async def change_scheduler_intervals(self) -> None:

        config = self.scheduler.config
        values = []

        for name, current in (
            ("System status", config.system_status_interval),
            ("Module status", config.module_status_interval),
            ("Group 01", config.main_parameters_interval),
        ):

            value = await self.read_input(
                f"{name} interval [{current:g} s] "
                f"(0 = disabled, Enter = keep): "
            )

            try:

                values.append(float(value) if value else current)

            except ValueError:

                print("Invalid interval. Configuration unchanged.")
                return

        try:

            config = HeatmiSchedulerConfig(*values)

        except ValueError as error:

            print(f"Configuration unchanged: {error}")
            return

        self.scheduler.update_config(config)

        self.show_scheduler_information()

    async def toggle_scheduler(self) -> None:

        if self.scheduler.is_running:

            await self.scheduler.stop()

        else:

            await self.scheduler.start()

        self.show_scheduler_information()

    async def monitor_scheduler(self) -> None:

        while True:

            self.show_scheduler_information()

            await asyncio.sleep(5)

    async def stop_scheduler_monitor(self) -> None:

        if self.scheduler_monitor is not None:

            self.scheduler_monitor.cancel()

            await asyncio.gather(self.scheduler_monitor, return_exceptions=True)

            self.scheduler_monitor = None

    async def toggle_scheduler_monitor(self) -> None:

        if self.scheduler_monitor is None:

            self.scheduler_monitor = asyncio.create_task(self.monitor_scheduler())

            print("Scheduler monitoring enabled (every 5 seconds).")

        else:

            await self.stop_scheduler_monitor()

            print("Scheduler monitoring disabled.")

    # ------------------------------------------------------------------
    # Client restart test
    # ------------------------------------------------------------------

    async def test_client_restart(self) -> None:

        self.separator()

        print("CLIENT RESTART TEST")

        previous_session = self.state.session_id

        print(f"Previous session: {previous_session}")
        print("Stopping client...")

        await self.client.stop()

        print(f"TCP connected: {self.client.device.is_connected}")

        print(f"Available groups after stop: {self.state.available_parameter_group_count}")
        print(f"Cached parameters after stop: {self.state.parameter_count}")

        await asyncio.sleep(2)

        print("\nStarting client...")

        started = time.monotonic()

        await self.client.start()

        await self.wait_until_ready()

        elapsed = time.monotonic() - started

        print("\nClient restart completed.")

        print(f"Previous session: {previous_session}")
        print(f"Current session: {self.state.session_id}")
        print(f"Restart time: {elapsed:.3f} s")

        print(f"Available groups: {self.state.available_parameter_group_count}")
        print(f"Available parameters: {self.state.available_parameter_count}")

        if self.state.session_id > previous_session:

            print("New session test: PASSED")

        else:

            print("New session test: FAILED")

        self.separator()

    # ------------------------------------------------------------------
    # Main application loop
    # ------------------------------------------------------------------

    async def run(self) -> None:

        self.state.add_callback(self.changed)

        try:

            print("\nStarting Heatmi client...")

            await self.client.start()
            await self.scheduler.start()

            try:

                await self.wait_until_ready()

            except TimeoutError:

                print(
                    "\nInitial synchronization timeout. "
                    "The client will continue running."
                )

            while True:

                print()

                self.show_menu()

                option = await self.read_input("Select option: ")

                if option == "0":
                    break

                try:

                    if option == "1":

                        self.show_basic_state()

                    elif option == "2":

                        await self.read_system_status()

                    elif option == "3":

                        await self.read_module_status()

                    elif option == "4":

                        await self.read_parameter_group()

                    elif option == "5":

                        self.show_parameter_groups()

                    elif option == "6":

                        self.show_queue_statistics()

                    elif option == "7":

                        self.show_connection_information()

                    elif option == "8":

                        self.toggle_live_monitoring()

                    elif option == "9":

                        await self.test_client_restart()

                    elif option == "10":

                        self.show_dictionary_information()

                    elif option == "11":

                        self.show_system_status()

                    elif option == "12":

                        self.show_module_status()

                    elif option == "13":

                        await self.show_cached_parameter_group()

                    elif option == "14":

                        self.show_scheduler_information()

                    elif option == "15":

                        await self.change_scheduler_intervals()

                    elif option == "16":

                        await self.toggle_scheduler()

                    elif option == "17":

                        await self.toggle_scheduler_monitor()

                    elif option == "18":

                        await self.enable_dhw()

                    elif option == "19":

                        await self.disable_dhw()

                    elif option == "20":

                        await self.set_dhw_temperature()

                    elif option == "21":

                        await self.set_dhw()

                    else:

                        print("Invalid option.")

                except Exception as error:

                    print(f"\nOperation failed: {type(error).__name__}: {error}")

                if not self.live_monitoring and self.scheduler_monitor is None:

                    await self.read_input("\nPress Enter to continue...")

        finally:

            self.live_monitoring = False

            self.state.remove_callback(self.changed)

            print("\nStopping Heatmi client...")

            try:

                await self.stop_scheduler_monitor()
                await self.scheduler.stop()

            finally:

                await self.client.stop()

            print("Client stopped.")
            print("TCP connection closed.")


# ----------------------------------------------------------------------
# Application entry point
# ----------------------------------------------------------------------


async def main() -> None:

    ip = input("Pump IP [192.168.50.202]: ").strip() or "192.168.50.202"

    device_id = input("Device ID: ").strip()

    local_key = getpass.getpass("Local key: ")

    folder = Path("data") / "client_test"

    device = TuyaDevice33(ip, device_id, local_key)

    dictionary_storage = HeatmiJsonDictionaryStorage(
        folder / "dictionary.json", device_id
    )

    overrides_storage = HeatmiJsonDictionaryOverridesStorage(
        folder / "overrides.json", device_id
    )

    client = HeatmiClient(device, dictionary_storage, overrides_storage)

    console = HeatmiClientTest(client)

    await console.run()


if __name__ == "__main__":

    logging.basicConfig(level=logging.INFO)

    try:

        asyncio.run(main())

    except KeyboardInterrupt:

        print("\nTest interrupted.")