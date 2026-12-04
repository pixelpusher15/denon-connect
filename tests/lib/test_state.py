import json
from pathlib import Path

from pydenonconnect import Change, State, Zone, parse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "x3700h"


def replay(state: State, fixture: str) -> list[Change]:
    changes: list[Change] = []
    for entry in (FIXTURES / fixture / "session.jsonl").read_text("utf8").splitlines():
        record = json.loads(entry)
        if record["dir"] == "rx":
            changes += state.apply(parse(record["line"]))
    return changes


def test_atmos_state() -> None:
    state = State()
    replay(state, "atmos")
    assert state.power() is True
    assert state.volume_db() == -54.0
    assert state.muted() is False
    assert state.get("MS") == "DOLBY ATMOS"
    assert state.speaker_preset() == 1
    assert state.get("SSINFAISFOR") == "Atmos"
    assert state.get_map("SSLEV")["SW2"] == "555"
    assert state.power(Zone.ZONE2) is False


def test_repeated_lists_report_no_changes() -> None:
    # The receiver re-sends the sound mode list every 4.5 seconds while playing.
    state = State()
    replay(state, "atmos")
    again = replay(state, "atmos")
    assert [c for c in again if c.code in ("OPSML", "OPSMLALL")] == []


def test_preset_without_second_subwoofer_drops_it() -> None:
    state = State()
    replay(state, "pcm-multich")
    assert "SW2" in state.get_map("CV")
    assert state.get_map("SSSPC")["SWF"] == "2SP"
    changes = replay(state, "preset2-pcm-multich")
    assert "SW2" not in state.get_map("CV")
    assert Change(Zone.MAIN, "CV", "SW2") in changes
    assert state.get_map("SSSPC")["SWF"] == "1SP"
    assert state.get("PSSWL2") is not None  # Kept from preset 1; see PROTOCOL.md section 6.
    assert state.speaker_preset() == 2
    # SSLEV keeps listing SW2 at 0 dB on a one-subwoofer preset, so channel
    # presence has to come from SSSPC and CV, not SSLEV.
    assert state.get_map("SSLEV")["SW2"] == "50"


def test_sound_modes_for_pcm_multichannel() -> None:
    state = State()
    replay(state, "pcm-multich")
    modes = state.sound_modes()
    assert [m.name for m in modes][:3] == ["Stereo", "Multi Ch In", "Multi In + DSur"]
    assert [m.name for m in modes if m.selected] == ["Multi Ch In"]
    grouped = state.sound_modes(grouped=True)
    assert {m.group for m in grouped} == {"MOV", "MUS", "GAM", "PUR"}


def test_standby_still_has_settings() -> None:
    state = State()
    replay(state, "standby")
    assert state.get("PW") == "STANDBY"
    assert state.power() is False
    assert state.get("PSDYNEQ") is not None
    assert state.get("SSINFAISFSV") == "NON"


def test_unknown_lines_are_kept_for_diagnostics() -> None:
    state = State()
    assert state.apply(parse("XYZZY 1")) == []
    assert list(state.unknown_lines) == ["XYZZY 1"]


def test_snapshot_is_plain_data() -> None:
    state = State()
    for line in ("MV26", "CVFL 50", "CVEND", "XYZ unknown"):
        state.apply(parse(line))
    snapshot = state.snapshot()
    assert snapshot["zones"]["main"]["MV"] == "26"  # type: ignore[index]
    assert snapshot["zones"]["main"]["CV"] == {"FL": "50"}  # type: ignore[index]
    assert snapshot["unknown_lines"] == ["XYZ unknown"]
