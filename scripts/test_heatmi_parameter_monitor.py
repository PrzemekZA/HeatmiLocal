"""Monitor spontaneous Heatmi configuration parameter reports."""

import asyncio
import base64
import getpass
import logging
import time

from datetime import datetime
from pathlib import Path

from custom_components.heatmi_local.heatmi.device import TuyaDevice33


class HeatmiParameterMonitor:
    """Passive monitor of Heatmi configuration parameter reports."""

    RESPONSE_TYPES = {
        0x01: "Group names",
        0x02: "Group flags",
        0x03: "Enumeration dictionary",
        0x04: "Parameter names",
        0x05: "Parameter values",
        0x06: "Module status definitions",
        0x07: "Module status values",
        0x0B: "System status definitions",
        0x0C: "System status values",
        0x0D: "System status enumeration",
        0x0E: "Additional module data",
    }

    def __init__(self, device: TuyaDevice33, log_path: Path) -> None:

        self.device = device
        self.log_path = log_path

        self.started = time.monotonic()

        self.stop_event = asyncio.Event()

        self.packet_count = 0
        self.response_count = 0
        self.parameter_report_count = 0

        self.dps_counts = {}
        self.transactions = {}

        self.log_file = None

    @staticmethod
    def separator() -> str:

        return "=" * 100

    def write_log(self, message: str, show_console: bool = True) -> None:

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

        elapsed = time.monotonic() - self.started

        line = f"[{timestamp}] [+{elapsed:10.3f}s] {message}"

        if show_console:

            print(line, flush=True)

        if self.log_file is not None:

            self.log_file.write(line + "\n")
            self.log_file.flush()

    def on_error(self, error: Exception) -> None:
        """Handle communication errors."""

        self.write_log(
            f"COMMUNICATION ERROR: {type(error).__name__}: {error}"
        )

        self.stop_event.set()

    def on_dps(self, response: dict) -> None:
        """Process incoming DPS reports without sending requests."""

        self.response_count += 1

        for key, value in response.get("dps", {}).items():

            try:

                dps_id = int(key)

            except (ValueError, TypeError):

                continue

            self.dps_counts[dps_id] = self.dps_counts.get(dps_id, 0) + 1

            if not 118 <= dps_id <= 123:

                continue

            if not isinstance(value, str):

                self.write_log(f"DPS {dps_id}: unexpected value type")
                continue

            try:

                data = base64.b64decode(value, validate=True)

            except (ValueError, TypeError):

                self.write_log(f"DPS {dps_id}: invalid Base64 data")
                continue

            self.packet_count += 1

            self.process_packet(dps_id, data)

    def process_packet(self, dps_id: int, data: bytes) -> None:
        """Display and record a configuration response page."""

        self.write_log(self.separator())

        self.write_log(f"RECEIVED DPS {dps_id}")
        self.write_log(f"Packet number: {self.packet_count}")
        self.write_log(f"Data length: {len(data)} bytes")

        if len(data) < 9:

            self.write_log("Packet too short.")
            self.write_log(f"RAW HEX: {data.hex(' ').upper()}")

            return

        transaction_id = int.from_bytes(data[0:4], "big")

        total_pages = data[4]
        page_index = data[5]
        response_type = data[6]

        response_name = self.RESPONSE_TYPES.get(
            response_type, "Unknown response type"
        )

        self.write_log(f"Transaction ID: 0x{transaction_id:08X}")

        self.write_log(
            f"Response type: 0x{response_type:02X} ({response_name})"
        )

        self.write_log(f"Total pages: {total_pages}")
        self.write_log(f"Page index: {page_index}")

        if total_pages == 0 or page_index >= total_pages:

            self.write_log("Invalid or inactive response page.")
            self.write_log(f"RAW HEX: {data.hex(' ').upper()}")

            return

        if response_type == 0x05:

            self.parameter_report_count += 1

            self.process_parameter_values(
                transaction_id,
                total_pages,
                page_index,
                data,
            )

        elif response_type == 0x04:

            group_index = data[7]
            parameter_count = data[8]

            self.write_log(f"Group index: {group_index}")
            self.write_log(f"Group number: {group_index + 1:02d}")
            self.write_log(f"Parameters on page: {parameter_count}")

        self.write_log(f"RAW HEX: {data.hex(' ').upper()}")

        self.write_log(self.separator())

    def process_parameter_values(
        self,
        transaction_id: int,
        total_pages: int,
        page_index: int,
        data: bytes,
    ) -> None:
        """Decode parameter value records from a type 0x05 page."""

        group_index = data[7]
        parameter_count = data[8]

        self.write_log(f"Group index: {group_index}")
        self.write_log(f"Group number: {group_index + 1:02d}")
        self.write_log(f"Parameters on page: {parameter_count}")

        expected_length = 9 + parameter_count * 10

        if len(data) < expected_length:

            self.write_log(
                f"Invalid parameter data length. "
                f"Expected at least {expected_length} bytes."
            )

            return

        parameters = {}

        for index in range(parameter_count):

            offset = 9 + index * 10

            record = data[offset:offset + 10]

            parameter_id = int.from_bytes(record[0:2], "big")
            parameter_format = int.from_bytes(record[2:4], "big")

            raw_value = int.from_bytes(record[4:6], "big")
            raw_maximum = int.from_bytes(record[6:8], "big")
            raw_minimum = int.from_bytes(record[8:10], "big")

            parameters[parameter_id] = raw_value

            marker = ""

            if parameter_id == 0x01B5:

                marker = " <-- ZONE 1 HEATING CURVE"

            elif parameter_id == 0x01B7:

                marker = " <-- ZONE 2 HEATING CURVE"

            self.write_log(
                f"  ID=0x{parameter_id:04X} "
                f"FORMAT=0x{parameter_format:04X} "
                f"VALUE={raw_value:5d} "
                f"MIN={raw_minimum:5d} "
                f"MAX={raw_maximum:5d}"
                f"{marker}"
            )

        self.track_transaction(
            transaction_id,
            group_index,
            total_pages,
            page_index,
            parameters,
        )

    def track_transaction(
        self,
        transaction_id: int,
        group_index: int,
        total_pages: int,
        page_index: int,
        parameters: dict,
    ) -> None:
        """Track received pages belonging to a parameter group report."""

        key = (transaction_id, group_index)

        transaction = self.transactions.get(key)

        if transaction is None:

            transaction = {
                "total_pages": total_pages,
                "pages": {},
                "first_received": time.monotonic(),
                "completed": False,
            }

            self.transactions[key] = transaction

        elif transaction["total_pages"] != total_pages:

            self.write_log("WARNING: Transaction page count changed.")

            return

        if transaction["completed"]:

            self.write_log(
                "WARNING: Additional page received for an already "
                "completed transaction."
            )

            return

        pages = transaction["pages"]

        if page_index in pages:

            self.write_log(f"Duplicate page: {page_index}")

            if pages[page_index] != parameters:

                self.write_log("WARNING: Duplicate page contains different values.")

            return

        pages[page_index] = parameters

        received_pages = sorted(pages)

        unique_parameters = {
            parameter_id
            for page in pages.values()
            for parameter_id in page
        }

        self.write_log(
            f"Transaction progress: "
            f"{len(received_pages)}/{total_pages} pages"
        )

        self.write_log(f"Received page indexes: {received_pages}")
        self.write_log(f"Unique parameters received: {len(unique_parameters)}")

        if set(received_pages) != set(range(total_pages)):

            return

        transaction["completed"] = True

        elapsed = time.monotonic() - transaction["first_received"]

        self.write_log(self.separator())

        self.write_log("ALL DECLARED TRANSACTION PAGES RECEIVED")

        self.write_log(f"Transaction ID: 0x{transaction_id:08X}")
        self.write_log(f"Group number: {group_index + 1:02d}")
        self.write_log(f"Pages: {total_pages}")
        self.write_log(f"Unique parameters: {len(unique_parameters)}")
        self.write_log(f"Page collection time: {elapsed:.3f} s")

        if group_index == 0:

            expected_parameters = 45

            self.write_log(
                f"Previously observed group 01 size: "
                f"{expected_parameters} parameters"
            )

            if len(unique_parameters) == expected_parameters:

                self.write_log(
                    "Parameter count matches the previously observed group size."
                )

            else:

                self.write_log(
                    "Parameter count differs from the previously observed group size."
                )

        self.write_log(self.separator())

    def show_summary(self) -> None:
        """Display monitoring statistics."""

        elapsed = time.monotonic() - self.started

        self.write_log(self.separator())

        self.write_log("MONITORING SUMMARY")

        self.write_log(f"Monitoring time: {elapsed:.3f} s")
        self.write_log(f"Total DPS responses: {self.response_count}")
        self.write_log(f"DPS 118-123 packets: {self.packet_count}")
        self.write_log(f"Parameter value pages: {self.parameter_report_count}")

        self.write_log("Received DPS counters:")

        for dps_id, count in sorted(self.dps_counts.items()):

            self.write_log(f"  DPS {dps_id}: {count}")

        self.write_log("Parameter transactions:")

        for (transaction_id, group_index), transaction in self.transactions.items():

            self.write_log(
                f"  TX=0x{transaction_id:08X} "
                f"GROUP={group_index + 1:02d} "
                f"PAGES={len(transaction['pages'])}/{transaction['total_pages']} "
                f"COMPLETE={transaction['completed']}"
            )

        self.write_log(self.separator())

    async def run(self) -> None:
        """Start passive monitoring until interrupted."""

        self.log_path.parent.mkdir(parents=True, exist_ok=True)

        self.log_file = self.log_path.open("w", encoding="utf-8")

        self.device.add_dps_callback(self.on_dps)
        self.device.add_error_callback(self.on_error)

        try:

            self.write_log(self.separator())

            self.write_log("HEATMI PASSIVE PARAMETER MONITOR")
            self.write_log(f"Log file: {self.log_path.resolve()}")

            self.write_log("No DPS query requests will be sent.")
            self.write_log("No parameter write commands will be sent.")
            self.write_log("Only automatic Tuya heartbeats are enabled.")

            self.write_log(self.separator())

            self.write_log("Connecting to heat pump...")

            await self.device.connect(timeout=3)

            await self.device.start_communication()

            self.write_log("Connected.")
            self.write_log("Waiting for spontaneous DPS reports.")
            self.write_log("Press Ctrl+C to stop monitoring.")

            await self.stop_event.wait()

        finally:

            self.write_log("Stopping monitor...")

            try:

                await self.device.disconnect()

            finally:

                self.device.remove_dps_callback(self.on_dps)
                self.device.remove_error_callback(self.on_error)

                self.show_summary()

                self.write_log("TCP connection closed.")
                self.write_log(f"Log saved: {self.log_path.resolve()}")

                self.log_file.close()

                self.log_file = None


async def main() -> None:

    ip_address = input(
        "Pump IP [192.168.50.202]: "
    ).strip() or "192.168.50.202"

    device_id = input("Device ID: ").strip()

    local_key = getpass.getpass("Local key: ")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    log_path = (
        Path("data")
        / "parameter_monitor"
        / f"parameter_monitor_{timestamp}.log"
    )

    device = TuyaDevice33(
        ip_address,
        device_id,
        local_key,
    )

    monitor = HeatmiParameterMonitor(device, log_path)

    await monitor.run()


if __name__ == "__main__":

    logging.basicConfig(level=logging.INFO)

    try:

        asyncio.run(main())

    except KeyboardInterrupt:

        print("\nMonitoring stopped by user.")