
"""Common fixtures for Home Assistant integration tests."""

from unittest.mock import AsyncMock

import pytest

from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT

from custom_components.heatmi_local.const import (
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
)
from custom_components.heatmi_local.heatmi.client import HeatmiClient
from custom_components.heatmi_local.heatmi.scheduler import HeatmiScheduler


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations in Home Assistant."""


@pytest.fixture
def device_data():
    """Return sample heat pump connection details."""

    return {
        CONF_NAME: "Heatmi Test",
        CONF_HOST: "192.168.1.100",
        CONF_DEVICE_ID: "heatmi-test-001",
        CONF_LOCAL_KEY: "0123456789abcdef",
        CONF_PORT: 6668,
    }


@pytest.fixture
def runtime_mocks(monkeypatch):
    """Prevent real network communication during runtime tests."""

    client_start = AsyncMock()
    client_stop = AsyncMock()

    scheduler_start = AsyncMock()
    scheduler_stop = AsyncMock()

    monkeypatch.setattr(HeatmiClient, "start", client_start)
    monkeypatch.setattr(HeatmiClient, "stop", client_stop)

    monkeypatch.setattr(HeatmiScheduler, "start", scheduler_start)
    monkeypatch.setattr(HeatmiScheduler, "stop", scheduler_stop)

    return {
        "client_start": client_start,
        "client_stop": client_stop,
        "scheduler_start": scheduler_start,
        "scheduler_stop": scheduler_stop,
    }
