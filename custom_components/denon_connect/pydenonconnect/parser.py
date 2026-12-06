"""Turn receiver lines into events.

Every line is matched against a table of known prefixes, longest first.
Commands and replies interleave with unsolicited events, so a line is never
assumed to answer the last query. Sources: docs/PROTOCOL.md sections 3 to 6
and the X3700H fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Zone(StrEnum):
    MAIN = "main"
    ZONE2 = "zone2"
    ZONE3 = "zone3"


class Kind(StrEnum):
    """How a code's values combine into state."""

    SCALAR = "scalar"  # One value, replaced on each line.
    MAP = "map"  # Keyed values updated one line at a time, no END.
    LIST = "list"  # Keyed values ending with END; keys missing at END are dropped.


@dataclass(frozen=True, slots=True)
class Event:
    """One parsed line.

    `code` is the canonical code (Z2 lines use the main zone's codes, so a
    Zone 2 volume line has code "MV"). `key` is set for MAP and LIST codes.
    `end` marks the END line of a LIST. Unknown lines have code None.
    """

    raw: str
    zone: Zone
    code: str | None
    key: str
    value: str
    kind: Kind
    end: bool = False


# Codes followed directly by their value, with an optional space or colon.
# Longest prefix wins, so MVMAX beats MV and PSSWL2 beats PSSWL.
SCALAR_CODES = (
    "PW",
    "ZM",
    "MV",
    "MVMAX",
    "MU",
    "SI",
    "SV",
    "SD",
    "DC",
    "MS",
    "MSQUICK",
    "MSSMART",
    "DIM",
    "ECO",
    "SLP",
    "STBY",
    "BTTX",
    "SPPR",
    "MNMEN",
    "MNZST",
    "PSBAS",
    "PSTRE",
    "PSTONE CTRL",
    "PSCES",
    "PSCINEMA EQ.",
    "PSCLV",
    "PSCNTAMT",
    "PSDEL",
    "PSDELAY",
    "PSDIC",
    "PSDRC",
    "PSDYNEQ",
    "PSDYNVOL",
    "PSEFF",
    "PSFRONT",
    "PSGEQ",
    "PSHEQ",
    "PSIMAX",
    "PSIMAXAUD",
    "PSIMAXHPF",
    "PSIMAXLPF",
    "PSIMAXSWM",
    "PSIMAXSWO",
    "PSLFC",
    "PSLFE",
    "PSLOM",
    "PSMULTEQ:",
    "PSNEURAL",
    "PSREFLEV",
    "PSRSTR",
    "PSSP:",
    "PSSPV",
    "PSSWL",
    "PSSWL2",
    "PSSWL3",
    "PSSWL4",
    "PSSWR",
    "PSRSZ",
    "PSDEH",
    "PSBSC",
    "PSDIL",
    "PSAUROMODE",
    "PSAUROPR",
    "PSAUROST",
    "PSCEN",
    "PSCEI",
    "PSCEG",
    "PSDIM",
    "PSPAN",
    "PSMDAX",
    "PSLFL",
    "PSDIRAC",
    "PVBR",
    "PVCN",
    "PVST",
    "PVDNR",
    "PVENH",
    "PVCM",
    "VSASP",
    "VSAUDIO",
    "VSMONI",
    "VSSC",
    "VSSCH",
    "VSVPM",
    "VSVST",
    "SSSMG",
    "SSSWM",
    "SSLFL",
    "SSAST",
    "SSFRSDST",
    "SSINFAISSIG",
    "SSINFAISFSV",
    "SSINFAISFOR",
    "SYSDA",
    "SYSMI",
    "OPINFASP",
    "OPINFINS",
    "OPSTS",
    "TFAN",
    "TMAN",
    "TPAN",
    "TFANNAME",
    "UGIDN",
)
# Codes whose lines carry a key, then a space, then a value.
MAP_CODES = ("SSSPC", "SSVCTZMA", "TR")
# Codes whose lines carry a key and value and end with an END line.
LIST_CODES = (
    "CV",
    "SSLEV",
    "SSSDE",
    "SSCFR",
    "SSFUN",
    "SSSOD",
    "SSQSNZMA",
    "SSHOS",
    "OPSML",
    "OPSMLALL",
)

PICTURE_MODES = frozenset({"OFF", "STD", "MOV", "VVD", "STM", "CTM", "DAY", "NGT"})

# Zone 2 and 3 subcommands, mapped to the main zone's code.
ZONE_CODES = {
    "MU": "MU",
    "CS": "CS",
    "CV": "CV",
    "HPF": "HPF",
    "HDA": "HDA",
    "PSBAS": "PSBAS",
    "PSTRE": "PSTRE",
    "QUICK": "MSQUICK",
    "SMART": "MSSMART",
    "SLP": "SLP",
    "STBY": "STBY",
}
ZONE_MAP_CODES = frozenset({"CV"})
# Zone command forms that aren't a source. "Z2SOURCE" is one: the zone
# follows the main zone's input, listed in Deviceinfo.xml as SOURCE.
ZONE_COMMANDS = frozenset({"?", "UP", "DOWN"})

_TABLE: list[tuple[str, Kind]] = sorted(
    [(code, Kind.SCALAR) for code in SCALAR_CODES]
    + [(code, Kind.MAP) for code in MAP_CODES]
    + [(code, Kind.LIST) for code in LIST_CODES],
    key=lambda item: len(item[0]),
    reverse=True,
)


def _canonical(prefix: str) -> str:
    """Return the code without a trailing colon: "PSMULTEQ:" becomes "PSMULTEQ"."""
    return prefix.rstrip(":")


def _split_key(rest: str) -> tuple[str, str]:
    """Split "FL 50" into ("FL", "50"), and " ALL" into ("", "ALL")."""
    key, _, value = rest.partition(" ")
    return key, value.strip()


def parse(line: str) -> Event:
    """Parse one line, without its CR."""
    if line.startswith(("Z2", "Z3")):
        return _parse_zone(line)
    # Picture modes share a prefix with saturation: PVSTM is a mode, PVST 050 isn't.
    if line.startswith("PV") and line[2:] in PICTURE_MODES:
        return Event(line, Zone.MAIN, "PV", "", line[2:], Kind.SCALAR)
    # BTTX reports on/off and the output mode as two lines: "BTTX OFF", "BTTX SP".
    if line in ("BTTX SP", "BTTX BT"):
        return Event(line, Zone.MAIN, "BTTXOUT", "", line[5:], Kind.SCALAR)
    for prefix, kind in _TABLE:
        if line.startswith(prefix):
            return _build(line, Zone.MAIN, _canonical(prefix), kind, line[len(prefix) :])
    return Event(line, Zone.MAIN, None, "", line, Kind.SCALAR)


def _clean(value: str) -> str:
    """Drop control bytes: the Atmos format line arrives as "\\x02\\x07Atmos"."""
    return "".join(ch for ch in value if ch >= " ").strip()


def _build(raw: str, zone: Zone, code: str, kind: Kind, rest: str) -> Event:
    if kind is Kind.SCALAR:
        return Event(raw, zone, code, "", _clean(rest.lstrip(" :")), kind)
    if code in ("OPSML", "OPSMLALL"):
        rest = rest.strip()
        if rest == "END":
            return Event(raw, zone, code, "", "", kind, end=True)
        return Event(raw, zone, code, _op_key(code, rest), rest, kind)
    if rest in ("END", " END"):
        return Event(raw, zone, code, "", "", kind, end=kind is Kind.LIST)
    key, value = _split_key(rest)
    return Event(raw, zone, code, key, _clean(value), kind)


def _op_key(code: str, rest: str) -> str:
    """Return the key of a sound mode list entry.

    OPSML entries start with a two digit index and a selected flag
    ("021Multi Ch In"); OPSMLALL entries add a three letter group first
    ("MOV021Multi Ch In"). The key is the group and index.
    """
    return rest[:5] if code == "OPSMLALL" else rest[:2]


def _parse_zone(line: str) -> Event:
    zone = Zone.ZONE2 if line.startswith("Z2") else Zone.ZONE3
    rest = line[2:]
    if rest == "CVEND":
        # Zone channel levels are a map with no list end; nothing to store.
        return Event(line, zone, None, "", line, Kind.SCALAR)
    for sub in sorted(ZONE_CODES, key=len, reverse=True):
        if rest.startswith(sub):
            code = ZONE_CODES[sub]
            kind = Kind.MAP if code in ZONE_MAP_CODES else Kind.SCALAR
            return _build(line, zone, code, kind, rest[len(sub) :])
    if rest in ("ON", "OFF"):
        return Event(line, zone, "ZM", "", rest, Kind.SCALAR)
    if rest.isascii() and rest.isdigit():
        return Event(line, zone, "MV", "", rest, Kind.SCALAR)
    if rest.startswith("MVMAX") or rest in ZONE_COMMANDS or " " in rest or not rest:
        # Source names have no spaces, so "Z2PSDIL ON" is an unknown subcommand.
        # The command forms aren't sources either.
        return Event(line, zone, None, "", line, Kind.SCALAR)
    return Event(line, zone, "SI", "", rest, Kind.SCALAR)


def op_entry(value: str, grouped: bool) -> tuple[str, int, bool, str]:
    """Split a sound mode list entry into (group, index, selected, name).

    "021Multi Ch In" gives ("", 2, True, "Multi Ch In"); with grouped=True,
    "MOV021Multi Ch In" gives ("MOV", 2, True, "Multi Ch In").
    """
    group = ""
    if grouped:
        group, value = value[:3], value[3:]
    return group, int(value[:2]), value[2] == "1", value[3:]
