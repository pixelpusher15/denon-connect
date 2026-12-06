import json
from pathlib import Path

import pytest

from pydenonconnect import Kind, Zone, parse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "x3700h"


def recorded_lines() -> list[str]:
    lines = set()
    for session in FIXTURES.glob("*/session.jsonl"):
        for entry in session.read_text("utf8").splitlines():
            record = json.loads(entry)
            if record["dir"] == "rx":
                lines.add(record["line"])
    return sorted(lines)


def test_every_recorded_line_is_known() -> None:
    lines = recorded_lines()
    assert len(lines) > 400
    unknown = [line for line in lines if parse(line).code is None]
    assert unknown == []


@pytest.mark.parametrize(
    ("line", "zone", "code", "key", "value", "kind"),
    [
        ("PVSTM", Zone.MAIN, "PV", "", "STM", Kind.SCALAR),
        ("PVST 050", Zone.MAIN, "PVST", "", "050", Kind.SCALAR),
        ("MVMAX 665", Zone.MAIN, "MVMAX", "", "665", Kind.SCALAR),
        ("MV265", Zone.MAIN, "MV", "", "265", Kind.SCALAR),
        ("PSSWL2 555", Zone.MAIN, "PSSWL2", "", "555", Kind.SCALAR),
        ("PSMULTEQ:AUDYSSEY", Zone.MAIN, "PSMULTEQ", "", "AUDYSSEY", Kind.SCALAR),
        ("SSINFAISFOR \x02\x07Atmos", Zone.MAIN, "SSINFAISFOR", "", "Atmos", Kind.SCALAR),
        ("Z240", Zone.ZONE2, "MV", "", "40", Kind.SCALAR),
        ("Z2DVD", Zone.ZONE2, "SI", "", "DVD", Kind.SCALAR),
        ("Z2SOURCE", Zone.ZONE2, "SI", "", "SOURCE", Kind.SCALAR),
        ("Z2ON", Zone.ZONE2, "ZM", "", "ON", Kind.SCALAR),
        ("Z2MUOFF", Zone.ZONE2, "MU", "", "OFF", Kind.SCALAR),
        ("Z2SLPOFF", Zone.ZONE2, "SLP", "", "OFF", Kind.SCALAR),
        ("Z2CVFL 50", Zone.ZONE2, "CV", "FL", "50", Kind.MAP),
        ("CVSW2 50", Zone.MAIN, "CV", "SW2", "50", Kind.LIST),
        ("SSCFR ALL", Zone.MAIN, "SSCFR", "", "ALL", Kind.LIST),
        ("SSCFRALL 080", Zone.MAIN, "SSCFR", "ALL", "080", Kind.LIST),
        ("TR1 ON", Zone.MAIN, "TR", "1", "ON", Kind.MAP),
        (
            "OPSMLALL MOV021Multi Ch In",
            Zone.MAIN,
            "OPSMLALL",
            "MOV02",
            "MOV021Multi Ch In",
            Kind.LIST,
        ),
    ],
)
def test_tricky_lines(line: str, zone: Zone, code: str, key: str, value: str, kind: Kind) -> None:
    event = parse(line)
    assert (event.zone, event.code, event.key, event.value, event.kind) == (
        zone,
        code,
        key,
        value,
        kind,
    )


@pytest.mark.parametrize("line", ["CVEND", "SSLEV END", "OPSML END", "OPSMLALL END", "SSCFR END"])
def test_list_ends(line: str) -> None:
    assert parse(line).end


def test_unknown_line_keeps_raw_text() -> None:
    event = parse("XYZZY 12")
    assert event.code is None
    assert event.raw == "XYZZY 12"


def test_library_has_no_home_assistant_imports() -> None:
    source = Path(__file__).resolve().parents[2] / "lib" / "pydenonconnect"
    for path in source.glob("*.py"):
        assert "homeassistant" not in path.read_text("utf8"), path.name


@pytest.mark.parametrize("line", ["Z2UP", "Z2DOWN", "Z3UP", "Z2?", "Z2MVMAX 98"])
def test_zone_command_forms_arent_sources(line: str) -> None:
    assert parse(line).code is None
