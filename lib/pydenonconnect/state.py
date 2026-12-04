"""Receiver state built from parsed events.

The receiver re-sends whole lists every few seconds while a source plays
(docs/PROTOCOL.md section 6), so applying an event reports a change only when
a value actually differs.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .parser import Event, Kind, Zone, op_entry
from .protocol import volume_to_db

UNKNOWN_LINES_KEPT = 200


@dataclass(frozen=True, slots=True)
class Change:
    """A value that changed. `key` is empty for scalar codes."""

    zone: Zone
    code: str
    key: str = ""


@dataclass(frozen=True, slots=True)
class SoundMode:
    """One entry of the receiver's sound mode list (OPSML or OPSMLALL)."""

    group: str  # MOV, MUS, GAM or PUR; empty for OPSML
    index: int
    selected: bool
    name: str


class State:
    """Everything the receiver has reported, by zone and code."""

    def __init__(self) -> None:
        self._scalars: dict[tuple[Zone, str], str] = {}
        self._maps: dict[tuple[Zone, str], dict[str, str]] = {}
        self._seen: dict[tuple[Zone, str], set[str]] = {}
        self.unknown_lines: deque[str] = deque(maxlen=UNKNOWN_LINES_KEPT)

    def apply(self, event: Event) -> list[Change]:
        """Apply one event and return what changed."""
        if event.code is None:
            self.unknown_lines.append(event.raw)
            return []
        slot = (event.zone, event.code)
        if event.kind is Kind.SCALAR:
            if self._scalars.get(slot) == event.value:
                return []
            self._scalars[slot] = event.value
            return [Change(event.zone, event.code)]
        values = self._maps.setdefault(slot, {})
        if event.end:
            return self._end_list(slot, values)
        if event.kind is Kind.LIST:
            self._seen.setdefault(slot, set()).add(event.key)
        if values.get(event.key) == event.value:
            return []
        values[event.key] = event.value
        return [Change(event.zone, event.code, event.key)]

    def _end_list(self, slot: tuple[Zone, str], values: dict[str, str]) -> list[Change]:
        """Drop keys the list didn't include this time, such as SW2 on a one-sub preset."""
        seen = self._seen.pop(slot, set())
        if not seen:
            return []
        gone = [key for key in values if key not in seen]
        for key in gone:
            del values[key]
        return [Change(slot[0], slot[1], key) for key in gone]

    def reset_partial_lists(self) -> None:
        """Forget lists in progress, for example after the connection drops."""
        self._seen.clear()

    def get(self, code: str, zone: Zone = Zone.MAIN) -> str | None:
        """Return a scalar value, or None if the receiver hasn't reported it."""
        return self._scalars.get((zone, code))

    def get_map(self, code: str, zone: Zone = Zone.MAIN) -> dict[str, str]:
        """Return a copy of a keyed code's values."""
        return dict(self._maps.get((zone, code), {}))

    def snapshot(self) -> dict[str, object]:
        """Return everything known, as plain data for diagnostics."""
        zones: dict[str, dict[str, object]] = {}
        for (zone, code), value in sorted(self._scalars.items()):
            zones.setdefault(zone.value, {})[code] = value
        for (zone, code), values in sorted(self._maps.items()):
            zones.setdefault(zone.value, {})[code] = dict(sorted(values.items()))
        return {"zones": zones, "unknown_lines": list(self.unknown_lines)}

    # Convenience accessors for the values most callers need.

    def power(self, zone: Zone = Zone.MAIN) -> bool | None:
        value = self.get("ZM", zone)
        return None if value is None else value == "ON"

    def volume_db(self, zone: Zone = Zone.MAIN) -> float | None:
        value = self.get("MV", zone)
        try:
            return None if value is None else volume_to_db(value)
        except ValueError:
            return None

    def muted(self, zone: Zone = Zone.MAIN) -> bool | None:
        value = self.get("MU", zone)
        return None if value is None else value == "ON"

    def source(self, zone: Zone = Zone.MAIN) -> str | None:
        return self.get("SI", zone)

    def sound_modes(self, grouped: bool = False) -> list[SoundMode]:
        """Return the modes the receiver offers now: OPSML, or OPSMLALL if grouped."""
        values = self.get_map("OPSMLALL" if grouped else "OPSML")
        modes = []
        for value in values.values():
            try:
                modes.append(SoundMode(*op_entry(value, grouped)))
            except (ValueError, IndexError):
                continue  # A malformed entry; skip it rather than fail the list.
        return sorted(modes, key=lambda mode: mode.index)

    def speaker_preset(self) -> int | None:
        value = self.get("SPPR")
        return int(value) if value and value.isascii() and value.isdigit() else None
