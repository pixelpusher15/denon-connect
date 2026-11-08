"""Copy the library into the integration, so HACS installs work without PyPI.

HACS installs only what's in custom_components/denon_connect/, so the
integration carries a committed copy of lib/pydenonconnect/. Run this after
changing the library; tests/lib/test_vendored.py fails while the copy is stale.

    python -I tools/vendor_lib.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "lib" / "pydenonconnect"
TARGET = ROOT / "custom_components" / "denon_connect" / "pydenonconnect"
FILES = ("*.py", "py.typed")


def source_files() -> list[Path]:
    return sorted(p for pattern in FILES for p in SOURCE.glob(pattern))


def main() -> None:
    if TARGET.exists():
        shutil.rmtree(TARGET)
    TARGET.mkdir(parents=True)
    for path in source_files():
        shutil.copyfile(path, TARGET / path.name)
    print(f"copied {len(source_files())} files to {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
