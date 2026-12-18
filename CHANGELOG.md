# Changelog
## [0.1.2] - 2026-12-18

### Security

- Mask the Tuya local key during initial integration setup using a password selector.

### Tests

- Added regression tests for password selectors in initial setup and reconfiguration forms.

## [0.1.1] - Initial public release

The first public release of the Heatmi Local integration for Home Assistant.

### Features

- Local communication with the heat pump using the Tuya 3.3 protocol.
- Monitoring and control of heating zones and domestic hot water (DHW).
- Heating curve support.
- Defrost monitoring.
- Reading heat pump operating and configuration parameters.
- Dedicated control panel and thermostat cards.
- Configurable temperature shortcuts.
- User dictionary editor with import and export support.
- Configurable polling intervals.
- Automatic reconnection and data synchronization.
- Connection settings can be changed without removing the integration.
- Support for multiple heat pumps.
- Extended diagnostics.
- English and Polish language support.
- Light and dark theme support.
- Installation and updates through HACS / Marketplace.

### Requirements

- Home Assistant 2026.1.0 or later.
- A compatible Heatmi heat pump.

### License

GNU General Public License v3.0 (GPL-3.0-only).
