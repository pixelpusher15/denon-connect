"""Value encodings of the Denon and Marantz IP control protocol.

Sources: docs/PROTOCOL.md section 2 and the X3700H fixtures.
"""

from __future__ import annotations

import re

LINE_END = b"\r"
PORT = 23
# Commands at least this far apart [S23 3/15].
MIN_SPACING = 0.05
# Wait this long after a power-on command before the next one [S23 4/15 J].
POWER_ON_WAIT = 1.0
POWER_ON_COMMANDS = frozenset({"PWON", "ZMON", "Z2ON", "Z3ON"})

VOLUME_ZERO = 80
VOLUME_MAX = 98
LEVEL_ZERO = 50

_NUMBER = re.compile(r"^\d{2,3}$")


def _decode_half_steps(value: str) -> float:
    """Decode a two or three digit value where a trailing 5 means a half step.

    "80" is 80, "805" is 80.5. Raises ValueError for anything else.
    """
    if not _NUMBER.match(value):
        raise ValueError(f"not a stepped value: {value!r}")
    if len(value) == 3:
        if value[2] != "5":
            raise ValueError(f"third digit must be 5: {value!r}")
        return int(value[:2]) + 0.5
    return float(int(value))


def _encode_half_steps(value: float) -> str:
    """Encode a value in 0.5 steps: 80 as "80", 80.5 as "805"."""
    doubled = round(value * 2)
    if abs(doubled - value * 2) > 1e-6:
        raise ValueError(f"value must be a multiple of 0.5: {value}")
    whole, half = divmod(doubled, 2)
    return f"{whole:02d}5" if half else f"{whole:02d}"


def volume_to_db(value: str) -> float:
    """Decode an MV or Z2/Z3 volume: "80" is 0 dB, "265" is -53.5 dB."""
    return _decode_half_steps(value) - VOLUME_ZERO


def db_to_volume(db: float) -> str:
    """Encode a volume in dB, keeping half steps. The official library drops them."""
    raw = db + VOLUME_ZERO
    if not 0 <= raw <= VOLUME_MAX:
        raise ValueError(f"volume {db} dB is outside -80 to +18 dB")
    return _encode_half_steps(raw)


# Home Assistant's volume level is the 0..98 value over 100, as in the
# official integration: -22 dB is 0.58 (docs/PARITY.md, [LIVE-D]). The top,
# +18 dB, is 0.98, so automations moved from the official integration keep
# their values.
LEVEL_SCALE = 100


def volume_to_level(value: str) -> float:
    """Return volume as Home Assistant's level: the 0..98 value over 100."""
    return _decode_half_steps(value) / LEVEL_SCALE


def level_to_volume_db(level: float) -> float:
    """Return the volume in dB for a level, in 0.5 dB steps, capped at +18 dB."""
    raw = min(max(round(level * LEVEL_SCALE * 2) / 2, 0.0), float(VOLUME_MAX))
    return raw - VOLUME_ZERO


def level_to_db(value: str) -> float:
    """Decode a channel or speaker level: "50" is 0 dB, "445" is -5.5 dB.

    Covers CV, PSCLV, PSSWL, PSSWL2 and SSLEV (38 to 62).
    """
    return _decode_half_steps(value) - LEVEL_ZERO


def db_to_level(db: float) -> str:
    """Encode a level in dB (-12 to +12) with half steps."""
    raw = db + LEVEL_ZERO
    if not 38 <= raw <= 62:
        raise ValueError(f"level {db} dB is outside -12 to +12 dB")
    return _encode_half_steps(raw)


def lfe_to_db(value: str) -> int:
    """Decode PSLFE: the digits are attenuation, so "05" is -5 dB."""
    return -int(value)


def db_to_lfe(db: int) -> str:
    """Encode an LFE level from 0 to -10 dB."""
    if not -10 <= db <= 0:
        raise ValueError(f"LFE {db} dB is outside -10 to 0 dB")
    return f"{-db:02d}"
