# Disclaimer

Heatmi Local is an independent, unofficial integration for Home Assistant. The project is not affiliated with, authorized, supported or sponsored by the manufacturer of Heatmi heat pumps or Tuya.

Product names and trademarks belong to their respective owners and are used solely to identify compatible devices.

---

![Heatmi Local](custom_components/heatmi_local/brand/logo.png)

[Polski](README_PL.md)

## About the project

Heatmi Local is an integration for monitoring and controlling Heatmi heat pumps locally using Home Assistant.

Communication takes place directly over the local network, without requiring the Tuya cloud during normal operation.

## Key features

- Local communication with the heat pump.
- Monitoring and control of heating zones and domestic hot water (DHW).
- Heating curve support.
- Defrost monitoring.
- Access to heat pump operating and configuration parameters.
- Dedicated control panel and thermostat cards.
- Configurable temperature shortcuts.
- Custom parameter names and import/export of user dictionaries.
- Configurable polling intervals.
- Automatic connection recovery.
- Support for multiple heat pumps.
- Detailed diagnostics.
- Polish and English language support.

## Requirements

- Home Assistant 2026.1.0 or later.
- A compatible Heatmi heat pump using the Tuya 3.3 protocol.
- Network access to the device over the local network.
- The device's IP address, Device ID and Local Key.

Assigning a fixed IP address to the heat pump using a DHCP reservation in your router is recommended.

## Compatibility

The integration was developed for Heatmi heat pumps. Available features and parameters may vary depending on the device model, controller firmware version and heating system configuration.

## Installation

### Marketplace (Home Assistant 2026.11 and later)

Once the first public release is available:

1. Go to **Settings → Marketplace** and select **Add from link**.
2. Connect your GitHub account if prompted and enter the repository URL below.
3. Open Heatmi Local, install it and restart Home Assistant.

### HACS (Home Assistant 2026.1–2026.10)

1. In HACS, add the repository below as a custom repository, selecting the **Integration** category.
2. Download Heatmi Local and restart Home Assistant.

Repository URL:

https://github.com/PrzemekZA/HeatmiLocal

Heatmi Local is not yet listed in the default catalog. Use the custom repository installation method after the first public release.

See the [Marketplace documentation](https://www.home-assistant.io/integrations/marketplace/) or the [HACS documentation](https://hacs.xyz/).

### Manual installation

1. Download the integration from the GitHub repository.
2. Copy the `heatmi_local` directory into the `custom_components` directory in Home Assistant.
3. Restart Home Assistant.

## Obtaining the Device ID and Local Key

Local communication with the heat pump requires a device identifier (Device ID) and a local encryption key (Local Key).

These credentials can be obtained through the Tuya Developer Platform.

1. Make sure your heat pump has been added to the Tuya Smart or Smart Life app.
2. Create an account on the [Tuya Developer Platform](https://iot.tuya.com/).
3. Create a Smart Home project and select the data center that matches your account region.
4. Link your Tuya Smart or Smart Life app account to the project using the QR code.
5. Find the heat pump in the device list and copy its Device ID.
6. In API Explorer, use Query Device Details (or Query Device Details in Bulk) to retrieve the device information, including the `local_key` field.

Detailed instructions:

- [Tuya – Smart Home project configuration](https://developer.tuya.com/en/docs/iot/Platform_Configuration_smarthome?id=Kamcgamwoevrx)
- [Tuya – device information API reference (Get device details)](https://developer.tuya.com/en/docs/cloud/device-management?id=K9g6rfntdz78a)
- [Tuya Local – guide to manually obtaining the Device ID and Local Key](https://github.com/make-all/tuya-local/blob/main/DEVICE_DETAILS.md)

Alternatively, you can use [TinyTuya](https://github.com/jasonacox/tinytuya) to retrieve device identifiers and local keys for devices linked to your Tuya account.

Access to Tuya cloud services is required to obtain these credentials using this method, but is not required during normal operation of the integration.

Re-pairing the heat pump with the Tuya app may change its Local Key.

**The Local Key is confidential and should not be shared with third parties.**

## Configuration

Go to **Settings → Devices & services → Add integration** and search for **Heatmi Local**.

Enter the following information:

| Parameter | Description |
|---|---|
| Device name | Name displayed in Home Assistant |
| IP address | Local IP address of the heat pump |
| Device ID | Tuya device identifier |
| Local Key | Tuya local encryption key |
| TCP port | Defaults to 6668 |

After confirming the configuration, the integration automatically starts synchronizing data with the heat pump.

Connection settings can be changed later without removing the integration.

## Control panel

Heatmi Local provides a dedicated panel accessible from the Home Assistant sidebar for convenient monitoring and control of the heating system.

Thermostat cards can also be added to your own Home Assistant dashboards.

## Settings

The integration settings panel allows you to:

- change data polling intervals,
- customize parameter names and dictionary values,
- import and export the user dictionary.

The device's original dictionary data remains unchanged.

## Reporting issues and suggestions

Report bugs, suggestions and feature requests through [GitHub Issues](https://github.com/PrzemekZA/HeatmiLocal/issues).

When reporting a problem, please provide your heat pump model, Home Assistant version, integration version and the relevant diagnostics report.

**Do not publish your Local Key or other confidential credentials.**

## License

The software is licensed under the [GNU General Public License version 3 (GPL-3.0-only)](LICENSE).

Use, modification and redistribution, including commercial use, are permitted under the terms of this license. Distributed modified versions must comply with the GPLv3 source code and licensing requirements.
