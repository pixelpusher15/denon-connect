"""The integration's copy of the library must match lib/pydenonconnect exactly."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "lib" / "pydenonconnect"
VENDORED = ROOT / "custom_components" / "denon_connect" / "pydenonconnect"


def test_vendored_copy_is_current() -> None:
    source = {p.name: p.read_bytes() for p in SOURCE.iterdir() if p.is_file()}
    vendored = {p.name: p.read_bytes() for p in VENDORED.iterdir() if p.is_file()}
    stale = sorted(name for name in source if vendored.get(name) != source[name])
    extra = sorted(set(vendored) - set(source))
    assert not stale and not extra, (
        f"run python -I tools/vendor_lib.py (stale: {stale}, extra: {extra})"
    )
