# Denon Connect

Home Assistant integration for Denon AV receivers over the IP control protocol. Test hardware is a Denon AVR-X3700H. The goal is to replace both the official `denonavr` integration and the community `denon_avr` integration.

## Names

| Thing | Name |
| --- | --- |
| Integration | Denon Connect |
| Domain | `denon_connect` |
| Library | `pydenonconnect` |
| Repo | `denon-connect` |

## Read these first

- `docs/SPEC.md`: goals, architecture, quality bar, milestones and open questions.
- `docs/PROTOCOL.md`: command tables, encodings, query forms and the full sync order.
- `docs/PARITY.md`: one row per capability. This is the definition of done.
- `docs/ENTITIES.md`: which settings are exposed, disabled or categorized, and why.
- `docs/protocol/`: the merged command catalog from every Denon and Marantz document we have, and the HEOS CLI summary. `tools/protocol/` rebuilds it from `docs/specs/`, so a fresh clone can't; `parse_sheet.py` needs `openpyxl` and `xlrd`.
- `docs/specs/`: Denon's source documents. This folder is gitignored and must stay out of git, because some are marked confidential.

## Commands

Python 3.13 or newer. Set up once with `python -m venv .venv` and `.venv/Scripts/python -m pip install -e .[test]` (on Linux or macOS, `.venv/bin/python`). Then run what CI runs:

```bash
.venv/Scripts/python -m ruff check lib tests tools/capture tools/vendor_lib.py custom_components
.venv/Scripts/python -m ruff format --check lib tests tools/capture tools/vendor_lib.py custom_components
.venv/Scripts/python -m mypy
.venv/Scripts/python -m pytest tests/lib --cov=pydenonconnect --cov-branch --cov-fail-under=95
```

After any change under `lib/pydenonconnect`, run `python -I tools/vendor_lib.py` to refresh the integration's copy; `tests/lib/test_vendored.py` fails until you do.

Tests replay the fixtures through `tests/lib/fake_receiver.py`; they never touch a real receiver.

`tests/integration` needs `pytest-homeassistant-custom-component`, which isn't in the `[test]` extra and runs only on Linux and macOS. CI runs it with `--cov=custom_components/denon_connect --cov-branch`, then `coverage report --fail-under=95` as a separate step.

## Hard rules

- The library has no Home Assistant imports.
- Every setter waits for the receiver's echo and raises a clear error on timeout. The receiver silently ignores commands that don't apply.
- Every fact about the receiver comes from the spec, the protocol doc or a recorded fixture. Don't guess at protocol behaviour.
- Old integrations are read for behaviour, not copied.

## Working with the real receiver

- The capture script (`tools/capture/capture.py`) sends queries only and refuses any line that doesn't end in `?`. Raw captures go to `local/captures/`, which is gitignored. Turn them into fixtures with `tools/capture/make_fixtures.py`, which redacts and fails if anything sensitive is left.
- Any test that changes a setting must read the value first and restore it afterwards.
- Don't change a setting on a real receiver during someone's viewing session: ask first.
- Confirm the receiver's IP with the maintainer. Don't scan the network.

## Keep out of the repo

This repo is private but may go public. Never commit the receiver's serial, MAC address, IP address, Home Assistant entry IDs or any token. Redact them from fixtures before committing, including recorded XML such as `Deviceinfo.xml`.

Recorded fixtures are LF text (JSONL, XML and CSV written by `tools/capture/make_fixtures.py`). `.gitattributes` marks `tests/fixtures/` as `-text`, so git leaves them byte for byte alone.
