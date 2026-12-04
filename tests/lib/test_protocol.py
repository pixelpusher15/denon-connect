import pytest

from pydenonconnect import protocol


@pytest.mark.parametrize(
    ("raw", "db"),
    [("80", 0.0), ("805", 0.5), ("26", -54.0), ("265", -53.5), ("00", -80.0), ("98", 18.0)],
)
def test_volume_round_trip(raw: str, db: float) -> None:
    assert protocol.volume_to_db(raw) == db
    assert protocol.db_to_volume(db) == raw


def test_volume_keeps_half_steps() -> None:
    # The official library sends -30.5 dB as -31 dB.
    assert protocol.db_to_volume(-30.5) == "495"


def test_volume_level_matches_the_official_integration() -> None:
    # -22 dB is 0.58 in the official integration (docs/PARITY.md).
    assert protocol.volume_to_level("58") == pytest.approx(0.58)
    assert protocol.volume_to_level("98") == pytest.approx(0.98)
    assert protocol.level_to_volume_db(0.58) == -22.0
    assert protocol.level_to_volume_db(0.585) == -21.5
    assert protocol.level_to_volume_db(1.0) == 18.0  # capped at the top
    assert protocol.level_to_volume_db(-0.1) == -80.0


@pytest.mark.parametrize("db", [-80.5, 18.5, -30.25])
def test_volume_rejects_out_of_range_or_off_step(db: float) -> None:
    with pytest.raises(ValueError):
        protocol.db_to_volume(db)


@pytest.mark.parametrize(("raw", "db"), [("50", 0.0), ("445", -5.5), ("575", 7.5), ("595", 9.5)])
def test_level_round_trip(raw: str, db: float) -> None:
    assert protocol.level_to_db(raw) == db
    assert protocol.db_to_level(db) == raw


def test_lfe_digits_are_attenuation() -> None:
    # PSLFE 05 is -5 dB; the community integration has the sign backwards.
    assert protocol.lfe_to_db("05") == -5
    assert protocol.db_to_lfe(-5) == "05"


@pytest.mark.parametrize("raw", ["8", "804", "abc", "8000"])
def test_bad_stepped_values(raw: str) -> None:
    with pytest.raises(ValueError):
        protocol.volume_to_db(raw)
