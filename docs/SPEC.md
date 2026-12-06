# Denon Connect: build spec

> Exported from the Claude Doc "Denon AVR integration: build spec" on 2026-11-07. Final names replace the working names.

Nov 7, 2026

## Goal and scope

Build one Home Assistant integration that fully controls and reports on a Denon (and Marantz) AV receiver over its IP control protocol, good enough to publish on GitHub and HACS. It replaces two integrations: the official `denonavr` integration and the community `denon_avr` integration (LaserGuruGuy, v1.1.2). Running both clutters the device list, and dashboards built on them need workarounds to glue them together.

- **Target hardware for testing:** Denon AVR-X3700H (two speaker presets). Design for the whole 2016+ Denon and Marantz range; gate model-specific features on what the receiver reports.
- **In scope:** main zone and zones 2/3, power, volume, mute, sources, sound modes, every audio setting the protocol exposes, live audio and video signal info, speaker presets, per-channel and subwoofer levels, now-playing for network sources, a raw command service, discovery, diagnostics.
- **Out of scope:** HEOS multi-room grouping and music browsing (the HEOS and Music Assistant integrations own that), firmware updates, the receiver's setup wizard.
- **Success:** every capability in the parity checklist below works at least as well as today, dashboards need no workarounds, and both old Denon integrations can be removed.

## Quality bar for public release

Aim for the Home Assistant integration quality scale at Gold, so the integration behaves like a well-made core integration even though it ships through HACS.

- **Setup:** UI config flow only (host, optional name). Discovery through SSDP so the receiver shows up on its own. Reconfigure flow to change the host. Options flow for zones. No YAML.
- **Identity:** unique IDs from the receiver's serial or MAC, one device per receiver, and zones 2 and 3 as child devices only if the user enables them (default: main zone only, so the device list stays clean). Child devices need Home Assistant 2026.9 or newer.
- **Entities:** `has_entity_name: true` with translated names; config and diagnostic entities carry `entity_category`. Every setting gets an entity, and niche ones ship disabled. `docs/ENTITIES.md` sets the tiers and rules.
- **Entity keys:** stable and predictable. Each entity's `unique_id` uses a stable key from the setting it controls, and that key doesn't change between releases. Entity IDs are generated once from the English name, so keep English names stable. Where a capability already exists in the old integrations, reuse its name from the parity checklist unless there is a strong reason not to, so a dashboard or automation can move over by changing only the device prefix.
- **Updates:** push-based over the telnet connection, no fast polling. Automatic reconnect with backoff; entities go unavailable while disconnected and resync fully on reconnect.
- **Robustness:** every setter waits for the receiver's echo with a timeout and raises a clear error if the receiver ignores it (the receiver silently ignores commands that don't apply). A change a known rule refuses before sending raises `ServiceValidationError` with the reason; one the receiver ignores raises `HomeAssistantError` (`docs/ENTITIES.md`).
- **Diagnostics:** config entry diagnostics with the full parsed state, model capabilities and the last raw lines, serials and MAC redacted.
- **Translations:** `strings.json` and `translations/en.json` for every entity, option, error and service.
- **Tests:** pytest with `pytest-homeassistant-custom-component`, a fake receiver (a local TCP server that replays recorded lines from the X3700H), more than 95% coverage, as the Silver `test-coverage` rule requires, with full coverage of the config flow. CI gates the total for the library and for the integration (lines and branches) at 95%, not each module.
- **CI:** GitHub Actions running ruff, mypy (strict for the library), pytest, `hassfest` and the HACS validation action on every push.
- **Packaging:** `hacs.json`, `manifest.json` with version, codeowners, `iot_class: local_push`, `integration_type: device`, issue tracker link. MIT license. A README with supported models, setup, entity list and troubleshooting. Brand images ship in `custom_components/denon_connect/brand/`, which Home Assistant 2026.3 and newer read directly. `hacs.json` sets the minimum Home Assistant version to 2026.9, the first with child devices.

## Architecture and repo layout

Split the code in two: an async protocol library with no Home Assistant imports, and a thin integration on top. The library can be tested against a fake receiver, reused by others, and later published to PyPI, which core Home Assistant requires if this is ever proposed upstream.

_(The architecture diagram lives in the source Claude Doc and did not export.)_

State flows one way: receiver lines become typed events, the state model updates, and entities re-render. Commands go back through the library, which waits for the receiver's echo before reporting success.

**Names:** integration Denon Connect, domain `denon_connect`, library `pydenonconnect`, repo `denon-connect`. The domain doesn't clash with core `denonavr` or the community `denon_avr`, so both old integrations can run beside it during the switch.

**Library responsibilities**

- One persistent telnet connection per receiver, with a send queue that spaces commands and a reconnect loop with backoff.
- A parser that turns every line into a typed event, keeping unknown lines in a ring buffer for diagnostics.
- A state model per zone, plus receiver-wide state (signal info, speaker preset, levels, capabilities).
- A full resync routine (the ordered list of queries in the protocol section), run on connect and after anything that changes many values at once, such as a speaker preset switch. Changes the receiver reports from anywhere start a re-read of what they affect (`REFRESH_ON` in `client.py`, `docs/PROTOCOL.md` section 4).
- Command helpers that return only after the matching echo arrives, or raise a timeout error the integration turns into a clear message.
- Model capability detection, from the HTTP device info or the receiver's own lists, so features are offered only where they exist.
- An optional HEOS CLI client on port 1255 for now-playing and transport on network sources (`heos.py`, `docs/protocol/HEOS.md`). It finds the receiver's HEOS player by serial number, uses its own connection, and never signs in, groups or reboots. If HEOS is unreachable, everything else keeps working and the now-playing fields stay empty.

**Integration responsibilities**

- Config flow, SSDP discovery, reconfigure, options.
- `runtime_data` holding the library client; entities subscribe to state changes (no coordinator polling).
- Platforms: `media_player`, `select`, `number`, `switch`, `sensor`, `binary_sensor`, `button`, `remote`.
- Services: `send_command` (raw protocol line, with optional wait for a response) and `resync`.
- Diagnostics and repairs (for example, a repair issue if the receiver refuses the connection because another client holds it).

**Repo layout**

```
denon-connect/
  custom_components/denon_connect/
    __init__.py  config_flow.py  const.py  diagnostics.py  entity.py
    media_player.py  number.py  select.py  sensor.py  switch.py
    strings.json  translations/  icons.json  manifest.json
    pydenonconnect/   (vendored copy of the library)
  lib/pydenonconnect/
    client.py  connection.py  device_info.py  parser.py
    protocol.py  settings.py  state.py
  tests/
    fixtures/x3700h/   (recorded lines and XML from a test receiver)
    lib/  integration/
  tools/
    capture/  protocol/  vendor_lib.py
  .github/workflows/   (lint, test, hassfest, hacs)
  hacs.json  pyproject.toml  README.md  LICENSE
```

The `binary_sensor` and `remote` platforms aren't written yet.

While the library is unpublished, the integration vendors a committed copy inside `custom_components/denon_connect/`, because HACS installs only what is in that folder or in a release zip. `tools/vendor_lib.py` refreshes it.

## Protocol summary

Everything runs over one telnet connection on port 23, plus a few HTTP reads at setup. The full command tables, encodings and sources are in `docs/PROTOCOL.md`; these are the rules that shape the design.

**Transport**

- Port 23, lines end with CR only. Send commands at least 50 ms apart, and wait 1 s after `PWON`. Queries answer within 200 ms; events arrive within 5 s of any change, from any source.
- Several clients can stay connected at once (verified on the X3700H), so the new integration can run beside the old ones during testing.
- The receiver silently ignores commands that don't apply right now: no echo, no error. A setter succeeds only when its echo arrives.
- Responses interleave with unsolicited events. Parse every line by longest matching prefix (`MV` vs `MVMAX`, `PSSWL` vs `PSSWL2`, `OPSML` vs `OPSMLALL`); never assume the next line answers the last query.
- Lists end with an `END` token (`CVEND`, `SSLEV END`, `OPSML END`). The state model updates entries in place as they arrive and, at `END`, drops keys the list didn't include this time (`lib/pydenonconnect/state.py`).
- Some queries need a space before `?` (`PSDYNEQ ?`, `SSLEV ?`) and some must not have one (`PW?`, `MV?`). Use the exact form from `docs/PROTOCOL.md`.

**HTTP, setup only** (port 8080 on the X3700H)

- `/goform/Deviceinfo.xml`: model, MAC (for the unique ID), zones, the capability list (128 feature names on the X3700H), level and tone ranges. No telnet equivalent for MAC or capabilities.
- `http://<host>:60006/upnp/desc/aios_device/aios_device.xml`: serial and firmware version (3.139.173 in the captures, 3.139.175 at the later HEOS check).
- Album art for network sources comes from the HEOS CLI's `image_url`, not `/NetAudio/art.asp-jpg` (`docs/protocol/HEOS.md`).

**Value encodings**

- Volume: 0 to 98 in 0.5 steps, 80 = 0 dB, half steps written with a trailing 5 (`MV805` = +0.5 dB). The official library drops half steps when setting; don't.
- Levels (`CV`, `PSCLV`, `PSSWL`, `PSSWL2`): 38 to 62, 50 = 0 dB, same half-step rule (`575` = +7.5 dB).
- LFE: `PSLFE 05` means -5 dB (digits are attenuation). The custom integration has this backwards.

**Full sync on connect** runs in nine ordered groups (core state, zones, source and mode lists, signal info, speakers, Audyssey, tone and surround, video, system); the exact query list is in `docs/PROTOCOL.md` section 4. Changes are re-read from wherever they're made: a speaker preset change re-reads everything; an input change re-reads signal info, speakers, Audyssey, surround and video; a sound mode change re-reads signal info, speakers and the current mode list; a changed `OPSMLALL` list triggers `OPSML ?`.

**Sound modes that need special handling** (verified on 2-channel PCM)

| Shown as | Command that works | Receiver reports | Commands that are ignored |
| --- | --- | --- | --- |
| Dolby Audio - Dolby Surround | `MSDOLBY DIGITAL` | `DOLBY AUDIO-DSUR` | `MSDOLBY AUDIO-DSUR`, `MSDOLBY SURROUND` |
| DTS Neural:X | `MSDTS SURROUND` | `NEURAL:X` | `MSNEURAL:X` |
| Stereo, Multi Ch Stereo, Mono Movie, Virtual | `MSSTEREO`, `MSMCH STEREO`, `MSMONO MOVIE`, `MSVIRTUAL` | same names | none |

Denon's FY21 sheet agrees: `MSDOLBY AUDIO-DSUR` and `MSNEURAL:X` appear only as responses, with no command example. On the X3700H, 18 `MS` strings can be sent and 45 are reported status only, so the library must keep those two sets separate. The working command can differ with Dolby or DTS input; test it for each input type before finalizing the table (see open questions).

**Settings that only apply in some states** (the receiver ignores them otherwise)

- Dynamic EQ, Dynamic Volume, LFC and Reference Level: only when the active speaker preset has an Audyssey calibration. The receiver still reports MultEQ as Audyssey on an uncalibrated preset. Detecting calibration by whether a Dynamic EQ change is accepted needs a recheck: Dynamic EQ is also ignored with MultEQ Off and in Direct, and MultEQ is stored per input, so a refusal doesn't by itself mean no calibration.
- Neural:X on DTS:X (`PSNEURAL`): only while a DTS:X track plays.
- Center Spread (`PSCES`): only in Dolby Surround.
- Tone control: only with Dynamic EQ off.
- Dialog Level (`PSDIL`): never answered on the X3700H; use Center Level Adjust (`PSCLV`) instead.

## Parity summary

The new integration must cover everything both old ones expose: one row per entity, attribute and service, mapped to its protocol command, is in `docs/PARITY.md`. Treat that file as the definition of done.

|  | Official `denonavr` | Custom `denon_avr` 1.1.2 |
| --- | --- | --- |
| Entities | 1 media player (zones 2/3 off) | 130 enabled, 38 disabled: 2 media players, 7 sensors, 1 binary sensor, 49 selects, 21 switches, 47 numbers, 3 buttons |
| Devices | 1 | 6 (main plus Audio, Speakers, Video, Picture, Graphic EQ sub-devices) |
| Services | `get_command`, `set_dynamic_eq`, `update_audyssey` | none |
| Options | show all sources, zone 2, zone 3, Audyssey refresh, use telnet | none |

**Design choice:** one device per receiver (plus one per enabled zone), not six. Group settings by `entity_category` and naming instead of sub-devices.

**Bugs in the old integrations not to copy** (found reading code and live state on the test unit)

- Official: the volume setter drops half steps (-30.5 dB is sent as -31); the source list is re-fetched over HTTP on every `SS` event; telnet failures are logged at debug level and otherwise ignored.
- Official and custom report different `volume_level` for the same -22 dB (0.58 vs 0.763). Denon Connect uses the official mapping: level = the 0 to 98 value / 100, so -22 dB is 0.58 and +18 dB is 0.98 (`LEVEL_SCALE` in `lib/pydenonconnect/protocol.py`).
- Custom: sound mode commands for Dolby Surround and Neural:X are ignored; Dialog Level uses `PSDIL`, which this receiver never answers; LFE sign is reversed; picture mode labels are paired with the wrong values (choosing "Off" would send a different mode); Zone 2 source shows `SLPOFF` because a sleep line is read as a source; Volume Limit shows unknown because the receiver's value (76) isn't in its option list.
- Custom: no Subwoofer 2 entities at all, because its channel list comes from `Deviceinfo.xml`, which omits SW2. Build the channel list from `CV?` and `SSSPC ?` instead, never from `SSLEV ?`, which lists SW2 even on a preset with one subwoofer (`docs/PROTOCOL.md` section 6).
- Custom: Audio delay maximum is 200 ms; the receiver allows 500.

**Gaps neither covers** (also in `docs/PARITY.md`): speaker presets, Center and Sub 2 level adjust, IMAX settings, HDMI output resolution and video bypass, auto standby, 12 V trigger, Bluetooth transmitter, quick select store, next and previous sound mode, Zone 2 tone and levels, and a raw command service that returns the reply.

## New capabilities beyond the existing integrations

These are the gaps that users of the old integrations have to work around. Each must be a first-class entity or behaviour in the new integration.

| Capability | What to build | Why |
| --- | --- | --- |
| Speaker presets | `select.speaker_preset` with the receiver's presets (1 and 2 on the X3700H); after a switch, run a full resync automatically | A preset switch changes many settings and the old integrations never re-read them, so today it takes a raw `SPPR` command and a reload of the whole custom integration |
| Center and subwoofer level adjust | `number` entities for Center (`PSCLV`), Sub 1 (`PSSWL`) and Sub 2 (`PSSWL2`), -12 to +12 dB in 0.5 dB steps, kept current from `SSLEV` | Today read from the custom integration's diagnostics (admin only) and set with raw commands |
| Sound mode selection that works | Map each display name to the command the receiver accepts for the current input, and confirm by the `MS` echo | The custom integration sends `MSDOLBY AUDIO-DSUR` and `MSDTS NEURAL:X`, which the receiver ignores; users have to send `MSDOLBY DIGITAL` and `MSDTS SURROUND` as raw commands |
| Honest availability | Each setting entity knows when the receiver will accept it (Audyssey calibrated in this preset, Dynamic EQ on, DTS:X playing, Dolby Surround active) and raises a clear error instead of silently doing nothing, with the condition exposed as its own entity. `unavailable` is reserved for a lost connection (see `docs/ENTITIES.md`) | Users need to see which settings apply right now; otherwise a dashboard has to guess these rules itself and can only report a failure after a timeout |
| Audyssey per preset | Detect whether the active speaker preset has an Audyssey calibration and expose it as a `binary_sensor` | The receiver still reports MultEQ as Audyssey on a preset with no calibration, so that value can't show which presets are calibrated |
| Full lip sync range | `number` for audio delay covering the receiver's whole range (0 to 500 ms on the X3700H, per the spec) | The custom entity's max is lower, so longer delays need a raw `PSDELAY` command |
| Speaker layout | A diagnostic `sensor` with the configured layout (for example `7.2.4`) derived from the channels the receiver reports | Today it can only be inferred from diagnostics; users want to see the channel count going out |
| Output channels | A `sensor` for the channels actually driven right now, from the input format, sound mode and layout | Neither old integration reports this, so users have to work it out themselves |
| Raw commands without a second integration | `denon_connect.send_command` service with an optional `wait_for` prefix and timeout, returning the response | Today goes through the official integration's `get_command` over HTTP |
| Resync on demand | `denon_connect.resync` service and a diagnostic `button` | Today requires reloading the integration |

## Test plan, acceptance criteria and milestones

The build is done when every parity row passes on a test X3700H and no workarounds are needed.

**Automated tests**

- **Parser:** a test per command family, fed real lines recorded from the X3700H (the fixtures in `tests/fixtures/x3700h/`). Include unknown lines, partial lines split across reads, and bursts.
- **Fake receiver:** a local asyncio TCP server that answers `?` queries from a state dict, echoes accepted commands, ignores the commands the real unit ignores (the cases in the protocol section), and can drop the connection on demand.
- **Library:** resync on connect, reconnect with backoff, command confirm and timeout, speaker preset switch triggering a resync, sound mode command mapping.
- **Integration:** config flow (manual, SSDP, already configured, cannot connect), reconfigure, options, entity creation per capability set, availability on disconnect, services, diagnostics redaction.

**Acceptance on real hardware** (the maintainer runs these with the old integrations still installed for comparison)

- [ ] Every row of the parity checklist shows the same value as the old integrations, or a documented better one.
- [ ] Power, volume, mute, source and sound mode changes from the Denon app, the IR remote and the front panel appear in HA within 1 second.
- [ ] Every sound mode in the current list can be selected from HA, with Dolby, DTS, PCM stereo and PCM multichannel sources.
- [ ] Switching speaker presets updates Audyssey state, levels and layout within 10 seconds, with no reload.
- [ ] Center and Sub levels match the Denon app after changes from either side.
- [ ] A setting the receiver won't accept fails with a clear error, never silently, and the condition is visible on its own entity.
- [ ] Unplugging the network for 2 minutes and reconnecting recovers on its own with correct state.
- [ ] The Home Assistant log stays free of warnings in a week of normal use.

**Milestones**

1. **Library core:** connection, parser, state model, resync, recorded fixtures from the X3700H. No HA code yet. Done: `lib/pydenonconnect/`, tested against the eight recorded states with a fake receiver.
2. **Integration skeleton:** config flow, device, media player, sensors for signal info, diagnostics. Installable through HACS from the GitHub repo. Done: running on the test install beside the old integrations.
3. **Settings:** all selects, numbers and switches from the parity checklist, with availability rules. Done for every setting with a set command in Denon's documents, plus LFE low-pass, subwoofer mode, muting level and volume scale, whose commands were verified on the X3700H (`lib/pydenonconnect/settings.py`). 69 entities across the recorded states, 21 enabled by default. Which settings the receiver reports depends on its state (`CV` lists only the channels playing, and some queries go unanswered in standby), so the integration keeps every setting it has seen in the entity registry and adds entities for settings that appear later. Most settings were changed and restored on the receiver; the 12 V trigger and quick select weren't tested, and several weren't reached. The results, including the Direct mode rule and the All Zone Stereo stall, are in `docs/PROTOCOL.md` section 6. Still open: speaker sizes, distances and crossovers, which Audyssey sets and which weren't changed for fear of undoing the calibration; the volume limit, whose value set isn't known; the graphic EQ bands and HDMI setup items, which need the web API on port 10443; and zone 2 settings, which move to milestone 5 with the zone devices.
4. **New capabilities:** speaker presets, levels, sound mode mapping, services, and now-playing for network sources through a small HEOS CLI client. Built, tested against the fake receiver and a fake HEOS CLI, and checked on the receiver on 2026-12-05 (`docs/PROTOCOL.md` section 6). That test found and fixed four faults: commands right after power on were ignored, the sound mode list went stale while the receiver was busy, repeat and shuffle didn't update after our own change, and the standby list repeated names. A re-test the same day confirmed the last three fixes and the Music group's own modes (Rock Arena, Jazz Club, Matrix), but found the 8 s hold after power on too short. The hold now lasts until the receiver reports `PWON` (open question below). Not checked on the receiver: the `MSDIRECT` command itself, and Bluetooth.
   - Speaker preset select; a preset change from anywhere re-reads everything, and the select returns once that's done.
   - Center and subwoofer level adjust (`PSCLV`, `PSSWL`, `PSSWL2`, and `PSSWL3`/`PSSWL4` where reported), −12 to +12 dB in half steps. On the X3700H, `PSSWL` takes `00` or 38 to 62 and `00` means off [S21 row 30]; the `PSSWL ON`/`OFF` commands are listed only for FY17 to FY20 models, so the level reads unknown while off.
   - Sound mode select on the media player, named as the receiver lists the modes (`OPSML`), with the commands in `lib/pydenonconnect/sound_modes.py`. Only names with a verified or documented command are offered; the rest are reached with the next and previous sound mode buttons. A sound mode group select (Movie, Music, Game, Pure).
   - Re-reading after a preset, input, sound mode or signal change made anywhere.
   - `send_command` (admin only, optional reply) and `resync` actions, and a diagnostic button to read everything again.
   - Now playing on the network input (`NET`) from HEOS: title, artist, album, art, position and duration, with play, pause, stop, next, previous, shuffle and repeat. Volume and mute stay on telnet. Bluetooth isn't included until checked.
5. **Zones, discovery and polish:** zones 2/3, SSDP, options flow, translations, README. Built, tested against the fake receiver, and Zone 2 checked on the receiver on 2026-12-06 (`docs/PROTOCOL.md` section 6, "Zone 2 check").
   - Zones 2 and 3 are turned on in the options flow (none by default), which offers only the zones the receiver reports (`DeviceZones`). Each zone is a child device of the receiver with a media player (power, volume, volume step with `Z2UP`/`Z2DOWN`, mute, input from the main zone's list) and its settings: bass, treble, channel levels FL and FR, high pass filter, channel setting, sleep timer, auto standby and quick select. A zone's settings, volume, mute and input are refused with a reason while it's off: the receiver ignored volume, mute and bass then, and an input turned the zone on, which is left to the power command. Zone quick select is disabled by default, since recalling one wasn't tried. HDMI audio is reported but not offered: the receiver ignored `Z2HDA PCM`. Turning a zone on from standby holds commands until the receiver has started up, as for the main zone. Turning a zone off removes its device and entities. Zone 3 shares the code but can't be tested on the X3700H, which has no Zone 3.
   - SSDP discovery matches the `AiosDevice` root device from Denon and Marantz. HEOS speakers announce the same device type. Discovery needs the receiver's own device information (`Deviceinfo.xml`) and an open control port, so a speaker without them aborts. No HEOS speaker was tried.
   - A reconfigure flow changes the receiver's address, and refuses a different receiver at the new one.
   - The parser no longer reads `Z2UP` or `Z2DOWN` as an input. `Z2SOURCE` is one: the zone follows the main zone's input, offered as "Main zone source".
   - Only turning a zone off in the options removes its device. A start-up where `Deviceinfo.xml` doesn't answer leaves the zone count unknown, and then every chosen zone is kept.
6. **Switch-over:** the test install moved to the new integration, old integrations removed, version 1.0.0 tagged. Done on 2026-12-06, after a backup. Both old integrations were removed and the custom one uninstalled. Denon Connect's media player took over the old one's entity ID, and the dashboard card, scripts and template switch that used the old entities moved to Denon Connect's. The README's "Switching from another Denon integration" section is the guide for others. Running the scripts on the receiver found two faults, both fixed and recorded in `docs/PROTOCOL.md` section 6, "Switch-over check":
   - A sound mode chosen just after an input change was compared against the old input's mode list, and the receiver doesn't echo the command for the mode it already has, so the setter timed out. It now waits for the new input's list.
   - A command sent as soon as an input change was confirmed was ignored, and one sent while the input's settings were being read again took 5 s to confirm. Every command now waits for any re-read in progress, up to 10 s after the change.
   - The review of that change found that setters compared the new value with the state before the wait. A per-input setting such as lip sync could then be skipped or time out, and a sound mode chosen during a power-on was refused. Every setter now waits first, and a command waits for holds and re-reads until neither is in progress.

## Open questions and handoff notes

**Open questions**

- [x] Final names: Denon Connect (repo `denon-connect`, library `pydenonconnect`, domain `denon_connect`), owned by the `pixelpusher15` GitHub account.
- [x] Now-playing for network sources: no `NS` or `NSE` lines were seen in 80 s of listening with Spotify playing on the X3700H. `NSE` was never queried, so whether it answers a query is still open. Add a small HEOS CLI client for now-playing and transport only; grouping, browsing and queues stay with the core HEOS integration. `docs/protocol/HEOS.md` summarizes the HEOS CLI v1.17 and what a minimal client would need.
- [ ] Which command selects each upmixer when the input is Dolby or DTS rather than PCM. On 2-ch PCM the mapped commands were confirmed in the Movie and Game groups on 2026-12-05 (`docs/PROTOCOL.md` section 3.4); the commands for Dolby and DTS inputs still need a test that switches modes and restores the original.
- [ ] Why Media Player came back in the Pure group with Direct after the 2026-12-05 test, which sent no sound mode command while it was selected (`docs/PROTOCOL.md` section 6). Until it's understood, a live test should read and restore the group and mode of every input it visits, not only the one it ends on.
- [ ] Whether waiting for `PWON` after power on is enough. Both live tests suggest the receiver is ready once it reports `PWON`, 9.3 s and 13.5 s after the `ZMON` echo, so the library now holds until then, or 20 s at most (`docs/PROTOCOL.md` sections 4 and 6). A check on the receiver found it can also send an early `PWON` before the `ZMON` echo (`docs/PROTOCOL.md` section 6); the library now ignores a `PWON` within 2 s of leaving standby, which a further check confirmed. A command sent while the receiver answered the re-read after power-on took 4.1 s to confirm, past the 2 s command timeout, so commands now wait for any re-read in progress. The switch-over check found the same slow confirmations after an input change, and a script that turned the receiver on from standby and then chose an input ran without a timeout (`docs/PROTOCOL.md` section 6, "Switch-over check"). Turning Zone 2 on from standby behaves the same way, with a late `PWON` 9.3 s and 11.6 s after `Z2ON`, so it is held the same way (`docs/PROTOCOL.md` section 6, "Zone 2 check"). Nor is it known how long it is busy when the main zone turns on while another zone has it on, which is held for an unmeasured 8 s.
- [x] `OPINF` and other undocumented queries: probed. `OPINFASP` and `OPINFINS` arrive unprompted and look like per-speaker and per-input-channel maps (`docs/PROTOCOL.md` section 6). Confirm which position is which before building the output channels sensor on them.
- [x] Are MultEQ and Dynamic EQ stored per input as well as per speaker preset? Yes, per input (`docs/PROTOCOL.md` section 6).
- [ ] What turned MultEQ off on Media Player during the live tests, and why the receiver then ignored every `PSMULTEQ:` value. None of the manual's conditions was in effect (`docs/PROTOCOL.md` sections 6 and 7). Retry with a signal playing.
- [x] HEOS check on the test unit, read-only, before milestone 4: the serial is in `player/get_players` and matches the UPnP serial; now-playing on a non-network input is the last network track, stale, with state `stop`; the album art URL loads from Home Assistant (`docs/protocol/HEOS.md`, live check). Not tested: whether the player ID survives a reboot, so resolve it by serial on every connection.
- [ ] Graphic EQ and video setup values that only exist on the receiver's HTTPS web config (port 10443): in scope for 1.0, or later?
- [x] Zones are child devices (`docs/ENTITIES.md`).
- [x] Minimum Home Assistant version: 2026.9, the first with child devices (`ChildDeviceInfo`). `hacs.json` says so.
- [ ] How to detect an Audyssey calibration per preset. Whether Dynamic EQ is accepted is confounded by MultEQ Off, Direct and per-input storage (see "Settings that only apply in some states").
- [ ] Marantz support: claim it in the README only after someone tests a Marantz unit.
- [ ] Source documents for the remaining model years (see `docs/protocol/README.md`). The catalog now covers Marantz FY16 to FY21, so Marantz support needs testing on a unit rather than more documents.

**Handoff notes for Claude Code**

- Start the repo with this doc exported as `docs/SPEC.md` and its two tabs as `docs/PROTOCOL.md` and `docs/PARITY.md`. Denon's source documents live in `docs/specs/`, which is gitignored because some are marked confidential. `docs/specs/denon-fy21-protocol.xlsx` has a column for the AVR-X3700H and is the primary source for it. Facts from these documents are in `docs/protocol/`.
- Write a `CLAUDE.md` that points at those files and states the hard rules: no Home Assistant imports in the library, every setter waits for its echo, every fact about the receiver comes from the spec, `docs/PROTOCOL.md` or a recorded fixture.
- Milestone 1 starts with a capture script that connects to the real receiver, runs the full sync and logs every line to `local/captures/` (gitignored); `tools/capture/make_fixtures.py` redacts them into `tests/fixtures/x3700h/`. It also sends every query in `docs/protocol/catalog.csv` that any model supports, and records which ones the receiver answers. Denon's model columns aren't the last word: FY21 marks `PSCES` unavailable on the X3700H, yet it works in Dolby Surround. It sends queries only. Any test that changes a setting on the real receiver must read the value first and restore it afterwards, and must not run during someone's viewing session without asking first.
- Confirm the receiver's IP with the maintainer rather than scanning the network.
- Useful references, read for behaviour, not copied: `denonavr` 1.3.3 on PyPI (MIT) and `github.com/LaserGuruGuy/denon_avr` v1.1.2 (check its license before reusing anything).
- Keep the old integrations installed until the switch-over milestone; the receiver accepts the extra connection.
