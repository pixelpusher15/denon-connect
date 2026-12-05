"""Diagnostics: full parsed state, device info and unknown lines, with identity redacted."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from . import DenonConfigEntry

# Identity, and names the owner chose: renamed sources (SSFUN), quick select
# names (SSQSNZMA) and lines the parser didn't recognise, which could hold any
# of these.
TO_REDACT = {
    CONF_HOST,
    "mac",
    "serial",
    "friendly_name",
    "unique_id",
    "SSFUN",
    "SSQSNZMA",
    "unknown_lines",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DenonConfigEntry
) -> dict[str, Any]:
    data = entry.runtime_data
    info = asdict(data.info)
    info["capabilities"] = sorted(info["capabilities"])
    return async_redact_data(
        {
            "entry": dict(entry.data),
            "device": info,
            "connected": data.receiver.connected,
            "state": data.receiver.state.snapshot(),
            "heos": {
                "available": data.heos.available,
                "pid": data.heos.pid,
                "now_playing": asdict(data.heos.now_playing),
            },
        },
        TO_REDACT,
    )
