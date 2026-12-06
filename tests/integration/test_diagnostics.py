"""Diagnostics carry the full state with the receiver's identity redacted."""

from __future__ import annotations

import json
from pathlib import Path

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.denon_connect.diagnostics import async_get_config_entry_diagnostics

COMPONENT = Path(__file__).resolve().parents[2] / "custom_components" / "denon_connect"


async def test_diagnostics_redact_identity(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["entry"]["host"] == "**REDACTED**"
    assert result["device"]["mac"] == "**REDACTED**"
    assert result["device"]["serial"] == "**REDACTED**"
    assert result["device"]["model"] == "AVR-X3700H"
    assert "DynamicEq" in result["device"]["capabilities"]
    assert result["connected"] is True
    assert set(result["heos"]) == {"available", "pid", "now_playing"}
    assert result["state"]["zones"]["main"]["MV"] == "26"
    assert result["device"]["friendly_name"] == "**REDACTED**"
    # Names the owner chose, and lines that could hold anything.
    main = result["state"]["zones"]["main"]
    assert main["SSFUN"] == "**REDACTED**"
    assert main["SSQSNZMA"] == "**REDACTED**"
    assert result["state"]["unknown_lines"] == "**REDACTED**"
    text = json.dumps(result)
    assert "02:00:00:00:00:01" not in text
    assert "192.0.2.10" not in text
    assert "Renamed" not in text


def test_translations_match_strings() -> None:
    strings = json.loads((COMPONENT / "strings.json").read_text("utf8"))
    english = json.loads((COMPONENT / "translations" / "en.json").read_text("utf8"))
    assert strings == english
