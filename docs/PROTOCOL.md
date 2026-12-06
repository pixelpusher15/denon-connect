Target unit: Denon AVR-X3700H (firmware 3.139.173 in the 2026-11-07 captures, updated to 3.139.175 by the 2026-12-01 HEOS check; AIOS 4.025, receiver type `avr-x-2016`, 2 zones). Facts only.

## Source tags

| Tag | Meaning |
| --- | --- |
| `[CAP]` | Recorded from a test AVR-X3700H by the capture script; fixtures in `tests/fixtures/x3700h/` (section 6). |
| `[S21]` | Denon FY21 AVR protocol V02 (`docs/specs/denon-fy21-protocol.xlsx`). Model columns: X6700H, X4700H, X3700H, X2700H, S960H. **Primary source for the X3700H.** |
| `[S23 n/15]` | Denon FY23 (CY2022) AVR protocol V02, page n of 15 (`docs/specs/denon-fy23-protocol.pdf`). Model columns: A1H, X4800H, X3800H, X2800H, S970H. |
| `[S17]` | Denon FY17 AVR protocol (`docs/specs/denon-fy17-protocol.pdf`), models X8500H … S730H. |
| `[LIB file]` | Official library `denonavr` 1.3.3 (`denonavr 1.3.3 (PyPI)`). |
| `[HA file]` | HA core `homeassistant/components/denonavr` (dev branch, fetched 2026-11-07; manifest pins `denonavr==1.3.3`). |
| `[CUS file]` | LaserGuruGuy `denon_avr` 1.1.2 (`github.com/LaserGuruGuy/denon_avr v1.1.2`). "verified live" claims inside that code are the author's, on an X3600H unless stated. |
| `[LIVE-A]` | Verified live on a test AVR-X3700H. |
| `[LIVE-D]` | Observed in Home Assistant state and diagnostics for a test AVR-X3700H. |
| `[UNDOC]` | Token not in either Denon PDF; known only from code or live behaviour. |

---

## 1. Transport

### 1.1 Telnet / IP control

| Item | Value | Source |
| --- | --- | --- |
| Port | TCP 23 | \[S23 2/15\] |
| Line terminator | CR (0x0D) both directions; no LF | \[S23 3/15\]; both libs split on `\r` \[LIB api.py\] \[CUS transport/telnet.py\] |
| Character set | Commands ASCII 0x20–0x7F. NSE/now-playing lines are UTF-8 | \[S23 3/15\], \[S17 NSE\] |
| Max message length | 135 bytes; PARAMETER ≤ 25 chars | \[S23 2/15, 3/15\] |
| Structure | `COMMAND(2 chars) + PARAMETER + CR`; query = `COMMAND + ? + CR` (some families need a space before `?`, see tables) | \[S23 3/15\] |
| Command spacing | Send COMMANDs at ≥ 50 ms intervals | \[S23 3/15\] |
| After `PWON` | Wait 1 s before the next command | \[S23 4/15 J\] |
| RESPONSE timing | Within 200 ms of a `?` request | \[S23 3/15\] |
| EVENT timing | Within 5 s of a state change (front panel, remote, other client, or our own command) | \[S23 3/15\] |
| Echo | A set command produces an EVENT identical in form to the command (`<-` in the spec) | \[S23 3/15, 5/15+\] |
| No-op / not applicable | Receiver silently ignores commands that don't apply in the current state or that set the current value: no echo, no error. Confirm a setter only by its echo/event, with a timeout | \[LIVE-A\]; \[CUS doc §"Adding a command"\] |
| Re-set same MS | Re-sending the current surround mode DOES return an MS event; re-setting channel volume does not | \[S23 4/15 E\] |
| MS change order | On a mode change the receiver first returns the *current* mode, then the new mode | \[S23 4/15 F\] |
| Source change side effects | On input change, MS and CV of used channels are pushed as EVENTs only if they changed | \[S23 4/15 B–D\] |
| Commands during events | A COMMAND can be received while the AVR is sending EVENTs | \[S23 4/15 A\] |
| Multiple clients | Several telnet clients can be connected simultaneously (both HA integrations run side by side) | \[LIVE-A\]. (HA's own UI text still claims "Only one Telnet connection … at a time" \[HA strings.json\], which is wrong for this unit.) |
| Network standby | Setup > Network > Network Control must be "Always On" for control in standby | \[S23 2/15\] |
| HEOS-era network ops | Network (NS\*\*\*) operations on HEOS-era models are done through the HEOS CLI, not telnet | \[S23 1/15\]; NS family marked `---` for all FY17 models \[S17\] |
| RS-232 | 9600 bps, 8N1, DB-9 female DCE, half duplex | \[S23 1/15\] |

How `pydenonconnect` applies these (`connection.py`, `client.py`):

- A command must be printable ASCII with no CR or LF; anything else is refused before sending, since a CR inside a line would send two commands \[S23 3/15\].
- A setter waits for the value it sent and counts only lines that arrive after the command is written. So the old sound mode the receiver reports first doesn't confirm a change \[S23 4/15 F\].
- A connection silent for 60 s gets a `PW?` probe and is dropped if still silent 10 s later. A stalled receiver keeps the socket open (section 6, All Zone Stereo).
- Reconnects back off from 1 s to 60 s. The backoff resets only after a session in which the receiver sent something.
- The All Zone Stereo settle hold starts before the command is sent, so no other command goes out while the receiver switches (section 6).

### 1.2 How the two existing implementations run telnet

| Behaviour | Official `denonavr` 1.3.3 | Custom `denon_avr` 1.1.2 |
| --- | --- | --- |
| Connect | `loop.create_connection(host, 23)`, 2 s timeout (HA passes 5 s) \[LIB api.py\] \[HA const.py\] | `asyncio.open_connection`, 5 s timeout \[CUS avr/const.py\] |
| Send pacing | One command at a time under a lock; after each write waits for a reply whose 2–5 char event prefix matches the command's (`_send_confirmation_callback`), timeout 2 s (0.2 s during resync). Unconfirmed → logs debug and continues \[LIB api.py\] | Queue + fixed 100 ms gap (`COMMAND_SPACING=0.10`), no confirmation \[CUS avr/const.py, telnet.py\] |
| Keepalive | Every 30 s: if no RX for > 30 s send `PW?`; if no RX for > 60 s force reconnect \[LIB api.py `_MONITOR_INTERVAL=30`\] | If idle (no RX and no TX) ≥ 30 s queue `PW?` \[CUS telnet.py\] |
| Reconnect | Backoff 0.5 s doubling to 30 s; on reconnect re-runs full query list \[LIB api.py\] | Backoff 1 s doubling to 60 s; on connect runs `_resynchronise()` (full query list) \[CUS telnet.py, device.py\] |
| Re-query triggers | None beyond reconnect (state is event-driven) | Coalesced re-query groups: on `MS`/`SI` → audio info (1.0 s) and speaker/channel (`CV?`, `SSLEV ?`, `SSSPC ?`, `SSCFR ?`, `SSSDE ?`, 1.2 s); on `SSINFAI*`/`SYSDA` → `OPSMLALL ?`, `OPSML ?` (1.0 s); after `OPSMLALL END` push → `OPSML ?` \[CUS protocol\_profile.json `refresh`, device.py\] |
| Speaker preset change | No handling | No handling; resync only on reconnect. After `SPPR` change a full re-query is needed \[LIVE-A\] |
| HTTP fallback | Every telnet setter has an HTTP equivalent via `/goform/formiPhoneAppDirect.xml?<cmd>` used when telnet unavailable \[LIB const.py\] | 60 s poll of `formMainZone_MainZoneXmlStatusLite.xml` (8080) recovers power/mute/source/volume while telnet is down \[CUS device.py, goform.py\] |

### 1.3 Other network endpoints

| Port / proto | Endpoint | Yields | Used by | Telnet replacement? |
| --- | --- | --- | --- | --- |
| 80 HTTP | `/goform/Deviceinfo.xml` | Probed first for type `avr-x` (pre-2016); not AVR-X on the X3700H, so lib falls through to 8080 | \[LIB foundation.py `async_identify_receiver`, r\_types=\[AVR\_X(80), AVR\_X\_2016(8080)\]\] | n/a |
| 8080 HTTP | `/goform/Deviceinfo.xml` | ModelName, MacAddress, CommApiVers, DeviceZones, `FuncName` capability tree (128 FuncNames on X3700H \[LIVE-D\]), per-zone InputSource list (FuncName/DefaultName), FavoriteStation, Channel Level `Ch` list with MinRange/MaxRange/DefaultValue/Step and DispName, ToneControlSet\_AVR Bass/Treble ranges, Volume block (MaxValue, StepValue, Absolute↔Relative table), SoundMode genre list, option DispName labels | Lib: type detection, source list. Custom: identity, MAC (unique id), capability gating, ranges, labels | Partial. Sources: `SSFUN ?`/`SSSOD ?`. Channels: `SSLEV ?`/`SSSPC ?`. Genres: `OPSMLALL ?`. **No telnet equivalent known for MAC, model name, FuncName gating or published dB ranges.** `receiver_port` 8080 \[LIVE-D official diagnostics\] |
| 8080 HTTP POST | `/goform/AppCommand.xml` | `<tx><cmd id="1">X</cmd>…</tx>`; max 5 `cmd` per `tx`, multiple `tx` roots allowed in one body. Tags used: GetFriendlyName, GetAllZonePowerStatus, GetAllZoneMuteStatus, GetAllZoneSource, GetAllZoneVolume, GetAutoStandby, GetDimmer, GetECO, GetSurroundModeStatus, GetToneControl, SetToneControl, GetRenameSource, GetDeletedSource | \[LIB appcommand.py, api.py\] (only used when telnet unhealthy, plus at setup for friendly name and source renames) | Yes, all except friendly name: `PW?/ZM?/Z2?`, `MU?`, `SI?`, `MV?`, `STBY?`, `DIM ?`, `ECO?`, `MS?`, `PSTONE CTRL ?`/`PSBAS ?`/`PSTRE ?`, `SSFUN ?`, `SSSOD ?`. Friendly name: `NSFRN` listed by \[CUS doc §13\] as "\[\~\]", unverified |
| 8080 HTTP POST | `/goform/AppCommand0300.xml` | `<cmd id="3"><name>GetAudyssey</name><list><param name="dynamiceq\|reflevoffset\|dynamicvol\|multeq"/></list>`; returns values (AppCommand codes: MultEQ 0 Off/1 Flat/2 L/R Bypass/3 Reference; RefLev 0/1/2/3 = 0/5/10/15 dB; DynVol 0–3 Off/Light/Medium/Heavy) plus a `control` attribute per param. `SetAudyssey` writes; reply `<cmd>OK</cmd>` | \[LIB audyssey.py, appcommand.py, const.py\]; HA `update_audyssey` option/service | Yes: `PSMULTEQ: ?`, `PSDYNEQ ?`, `PSREFLEV ?`, `PSDYNVOL ?`. The `control` attribute (whether the setting is currently adjustable) has no known telnet equivalent |
| 8080 HTTP | `/goform/formMainZone_MainZoneXmlStatus.xml`, `formMainZone_MainZoneXml.xml[?ZoneName=…]` | Power, ECO, sound mode, renamed/deleted sources (non-AppCommand receivers) | \[LIB foundation.py, input.py, soundmode.py\] — not used for avr-x-2016 | Yes |
| 8080 HTTP | `/goform/formMainZone_MainZoneXmlStatusLite.xml`, `formZone{n}_Zone{n}XmlStatusLite.xml` | Power, InputFuncSelect, Mute, MasterVolume (relative dB), **VolumeDisplay** (Absolute/Relative) | \[CUS goform.py\] 60 s poll | Yes: `SSVCTZMADIS` reports display scale \[CUS profile, author-verified live\] |
| 8080 HTTP | `/goform/formNetAudio_StatusXml.xml` (`szLine/value[1..5]`), `formTuner_TunerXml.xml`, `formTuner_HdXml.xml` | Now-playing text, tuner band/frequency | \[LIB input.py\] — **skipped for avr-x-2016** (`async_update_media_state` only syncs power) | NSE/TF/HD telnet (see §3.15); HEOS CLI |
| 8080 HTTP | `/NetAudio/art.asp-jpg?{hash}` | Album art JPEG; hash only busts cache | \[LIB const.py `ALBUM_COVERS_URL`, port = api.port\] | HEOS CLI `image_url` |
| 8080 HTTP | `/img/album%20art_S.png` | Static tuner art | \[LIB const.py\] | — |
| 8080 HTTP POST | `/NetAudio/index.put.asp` form `cmd0=PutNetAudioCommand/CurUp\|CurDown`, `cmd1=aspMainZone_WebUpdateStatus/`, `ZoneName=MAIN ZONE` | Previous/next track; **always HTTP, even with telnet** | \[LIB input.py\] | HEOS `play_previous`/`play_next` |
| 8080 HTTP | `/goform/formiPhoneAppDirect.xml?<telnet cmd>`; `formiPhoneAppPower.xml?1+PowerOn\|PowerStandby`; `formiPhoneAppVolume.xml?1+-50.0`; `formiPhoneAppMute.xml?1+MuteOn\|MuteOff` | HTTP tunnel for telnet commands | \[LIB const.py\]; HA `get_command` service sends any path | Native telnet |
| 8080 HTTP | (custom) goform now-playing endpoints "answer HTTP 403 on HEOS-era firmware" | — | \[CUS doc §13\] (not re-verified) | HEOS CLI |
| 60006 HTTP | `/upnp/desc/aios_device/aios_device.xml` | manufacturer, modelName (`Denon AVR-X3700H` \[LIVE-D\]), serialNumber (`[redacted]`), friendlyName, firmware\_version (`3.139.173`), modelNumber (`Aios 4.025`), firmwareRevision | Lib (avr-x-2016 description URL), custom (firmware/serial) | **No telnet equivalent** |
| 8080 HTTP | `/description.xml` | Same, for `avr`/`avr-x` types | \[LIB const.py DESCRIPTION\_TYPES\] | — |
| 10443 HTTPS (self-signed) | `GET /ajax/<section>/get_config?type=<id>[&opt1=<ch>&opt2=0]` and `GET /ajax/<section>/set_config?type=<id>&data=<url-encoded XML>` (POST rejected with 400) | Setup-menu values with no telnet token: graphic-EQ bands (audio type 10), video setup (video type 1 availability map, 3 HDMI setup, 7 OSD, 8 4K signal format, 9 TV format), speakers (type 2 AmpType/AssignMode/FloorLayout/HeightSpeaker). Audio types 2 center level, 3 sub level, 4 surround parameter, 5 restorer, 6 delay + auto lip sync, 9 Audyssey, 11 bass sync, 12 dialog level, 13 DAC filter, 14 Dirac | \[CUS doc §17, webconfig.py, video\_config.py, graphic\_eq.py\] | Only partially (see notes per family) |
| 1255 TCP | HEOS CLI, `\r\n`-terminated JSON | `heos://system/register_for_change_events?enable=on`, `player/get_players` (first pid), `player/get_now_playing_media?pid=` (song/station, artist, album, image\_url, type), `player/get_play_state`, `player/set_play_state?state=play\|pause\|stop`, `player/play_next`, `player/play_previous`; events `event/player_state_changed`, `event/player_now_playing_changed` | \[CUS transport/heos.py\] | — |
| 1256 TCP | Length-framed binary/JSON (marker 'T', u16 length, segment bytes, 10-char command, data, sum-mod-256 checksum) | Speaker setup / calibration data; entering a calibration session interrupts playback | \[CUS transport/tcp\_client.py\] — present in code but **not used** by the device class | — |
| 1900 UDP | SSDP M-SEARCH to 239.255.255.250, MX 2, ST `ssdp:all`, `upnp:rootdevice`, `urn:schemas-upnp-org:device:MediaRenderer:1` | Discovery | \[LIB ssdp.py\] | — |

---

## 2. Value encodings

| Encoding | Rule | Examples | Source |
| --- | --- | --- | --- |
| Master volume (MV, Z2, Z3) | Absolute 0–98 in 0.5 steps; 2 digits for whole, 3 digits with trailing `5` for half; `80` = 0 dB; `00` = "---" (min). Relative dB = abs − 80 | `MV98`=+18.0, `MV805`=+0.5, `MV80`=0, `MV795`=−0.5, `MV005`=−79.5, `MV00`=min | \[S23 4/15 I, 10/15 Volume\_CMD\] |
| `MVMAX nn` | Unsolicited companion of MV; current maximum (volume limit). Undocumented. Lib ignores it; custom uses it as the 0..1 ceiling | `MVMAX 76` (raw max 76 \[LIVE-D\]) | \[LIB api.py\], \[CUS parser.py\] \[UNDOC\] |
| Levels (CV, PSSWL\*, PSCLV, Z2CV\*) | 38–62 ↔ −12..+12 dB, 50 = 0 dB, 0.5 dB steps with trailing `5` (`Z2CV` is two digits only, so 1 dB steps \[S23 9/15\]); subwoofer `00` = off | `575` = +7.5 dB, `455` = −4.5 dB | \[S23 5/15, 7/15\]; \[LIVE-A\] for PSCLV/PSSWL/PSSWL2 |
| Tone (PSBAS/PSTRE) | 00–99, 50 = 0 dB, operable 44–56 (−6..+6), 1 dB step | `PSBAS 53` = +3 dB | \[S23 6/15\]; lib sends `value+44` for 0..12 \[LIB tonecontrol.py\] |
| Zone tone (Z2PSBAS/TRE) | 40–60 = −10..+10 dB |  | \[S23 9/15\] |
| LFE (PSLFE) | 00 = 0 dB, 10 = −10 dB (positive digits mean attenuation) | `PSLFE 05` = −5 dB | \[S23 7/15\]; lib negates on parse \[LIB volume.py\] |
| Delay (PSDELAY) | 3 digits, ms | `PSDELAY 024` | \[S23 7/15\], \[LIVE-A\], value 24 observed \[LIVE-D\] || Picture (PVCN/PVBR/PVST) | 3 digits 000–100, 050 = 0 |  | \[S23 7/15\] |
| Distances (SSSDE) | 4 digits, metres × 100 | `0310` = 3.10 m | \[CUS profile\] \[UNDOC\] |
| Crossover (SSCFR, PSIMAXHPF) | 3 digits Hz; grid 040 060 080 090 100 110 120 150 180 200 250 |  | \[S23 7/15\] (IMAX), \[CUS profile\] |
| Sleep (SLP, Z2SLP) | `OFF` or 001–120 minutes, 3 digits | `SLP010` | \[S23 6/15\] |
| Tuner freq | 6 digits; ≥ 050000 = AM kHz×100, < 050000 = FM MHz×100 | `TFAN105000` | \[S23 8/15\] |
| No signal | `NON` in SSINFAI\* / SSSPC |  | \[CUS profile\] |
| List terminator | `END` (e.g. `CVEND`, `SSLEV END`, `OPSML END`) |  | \[S23 5/15 CV\], \[CUS profile\] |

---

## 3. Command families (home theater relevant)

Columns: **Set** = command(s); **Query** = request form exactly as specced; **Event/response** = reply form; models per \[S23\] unless noted.

### 3.1 Power

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| System power (all zones) | `PWON`, `PWSTANDBY` | `PW?` | `PWON`/`PWSTANDBY` |  | \[S23 5/15\]. Wait 1 s after PWON. Lib uses PW only when DeviceZones = 1 \[LIB foundation.py\] |
| Main zone power | `ZMON`, `ZMOFF` | `ZM?` | `ZMON`/`ZMOFF` |  | \[S23 5/15\] |
| Zone 2 / 3 power | `Z2ON/OFF`, `Z3ON/OFF` | `Z2?`, `Z3?` | `Z2ON` … |  | Z2 needs Amp Assign = Zone2 on some models \[S23 9/15 @10/@11\]. X3700H: 2 zones \[LIVE-D\]. `Z2?` returns power, source and volume lines (custom relies on this; \[CUS device.py\]) |

### 3.2 Volume & mute

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Master volume | `MVUP`, `MVDOWN`, `MVnn[5]` | `MV?` | `MVnn[5]` + `MVMAX nn` | §2 | \[S23 5/15\]. Lib telnet setter `MV{int(dB+80):02d}` **drops half-steps** \[LIB volume.py\] |
| Mute | `MUON`, `MUOFF` | `MU?` | `MUON/OFF` |  | \[S23 5/15\] |
| Zone 2/3 volume | `Z2UP/DOWN`, `Z2nn[5]` | `Z2?` | `Z2nn` | 00–98, 80 = 0 dB | \[S23 9/15\] |
| Zone 2/3 mute | `Z2MUON/OFF` | `Z2MU?` | `Z2MUON/OFF` |  | \[S23 9/15\] |
| Volume display scale | `SSVCTZMADIS REL\|ABS` | `SSVCTZMA ?` | `SSVCTZMADIS REL` … | REL/ABS | \[UNDOC\] \[CUS profile, author-verified\]; set verified \[LIVE-A\] |
| Volume limit | `SSVCTZMALIM OFF\|060\|070\|080` | `SSVCTZMA ?` | `SSVCTZMALIM …` |  | \[UNDOC\] \[CUS profile\]. X3700H reports value `76` which is not in that set \[LIVE-D\]. `SSVCTZMALIM 70` echoes `70` \[LIVE-A\]: the value is a master volume step, so the option set is incomplete. Which steps it accepts (the manual says 60 to 80) still needs checking. Not an entity yet |
| Muting level | `SSVCTZMAMLV MUT\|040` | `SSVCTZMA ?` |  | Full / −40 dB | \[UNDOC\] \[CUS profile\]; set verified \[LIVE-A\] |
| Power-on level | `SSVCTZMAPON LAST\|MUT\|nnn` | `SSVCTZMA ?` |  |  | \[UNDOC\] \[CUS doc §2\], not implemented anywhere |
| Balance | `BLRnn`/`BLLnn`, `BLLEFT/RIGHT` | `BL?` |  | L12..0..R12 | Not on any listed AVR \[S23 5/15\] |

### 3.3 Inputs, renames, video select

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Input select | `SI<code>` | `SI?` | `SI<code>` | PHONO CD DVD BD TV SAT/CBL MPLAY GAME GAME1 GAME2 TUNER HDRADIO(NA) 8K AUX1–AUX7 NET BT; legacy (S17): USB/IPOD, SERVER, FAVORITES, IRADIO, IPD, IRP, FVP, PANDORA, SIRIUSXM | \[S23 5/15\], \[S17\]. `SIGAME` → responds `SIGAME1` on FY23. X3700H codes in use: DVD BD TV SAT/CBL MPLAY GAME AUX1 CD 8K PHONO TUNER NET \[LIVE-D SSFUN\]. HEOS favourites via `ZM<FAVORITEn>` \[LIB input.py\] |
| Source rename list | — | `SSFUN ?` | `SSFUN<code> <name>` per input, then `SSFUN END` |  | \[UNDOC\] \[CUS profile\]. Live: each renamed input reports its custom name \[LIVE-D\] |
| Source use/delete | — | `SSSOD ?` | `SSSOD<code> USE\|DEL` |  | \[UNDOC\] \[CUS profile\]. Live: CD, PHONO, TUNER = DEL \[LIVE-D\]. Any `SS*` event makes the lib re-fetch sources over HTTP \[LIB input.py `_input_func_update_callback`\] |
| Audio input mode | `SDAUTO\|HDMI\|DIGITAL\|ANALOG\|7.1IN\|NO` | `SD?` | `SD…`; `SDARC`, `SDEARC`, `SDNO` are EVENT-only |  | \[S23 6/15\]. Live: `AUTO` \[LIVE-D\] |
| Video select | `SV<source>`, `SVON`, `SVOFF` | `SV?` | `SV…` |  | \[S23 6/15\]. Live: `OFF` \[LIVE-D\] |

### 3.4 Sound modes (MS) and introspection (OPSML)

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Sound mode | `MS<mode>` | `MS?` | `MS<reported mode>` | see list below | \[S23 6/15\] |
| Genre | `MSMOVIE`, `MSMUSIC`, `MSGAME`, `MSPURE DIRECT` (plain `PURE` fails) | `SSSMG ?` | `SSSMG MOV\|MUS\|GAM\|PUR`, reported unasked on every group change \[LIVE-A 2026-12-05\] |  | \[LIVE-A\]; \[CUS profile\] \[UNDOC SSSMG\] |
| Previous/next mode | `MSLEFT`, `MSRIGHT` | — | new `MS…` |  | \[S23 6/15\]. They cross groups: `MSRIGHT` from Virtual, the last Game mode, went to Pure / Direct, and `MSLEFT` from there went to Movie / Virtual \[LIVE-A 2026-12-05\] |
| Selectable modes, current context | — | `OPSML ?` | `OPSML<digits><Display name>` lines, trailing digit `1` = selected; `OPSML END`. Includes context modes such as Auto |  | \[UNDOC\] \[LIVE-A\]; format \[CUS parser.py\] |
| All modes, all genres | — | `OPSMLALL ?` | `OPSMLALL <GEN><2-digit group><flag><Display name>` e.g. `OPSMLALL MOV071Virtual`; `OPSMLALL END`. **Pushed unsolicited when context changes**; OPSML is never pushed |  | \[UNDOC\] \[LIVE-A\]; \[CUS device.py\] |
| Other `OP*` info | — | `OPINF…` |  |  | \[UNDOC\] No local source documents it. Probed: `OPINFASP` and `OPINFINS` arrive unprompted (section 6) \[CAP\] |
| All Zone Stereo | `MNZST ON\|OFF` | `MNZST?` (no space, per spec) | `MNZST ON\|OFF`; while active `MS` reports `ALL ZONE STEREO` |  | \[S23 7/15\]. Custom queries `MNZST ?` (with space) and reports it returns nothing; it derives state from MS \[CUS profile\]. The space is the cause: `MNZST?` answers and `MNZST ?` doesn't \[CAP\] |
| Quick select recall | `MSQUICK1`…`MSQUICK5` | `MSQUICK ?` | `MSQUICKn` (`0` = none/modified) | X3700H has 4 (FuncNames Quick Select1–4) \[LIVE-D\] | \[S23 5/15\] |
| Quick select store | `MSQUICKn MEMORY` |  |  |  | \[S23 5/15\] |
| Quick select names | — | `SSQSNZMA ?` | `SSQSNZMAQS<n> <name>` … `END` |  | \[UNDOC\] \[CUS profile\]. Live names "Quick Select 1–4" \[LIVE-D\] |
| Smart select (Marantz) | `MSSMARTn[ MEMORY]` | `MSSMART ?` |  |  | \[LIB const.py\] |

**MS reported vs. accepted tokens (X3700H, 2-ch PCM input):** on 2026-12-05, with Spotify on `NET` at 44.1 kHz, Stereo, Dolby Surround, DTS Neural:X, Multi Ch Stereo and Virtual were selected again in both the Movie and the Game group, Mono Movie in Movie and Video Game in Game \[LIVE-A\].

| Display (OPSML) | Command that works | Reported via MS | Source |
| --- | --- | --- | --- |
| Stereo | `MSSTEREO` | `STEREO` | \[LIVE-A\] |
| Dolby Audio - Dolby Surround | `MSDOLBY DIGITAL` | `DOLBY AUDIO-DSUR` | \[LIVE-A\]. `MSDOLBY AUDIO-DSUR` (custom's override) and `MSDOLBY SURROUND` are **not accepted** \[LIVE-A\] |
| DTS Neural:X | `MSDTS SURROUND` | `NEURAL:X` \[LIVE-D\] | \[LIVE-A\]. `MSNEURAL:X` **not accepted** \[LIVE-A\] although listed X for FY23 models \[S23 6/15\] |
| Multi Ch Stereo | `MSMCH STEREO` | `MCH STEREO` | \[LIVE-A\] |
| Mono Movie | `MSMONO MOVIE` | `MONO MOVIE` | \[LIVE-A\] |
| Virtual | `MSVIRTUAL` | `VIRTUAL` | \[LIVE-A\] (spec shows VIRTUAL only for A1H) |
| Video Game | `MSVIDEO GAME` | `VIDEO GAME` | \[LIVE-A 2026-12-05\] |
| Rock Arena / Jazz Club / Matrix | `MSROCK ARENA`, `MSJAZZ CLUB`, `MSMATRIX` | `ROCK ARENA`, `JAZZ CLUB`, `MATRIX` | \[S23 6/15\]; selected in the Music group \[LIVE-A 2026-12-05\] |
| Direct / Pure Direct | `MSDIRECT`, `MSPURE DIRECT` | `DIRECT`, `PURE DIRECT` (also `DSD DIRECT`…) | \[S23 6/15\]; `MSPURE DIRECT` selects Pure Direct and the Pure group from the Music group \[LIVE-A 2026-12-05\]; `MSDIRECT` not live-verified, though `MSRIGHT` from Virtual in Game reached `DIRECT` |
| Auto | `MSAUTO` |  | \[S23 6/15\]; appears only in OPSML context lists |

`lib/pydenonconnect/sound_modes.py` maps each display name to its command, and offers only these names: the six verified on 2-ch PCM above, and the input-independent names whose command Denon's FY21 sheet lists for the X3700H (Rock Arena, Jazz Club, Matrix, Video Game, Direct, Pure Direct, Auto). The upmixers and native decoders named after a Dolby, DTS or multichannel input ("Dolby Atmos/DSur", "Multi In + Neural:X", "DTS:X MSTR") aren't listed until a test shows which command selects them; `MSLEFT` and `MSRIGHT` reach them. A mode change is confirmed by the first `MS` line that differs from the old mode, or by the second `MS` line (rule F). On the X3700H only the new mode was reported, 1.1 to 1.8 s after the command \[LIVE-A 2026-12-05\]. The command for the mode already selected gets no `MS` line at all, contrary to rule E (section 6, switch-over check). So the setter first waits for any hold or re-read in progress, then returns without sending when that mode is selected. After a mode command, `OPSML ?` is re-read, and the setter waits up to 5 s more for a whole list that selects the requested mode: the list arrives slowly after a change (section 6). A group change (`MSMOVIE` and the rest) is confirmed by the `SSSMG` line the receiver reports unasked, not by `MS`: the new group's remembered mode can be the mode already selected, and then `MS` doesn't change. `SSSMG ?` is read back as well.

Live OPSMLALL list on 2-ch PCM: Stereo, Dolby Audio - Dolby Surround, DTS Neural:X, Multi Ch Stereo, Mono Movie, Virtual, Rock Arena, Jazz Club, Matrix, Video Game, Direct, Pure Direct. OPSML (Movie group): first six \[LIVE-D\]. The list is signal-dependent.

Reported-only MS strings on FY23 (from \[S23 6/15\], X = supported): `DOLBY ATMOS`, `DOLBY AUDIO-DD`, `DOLBY AUDIO-DD+DSUR`, `DOLBY AUDIO-DD+NEURAL:X`, `DOLBY AUDIO-DD+`, `DOLBY AUDIO-DD+ +DSUR`, `DOLBY AUDIO-DD+ +NEURAL:X` (spec also misspells `NERUAL:X`), `DOLBY AUDIO-TRUEHD`, `DOLBY AUDIO-TRUEHD+DSUR`, `DOLBY AUDIO-TRUEHD+NEURAL:X`, `MULTI CH IN`, `M CH IN+DSUR`, `MULTI CH IN 7.1`, `M CH IN+NEURAL:X`, `M CH IN+VIRTUAL:X`, `MPEG-H`, `DTS SURROUND`, `NEURAL:X`, `VIRTUAL:X`, `IMAX DTS`, `IMAX DTS+NEURAL:X`, `IMAX DTS+VIRTUAL:X`, `DTS+DSUR`, `DTS+NEURAL:X`, `DTS+VIRTUAL:X`, `DTS EXPRESS`, `DTS HD`, `DTS HD+DSUR`, `DTS HD+NEURAL:X`, `DTS HD+VIRTUAL:X`, `DTS:X`, `DTS:X+VIRTUAL:X`, `IMAX DTS:X`, `IMAX DTS:X+VIRTUAL:X`, `AURO3D`, `AURO2DSURR`, `MCH STEREO`, `ROCK ARENA`, `JAZZ CLUB`, `MONO MOVIE`, `MATRIX`, `VIDEO GAME`, `ALL ZONE STEREO`. Older strings (S17/lib map): `DOLBY D+DS`, `DOLBY HD+DS`, `DTS+DS`, `DOLBY SURROUND`, `AUDYSSEY DSX`, PLII/NEO:6 variants. The lib maps all of these to 23 generic keys \[LIB const.py `SOUND_MODE_MAPPING`\].

### 3.5 Surround parameters (PS)

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| DTS Neural:X on DTS content | `PSNEURAL ON\|OFF` | `PSNEURAL ?` | same |  | Only applies while a DTS:X track plays \[LIVE-A\] |
| Center spread | `PSCES ON\|OFF` | `PSCES ?` |  |  | Only in Dolby Surround mode \[LIVE-A\] |
| Speaker virtualizer | `PSSPV ON\|OFF` | `PSSPV ?` |  |  | \[S23 7/15\] |
| Effect speaker selection | `PSSP:FL\|HF` | `PSSP: ?` |  | Floor / Height&Floor | A1H/X4800H/X3800H \[S23 6/15\]; X3700H too \[S21\]. `PSSP:FR` is Marantz FY16 only (section 7) |
| Effect level | `PSEFF UP\|DOWN\|nn` | `PSEFF ?` |  | 1–15 | DSP modes only \[S23 7/15\]. Reads `00` outside them (section 7) |
| Dialog control | `PSDIC UP\|DOWN\|nn` | `PSDIC ?` |  | 0–6 | \[S23 7/15\] |
| Dialog enhancer | `PSDEH OFF\|LOW\|MED\|HIGH` | `PSDEH ?` |  |  | \[S23 6/15\]. X3700H has no DialogEnhancer FuncName \[LIVE-D\] |
| Dialog level adjust | `PSDIL ON\|OFF\|UP\|DOWN\|nn` | `PSDIL ?` |  | 38–62 | \[S17\] only. **Not answered on X3700H** (custom entity stays unknown \[LIVE-D\]); use PSCLV |
| Center level adjust | `PSCLV UP\|DOWN\|nn` | `PSCLV ?` | `PSCLV nn[5]` | 38–62, 50 = 0 dB, half steps `575` | \[LIVE-A\] (spec marks `---` for FY23 models \[S23 7/15\]). X3700H Deviceinfo names the `DialogLevel` feature "Center Level Adjust", range −12..+12 step 0.5 \[LIVE-D\] |
| Cinema EQ | `PSCINEMA EQ.ON\|OFF` | `PSCINEMA EQ. ?` |  |  | Note the embedded `.` \[S23 7/15\] |
| DRC | `PSDRC AUTO\|LOW\|MID\|HI\|OFF` | `PSDRC ?` |  |  | \[S23 7/15\] |
| Audio restorer | `PSRSTR OFF\|LOW\|MED\|HI` | `PSRSTR ?` |  |  | \[S23 7/15\] |
| Room size | `PSRSZ S\|MS\|M\|ML\|L` | `PSRSZ ?` |  |  | \[S23 7/15\]. The custom integration showed `M` in Home Assistant \[LIVE-D\], but `PSRSZ ?` was never answered in the eight captured states \[CAP\], none of them a mode with room size (section 6) |
| Delay time (DSP) | `PSDEL UP\|DOWN\|nnn` | `PSDEL ?` |  | 0–300 ms; 0–60 ms 3 ms/step, >60 ms 10 ms/step | \[S23 7/15\] |
| Audio delay (lip sync) | `PSDELAY UP\|DOWN\|nnn` | `PSDELAY ?` | `PSDELAY nnn` | 000–999 wire; operable 0–500 (FY16+) | \[S23 7/15\]. Live 24 ms \[LIVE-D\]; custom number max 200 step 10 is below the receiver's range \[LIVE-A\] |
| Auto lip sync | `SSHOSALS ON\|OFF` | `SSHOSALS ?` (lib queries `SSHOS ?`) |  |  | \[UNDOC\]; lib marks Marantz-only, custom exposes on X3700H (`AutoLipSync` FuncName present \[LIVE-D\]). `SSHOSALS ?` is silent and `SSHOS ?` returns no `SSHOSALS` line on the X3700H \[CAP\] |
| IMAX | `PSIMAX AUTO\|OFF` (`ON` too on FY21) | `PSIMAX ?` |  |  | A1H/X4800H/X3800H \[S23 7/15\]; X3700H too \[S21\]. X3700H advertises `IMAX`, `IMAXAudioSettings` \[LIVE-D\] |
| IMAX audio settings | `PSIMAXAUD AUTO\|MANUAL`; `PSIMAXHPF nnn` (040–250); `PSIMAXLPF nnn` (080–250); `PSIMAXSWM ON\|OFF`; `PSIMAXSWO L+M\|LFE` | `… ?` |  |  | \[S23 7/15\]; X3700H marked for all but `PSIMAXSWO` \[S21\]. No 70 Hz filter on the X3700H (section 7) |
| Auro-3D | `PSAUROPR SMA\|MED\|LAR\|SPE\|MOV`, `PSAUROST nn` (1–16), `PSAUROMODE DRCT\|EXP` | `… ?` |  |  | \[S23 7/15\]; lib's HTTP URL misspells `PSAUROMODEM` \[LIB const.py\] |
| DSX / stage | `PSDSX`, `PSSTW nn`, `PSSTH nn` |  |  |  | \[S17\] only |
| Front speaker A/B | `PSFRONT SPA\|SPB\|A+B` | `PSFRONT?` (no space) |  |  | Needs Amp Assign = Front B \[S23 6/15\]. The query answers `PSFRONT SPA` in all eight captured states \[CAP\] |

### 3.6 Audyssey / room correction

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| MultEQ | `PSMULTEQ:AUDYSSEY\|BYP.LR\|FLAT\|OFF` | `PSMULTEQ: ?` | `PSMULTEQ:AUDYSSEY` | Reference / L/R Bypass / Flat / Off | \[S23 7/15\]. `MANUAL` in custom profile is unverified. X3700H = MultEQ XT32 \[LIVE-D\]. On a speaker preset with no Audyssey calibration, `PSMULTEQ:` still reports `AUDYSSEY` \[LIVE-A\] |
| Dynamic EQ | `PSDYNEQ ON\|OFF` | `PSDYNEQ ?` |  |  | Was ignored on a speaker preset with no Audyssey calibration \[LIVE-A\]. Needs a recheck: Dynamic EQ is also ignored with MultEQ Off and in Direct, and MultEQ is stored per input (sections 6 and 7), so that test may have hit one of those instead |
| Reference level offset | `PSREFLEV 0\|5\|10\|15` | `PSREFLEV ?` |  | dB | \[S23 7/15\] |
| Dynamic volume | `PSDYNVOL HEV\|MED\|LIT\|OFF` | `PSDYNVOL ?` |  |  | \[S23 7/15\] |
| LFC | `PSLFC ON\|OFF` | `PSLFC ?` |  |  | \[S23 7/15\] |
| Containment amount | `PSCNTAMT UP\|DOWN\|nn` | `PSCNTAMT ?` |  | 01–07 | \[S23 7/15\]; live 4 \[LIVE-D\] |
| Graphic EQ enable | `PSGEQ ON\|OFF` | `PSGEQ ?` |  |  | Bands only via 10443 `/ajax/audio … type=10` (9 bands 63 Hz–16 kHz, −20..+6 dB, 0.5 step, whole AdjustEQ block per write; editing needs MultEQ off and GEQ on) \[CUS doc §17\] |
| Headphone EQ | `PSHEQ ON\|OFF` | `PSHEQ ?` |  |  | \[S23 7/15\] |
| Dirac Live filter | `PSDIRAC 1\|2\|3\|OFF` | `PSDIRAC ?` |  |  | \[LIB const.py\] only; not in S23/S17; X3700H advertises no Dirac FuncName \[LIVE-D\] |
| Bass sync | `PSBSC UP\|DOWN\|nn` | `PSBSC ?` |  | 0–16 | A1H/X4800H/X3800H \[S23 6/15\] |

### 3.7 Tone & loudness

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Tone control | `PSTONE CTRL ON\|OFF` | `PSTONE CTRL ?` |  |  | \[S23 6/15\] |
| Bass / treble | `PSBAS UP\|DOWN\|nn`, `PSTRE …` | `PSBAS ?`, `PSTRE ?` | `PSBAS 50` | 44–56 (−6..+6 dB) | \[S23 6/15\]; X3700H Deviceinfo range ±6 step 1 \[LIVE-D\] |
| Loudness management | `PSLOM ON\|OFF` | `PSLOM ?` |  |  | \[S23 6/15\] |

### 3.8 Channel levels (CV) and subwoofer

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Channel volume trim | `CV<ch> UP\|DOWN\|nn[5]` | `CV?` | `CV<ch> nn` per channel **currently playing**, then `CVEND` | 38–62 | \[S23 5/15\]. Channel codes: FL FR C SW SW2 SW3 SW4 SL SR SBL SBR SB FHL FHR FWL FWR TFL TFR TML TMR TRL TRR RHL RHR FDL FDR SDL SDR BDL BDR SHL SHR TS CH. `CV` lists the channels the current signal and mode drive, not every configured one: the `pcm-stereo` capture (Direct) reports FL and FR only \[CAP\]. SW2 appears when two subwoofers are configured and playing \[LIVE-A\] \[LIVE-D\]. Trims are a different setting from PSCLV/PSSWL \[LIVE-A\] |
| Reset trims | `CVZRL` |  | all `CV…` + `CVEND` |  | \[S23 5/15\] |
| Subwoofer on/off (stereo receivers) | `CVSW ON\|OFF` |  |  |  | `---` on listed AVRs \[S23 5/15\] |
| Tactile transducer | `CVTTR ON\|OFF\|UP\|DOWN\|nn` | `CVTTR ?` |  |  | \[S23 5/15\]. Lib uses `SSTTR …` instead \[LIB const.py\] — discrepancy |
| Subwoofer level adjust enable | `PSSWR ON\|OFF` | `PSSWR ?` |  |  | Spec note: DIRECT/STEREO 2-ch mode \[S23 6/15\] |
| Subwoofer 1–4 level | `PSSWL UP\|DOWN\|nn`, `PSSWL2 …`, `PSSWL3/4 …` | `PSSWL ?` | `PSSWL ON`, `PSSWL 50`, `PSSWL2 50` … (`PSSWL2..4` only if set) | 00, 38–62 | \[S23 7/15\]; PSSWL and PSSWL2 \[LIVE-A\]; live sub 1 and sub 2 values read from SSLEV SW/SW2 \[LIVE-D\]. `PSSWL` carries both on/off and a level on one code, and `00` means off \[S21 row 438, row 30\] |
| LFE level | `PSLFE UP\|DOWN\|nn` | `PSLFE ?` | `PSLFE 10` | 00 = 0, 10 = −10 dB | \[S23 7/15\] |
| LFE level (7.1 in) | `PSLFL 00\|05\|10\|15` | `PSLFL ?` |  |  | A1H only \[S23 7/15\] |

### 3.9 SS\* setup / info (all \[UNDOC\]; from \[CUS profile\] unless stated)

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Input signal type | — | `SSINFAISSIG ?` | `SSINFAISSIG nn` | numeric code | Live `13` on 2-ch PCM \[LIVE-D\]; code table unknown |
| Sample rate | — | `SSINFAISFSV ?` | `SSINFAISFSV 48K` | `NON` = no signal | Live `48K` \[LIVE-D\] |
| Channel format | — | `SSINFAISFOR ?` | `SSINFAISFOR 2/0/.0` | front/surround/.LFE | Live `2/0/.0` \[LIVE-D\] |
| Decoder | — | `SYSDA ?` | `SYSDA PCM ZERO` (space padded) |  | Live `PCM ZERO` \[LIVE-D\] |
| Mode info | — | `SYSMI ?` | `SYSMI DTS Neural:X` |  | Live `DTS Neural:X` \[LIVE-D\] |
| Speaker levels (setup) | — (set via PSCLV/PSSWL/PSSWL2 for C/SW/SW2) | `SSLEV ?` | `SSLEV<ch> nn[5]` … `SSLEV END` | 38–62 | Includes PSCLV (C), PSSWL (SW), PSSWL2 (SW2) values \[LIVE-A\]. Lists FWL/FWR and SW2 that Deviceinfo `Ch` omits \[LIVE-D\] |
| Speaker config | `SSSPC<GRP> LAR\|SMA\|NON\|1SP\|2SP` | `SSSPC ?` | `SSSPC<GRP> <tok>` | groups FRO CEN SUA SUD FRH FRD TFR TPM TPR RHE BKD (size) and SWF SBK (count) | Author-verified set \[CUS profile\] |
| Distances | `SSSDE<ch> nnnn` | `SSSDE ?` | `SSSDE<ch> nnnn`, `SSSDESTP <unit>`, `SSSDE END` | m×100 |  |
| Crossover | `SSCFR<GRP> nnn`, `SSCFR IDV\|ALL`, `SSCFRALL nnn` | `SSCFR ?` | per group + mode + `END` | grid §2 | Live mode ALL, 100 Hz \[LIVE-D\] |
| Subwoofer mode | `SSSWM LFE\|L+M` | `SSSWM ?` | `SSSWM <tok>` | LFE / LFE + Main | Set verified \[LIVE-A\] |
| LPF for LFE | `SSLFL nnn` | `SSLFL ?` |  | 080 090 100 110 120 150 180 200 250 | Live 150 \[LIVE-D\]; set verified \[LIVE-A\]; list from the receiver's web setup via \[CUS profile\] |
| Quick select names | — | `SSQSNZMA ?` | §3.4 |  |  |
| Sound mode genre | — | `SSSMG ?` | §3.4 |  |  |
| Source names / use | — | `SSFUN ?`, `SSSOD ?` | §3.3 |  |  |
| Volume settings | `SSVCTZMA…` | `SSVCTZMA ?` | §3.2 |  |  |
| Tactile transducer | `SSTTR`, `SSTTRLEV`, `SSTTRLPF` | `SSTTR ?` |  |  | \[LIB const.py\] |

### 3.10 Speaker presets

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Speaker preset | `SPPR 1`, `SPPR 2` | `SPPR ?` | `SPPR 1` | 1/2 | \[S23 7/15\]; X3700H has two \[LIVE-A\]. After a switch, levels/distances/crossovers/Audyssey state change without per-item events reaching the integrations: do a **full re-query** \[LIVE-A\] |

### 3.11 Video / HDMI

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| HDMI monitor out | `VSMONIAUTO\|1\|2` | `VSMONI ?` | `VSMONIAUTO` |  | \[S23 6/15\] |
| Aspect | `VSASPNRM\|FUL` | `VSASP ?` |  |  | `---` on FY23 list; X3700H answers (`FUL`) \[LIVE-D\] |
| Resolution (HDMI) | `VSSCH48P\|10I\|72P\|10P\|10P24\|4K\|4KF\|8K\|AUTO\|OFF` | `VSSCH ?` |  |  | \[S23 6/15\]; settable only with video conversion on \[CUS profile\] |
| Resolution (legacy) | `VSSC…` | `VSSC ?` |  |  | `---` on FY23 |
| Video processing | `VSVPMAUTO\|GAME\|MOVI\|BYP` | `VSVPM ?` |  |  | \[S23 6/15\] |
| HDMI audio out | `VSAUDIO AMP\|TV` | `VSAUDIO ?` |  |  | \[S23 6/15\] |
| Vertical stretch | `VSVST ON\|OFF` | `VSVST ?` |  |  | `---` |
| Picture mode | `PVOFF\|STD\|MOV\|VVD\|STM\|CTM\|DAY\|NGT` | `PV?` |  |  | `---` on FY23 list; X3700H answers (`PVOFF`) \[LIVE-D\]. Deviceinfo label order differs from wire order (Standard, Movie, Vivid, Streaming, ISF Day, ISF Night, Custom, Off) \[LIVE-D\] |
| Contrast / brightness / saturation | `PVCN\|PVBR\|PVST UP\|DOWN\|nnn` | `PVCN ?` … |  | 000–100 |  |
| Noise reduction | `PVDNR OFF\|LOW\|MID\|HI` | `PVDNR ?` |  |  |  |
| Enhancer | `PVENH nn` | `PVENH ?` |  | 00–12 |  |
| HDMI-CEC, ARC, TV audio switching, power-off control, power saving, smart menu, pass-through (+source), RC select, OSD volume/info, now-playing display, 4K signal format, TV format | — | — | — |  | No telnet token; 10443 `/ajax/video` only \[CUS profile `video_web`\]. Lib toggles CEC with IR codes `RCKSK0410826/827` \[LIB const.py\] |

### 3.12 System

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Dimmer | `DIM BRI\|DIM\|DAR\|OFF\|SEL` | `DIM ?` | `DIM BRI` | `DRK` rejected | \[S23 8/15\] |
| Sleep | `SLPOFF`, `SLPnnn` | `SLP?` |  | 001–120 | \[S23 6/15\] |
| Auto standby (main) | `STBY15M\|30M\|60M\|OFF` | `STBY?` |  |  | \[S23 6/15\] (lib also maps 2H/4H/8H) |
| Auto standby (Z2/Z3) | `Z2STBY2H\|4H\|8H\|OFF` | `Z2STBY?` |  |  | \[S23 9/15\] |
| ECO | `ECOON\|AUTO\|OFF` | `ECO?` |  |  | \[S23 6/15\] |
| Triggers | `TR1 ON\|OFF`, `TR2 …` | `TR?` | `TR1 ON` … |  | X3800H: TR1 only; X4800H: 1–3 \[S23 7–8/15\]. X3700H reports only `TR1` \[CAP\] |
| Bluetooth transmitter | `BTTX ON\|OFF\|SP\|BT` | `BTTX ?` | `BTTX ON` + `BTTX SP` |  | \[S23 7/15\]; X3700H advertises `BTTX`/`Transmitter` \[LIVE-D\] |
| Remote / panel lock | `SYREMOTE LOCK ON\|OFF`, `SYPANEL LOCK ON\|OFF`, `SYPANEL+V LOCK ON` | — |  |  | \[S23 7/15\] |
| System reset | `SYRST` | — |  |  | Destructive \[S23 7/15\] |
| Network restart | `NSRBT` | — |  |  | \[S23 7/15\] |
| Setup menu / cursor | `MNMEN ON\|OFF`, `MNCUP\|CDN\|CLT\|CRT\|ENT\|RTN\|OPT\|INF\|CHL` | `MNMEN?` |  |  | \[S23 7/15\] |
| IR passthrough | `RC<fmt 3><data 7>` e.g. `RCKSK0410002` | — |  | KSK/SHP formats | \[S23 10/15\] |

### 3.13 Zones 2/3 (all need Amp Assign = Zone2 where noted \[S23 9/15\])

| Function | Set | Query | Event/response | Values | Notes |
| --- | --- | --- | --- | --- | --- |
| Source | `Z2<src>`, `Z2SOURCE` (follow main) | `Z2?` | `Z2<src>` | same as SI, plus `SOURCE` | X3700H Deviceinfo.xml lists `SOURCE` first among Zone 2's inputs \[CAP\] |
| Quick select | `Z2QUICKn[ MEMORY]` | `Z2QUICK ?` |  |  |  |
| Channel setting | `Z2CSST\|MONO` | `Z2CS?` |  |  | The sheet says X3800H and later, but the X3700H answers `Z2CSST` and confirmed `Z2CSMONO` \[LIVE-A\] |
| Channel level | `Z2CVFL\|FR nn` | `Z2CV?` |  | 38–62 |  |
| HPF | `Z2HPFON\|OFF` | `Z2HPF?` |  |  |  |
| Tone | `Z2PSBAS nn`, `Z2PSTRE nn` | `Z2PSBAS ?` |  | 40–60 |  |
| Sleep | `Z2SLPOFF\|nnn` | `Z2SLP?` | `Z2SLPOFF` |  | A naive `Z2<rest>` = source parser misreads this (custom shows Zone 2 source `SLPOFF` \[LIVE-D\]) |
| HDMI audio | `Z2HDA THR\|PCM` | `Z2HDA?` |  |  | `Z2HDA PCM` ignored on the X3700H with Zone 2 on \[LIVE-A\] |

### 3.14 Tuner

`TFANUP/DOWN`, `TFAN<6 digits>`, `TFAN?`; RDS name `TFANNAME?` → `TFANNAME<8 chars>` (EU/AU); presets `TPANUP/DOWN`, `TPANnn` (01–56), `TPAN?`, `TPANMEM[nn]`; band/mode `TMANAM|FM|DAB|AUTO|MANUAL`, `TMAN?`; DAB `DADRC`, `DAODR`, `DA ?`. HD Radio (NA, S17): `TFHD…`, `TMHD…`, `TPHD…`, `HD?` → `HDARTIST…`, `HDTITLE…`, `HDALBUM…`, `HDST NAME…`. Region-gated \[S23 8/15\]. X3700H source TUNER is set to DEL \[LIVE-D\].

### 3.15 Now playing / net audio

| Path | Commands | Notes |
| --- | --- | --- |
| Telnet NSE (legacy) | `NSE` → `NSE0..NSE8` UTF-8 lines (`NSE0Now Playing …`, `NSE1<flag>Title`, `NSE2<flag>Artist`, `NSE4<flag>Album`, `NSE5 00:11 100%`); `NSA` ASCII variant; transport `NS9A` play/pause, `NS9B` pause, `NS9C` stop, `NS9D/9E` skip, `NS9H/9I/9J` repeat, `NS9K/9M` random, `NSB nn` preset call | \[S17\]; marked `---` for all FY17 AVRs and replaced by HEOS CLI on HEOS models \[S23 1/15\]. Lib polls `NSE` every 5 s while a net source is selected \[LIB input.py\]. No `NS` or `NSE` line arrived unprompted in 80 s of Spotify on the X3700H \[CAP\]; `NSE` was never queried, so whether it answers a query is **unverified** |
| HEOS CLI (port 1255) | see §1.3 | Gives title/artist/album/station, play state and a real `image_url` \[CUS heos.py\] |

### 3.16 Not on X3700H / not specced

`BL` balance, `PSPAN`, `PSDIM` (dimension), `PSCEN`, `PSCEI`, `VSVST`, `UGIDN`, Auro-3D (no FuncName), Dirac (no FuncName), Front Wide channels (A1H only) \[S23; LIVE-D FuncName list\].

---

## 4. Full state sync on connect

Recommended order (fast core state first, introspection next, then the long tail). Send each line with ≥ 50 ms spacing \[S23 3/15\] (the custom integration uses 100 ms); optionally wait for the matching reply with a short (\~200–300 ms) timeout before sending the next \[S23 3/15 RESPONSE ≤ 200 ms; LIB api.py uses 0.2 s during resync\]. Responses can interleave with unsolicited events: parse every line, never match only the next line.

This is `RESYNC_QUERIES` in `lib/pydenonconnect/client.py`, sent in this order:

1. **Core:** `PW?`, `ZM?`, `MV?` (also yields `MVMAX`), `MU?`, `SI?`, `SV?`, `SD?`, `MS?`, `SSSMG ?`, `MSQUICK ?`, `SPPR ?`
2. **Zones:** `Z2?`, `Z2MU?`, `Z2CS?`, `Z2CV?`, `Z2PSBAS ?`, `Z2PSTRE ?`, `Z2HPF?`, `Z2HDA?`, `Z2SLP?`, `Z2STBY?`, `Z2QUICK ?`, `Z3?`, `Z3MU?`. `Z3?` and `Z3MU?` are sent on every model and are never answered on the X3700H \[CAP\]. Note: custom only sends `Z2?`; lib sends `Z2?`, `Z2MU?`, `Z3?`, `Z3MU?`, `Z2STBY?`, `Z3STBY?` \[CUS device.py; LIB api.py\]
3. **Introspection:** `SSFUN ?`, `SSSOD ?`, `SSQSNZMA ?`, `OPSMLALL ?`, `OPSML ?`
4. **Signal info:** `SSINFAISSIG ?`, `SSINFAISFSV ?`, `SSINFAISFOR ?`, `SYSDA ?`, `SYSMI ?`
5. **Speakers:** `SSSPC ?`, `SSLEV ?`, `CV?`, `SSSDE ?`, `SSCFR ?`, `SSSWM ?`, `SSLFL ?`, `PSSWR ?`, `PSSWL ?` (returns SWL2..4 too), `PSCLV ?`, `PSLFE ?`, `PSFRONT?`
6. **Audyssey/EQ:** `PSMULTEQ: ?`, `PSDYNEQ ?`, `PSREFLEV ?`, `PSDYNVOL ?`, `PSLFC ?`, `PSCNTAMT ?`, `PSGEQ ?`, `PSHEQ ?`
7. **Tone/surround:** `PSTONE CTRL ?`, `PSBAS ?`, `PSTRE ?`, `PSLOM ?`, `PSCINEMA EQ. ?`, `PSCES ?`, `PSNEURAL ?`, `PSSPV ?`, `PSSP: ?`, `PSEFF ?`, `PSDIC ?`, `PSDRC ?`, `PSRSTR ?`, `PSDEL ?`, `PSDELAY ?`, `SSHOS ?`, `PSIMAX ?`, `PSIMAXAUD ?`, `PSIMAXHPF ?`, `PSIMAXLPF ?`, `PSIMAXSWM ?`
8. **Video:** `VSMONI ?`, `VSASP ?`, `VSSCH ?`, `VSVPM ?`, `VSAUDIO ?`, `PV?`, `PVCN ?`, `PVBR ?`, `PVST ?`, `PVDNR ?`, `PVENH ?`
9. **System:** `DIM ?`, `ECO?`, `SLP?`, `STBY?`, `TR?`, `BTTX ?`, `SSVCTZMA ?`, `MNZST?`, `MNMEN?`

Not sent, each never answered in the captures \[CAP\]: `PSDEH ?`, `PSBSC ?` and `PSIMAXSWO ?` (not on the X3700H \[S21\]), `PSRSZ ?` (section 6) and `SSHOSALS ?` (`SSHOS ?` covers the group). The library sends the whole list, then waits up to 15 s for the reply to the last query (`MNMEN?`); sync is complete when it arrives. The receiver answers in order, but a busy one lags seconds behind.

Re-reads on changes (`REFRESH_ON` in `client.py`): `SPPR` change → full sync, because every calibration value changes \[LIVE-A\]; `SI` change → `SSSMG ?` and steps 4–8, because lip sync, Audio Restorer, picture mode, Center Spread and the sound mode group are stored per input \[CAP\]; `MS` change → steps 4–5 and `OPSML ?` \[CUS profile refresh\]; an `OPSMLALL` list that differs from the last one, at its `END` → `OPSML ?` \[LIVE-A; CUS device.py\]; `SSINFAI*` change → `OPSMLALL ?`, `OPSML ?`. A change triggers a re-read only after the first sync and only when a value the library already had changes; the receiver re-sends lists every few seconds while playing (section 6). Re-reads start 1 s after the change, because the receiver answers slowly while switching, and changes that arrive together are read once. Setters for a speaker preset and a sound mode return once their re-read is done. After the main zone turns on (`ZMOFF` to `ZMON`, from this library or anywhere else), every command and query is held, because the receiver ignores them while it starts up (section 6). From standby the hold lasts until the receiver reports `PWON` unasked, or 20 s at most, counted from when it left standby. A `PWON` within 2 s of leaving standby doesn't count: the receiver sometimes sends one at once, before the `ZMON` echo. Standby or the main zone turning off ends the hold. Commands (not the re-read's own queries) also wait for any re-read in progress, from the change that starts it to its last answer, but for 10 s at most: the receiver ignores a command sent just after an input change, and confirms commands slowly while it answers a re-read, such as the one the input reported at start-up triggers (section 6, switch-over check and power-on checks). A command waits until no hold and no re-read is in progress at once, and every setter waits before it compares the new value with the state, since an input change or a power-on brings new values. The reconnect resync and the `resync` action aren't re-reads in this sense, and commands don't wait for them. When another zone already had it on there is no `PWON` to wait for, so the hold is 8 s, which hasn't been measured. Expect silence for queries not applicable in the current state (e.g. `PSDIL ?`, `MNZST ?` with space, `SSHOSALS ?`) \[CAP, CUS profile docs\].

---

## 5. Event parsing notes

- Dispatch by **longest matching prefix** over a known token table; many prefixes overlap (`MV`/`MVMAX`, `MS`/`MSQUICK`/`MSSMART`, `PV`/`PVCN`/`PVST`/`PVSTD`, `PSSWL`/`PSSWL2`/`PSSWR`, `SS…`, `OPSML`/`OPSMLALL`, `Z2`/`Z2MU`/`Z2SLP`/`Z2CV…`) \[CUS parser.py, LIB api.py `_get_event`\].
- `Z2`/`Z3` payload is overloaded: `ON|OFF` = power, digits = volume, `MU…` = mute, a known source code = source, other subcommands (`SLP`, `STBY`, `CS`, `CV`, `HPF`, `PS`, `QUICK`, `HDA`) must be matched explicitly. Custom treats anything else as source (bug, \[LIVE-D\] `SLPOFF`); lib tests `TELNET_SOURCES` membership first \[LIB api.py\].
- `MV` lines whose parameter begins `MAX` are the ceiling, not the volume \[LIB api.py\].
- `MS` lines `QUICK…`/`SMART…` are not sound modes \[LIB soundmode.py, CUS parser.py\].
- Lists (`CV`, `SSLEV`, `SSSDE`, `SSCFR`, `SSFUN`, `SSSOD`, `SSQSNZMA`, `OPSML`, `OPSMLALL`) end with an `END` token. The custom integration accumulates and swaps on END \[CUS parser.py\]. `pydenonconnect` updates each entry in place as it arrives and, at END, drops keys the list didn't include this time (`state.py`). The sound mode lists (`OPSML`, `OPSMLALL`) are the exception: their entries are numbered from 01, and a busy receiver can send only a list's tail or switch to a newer list part way through (section 6). Each is collected and replaces the stored list at END only if its entries ran 01, 02, 03 and so on; otherwise it is dropped and, once synced, asked for once more.
- `SYSDA`/`SYSMI` values are space padded; trim \[CUS profile\].
- Some query forms need a space before `?` (`PSxxx ?`, `VSxxx ?`, `DIM ?`, `MSQUICK ?`, `SSxxx ?`, `PSMULTEQ: ?`, `PSCINEMA EQ. ?`) and some must not have one (`PW?`, `ZM?`, `MV?`, `MU?`, `SI?`, `SV?`, `SD?`, `MS?`, `ECO?`, `SLP?`, `STBY?`, `TR?`, `PV?`, `CV?`, `Z2?`, `Z2MU?`, `MNMEN?`, `MNZST?`, `PSFRONT?`) \[S23 tables\].
- Events for other zones arrive on the same socket; the lib tags DIM, HD, NS\*, MN, PW, RM, SY, TF, TM, TP, TR, UG as all-zone \[LIB const.py `ALL_ZONE_TELNET_EVENTS`\].
- Lines < 3 chars are ignored by the lib \[LIB api.py\].

---

## 6. Live captures on the AVR-X3700H

On 2026-11-07, `tools/capture/capture.py` sent all 151 known queries in eight states. It sent queries only and changed no settings. The redacted recordings are in `tests/fixtures/x3700h/`, and `docs/protocol/x3700h-queries.csv` lists each query's result. Facts in this section carry the tag `[CAP]`.

| State | Answered | What was playing |
| --- | --- | --- |
| `atmos` | 94 | Dolby Atmos (TrueHD), preset 1 |
| `dtsx` | 96 | DTS:X, preset 1 |
| `pcm-stereo` | 95 | PCM 2.0 in Direct |
| `pcm-multich` | 95 | PCM 5.1 at 44.1 kHz, preset 1 |
| `preset2-pcm-multich` | 95 | The same source on preset 2 |
| `heos-spotify` | 96 | Spotify Connect, input `NET` |
| `zone2-on` | 96 | Zone 2 on, preset 1, Neural:X upmix |
| `standby` | 95 | Main zone and Zone 2 in standby |

97 queries were answered in at least one state, by the `answered` column of `docs/protocol/x3700h-queries.csv`. A 98th, `MNZST ?`, only saw a reply meant for `MNZST?` (`reply_seen`). Most of the other 54 are for hardware this model lacks: Zone 3 and 4, Auro-3D, Dirac, DAB and HD Radio, and Marantz-only features.

### Disagreements with Denon's FY21 sheet

| Query | FY21 says | Receiver did |
| --- | --- | --- |
| `PSCES ?` | Not on the X3700H | Answered in every state |
| `PSRSZ ?` | On the X3700H | Never answered; likely only in DSP modes such as Rock Arena, which weren't captured. The `M` the custom integration showed \[LIVE-D\] didn't come from a reply in these captures |

### Standby

The receiver answers 95 queries in standby, the same as when playing. A full resync works with the receiver off, so settings never need to go unavailable overnight. With no signal, `SSINFAISFSV` reads `NON`, `SYSDA` reads `Unknown` and `SSINFAISFOR` reads ` / /.0`; treat these as unknown.

### Unsolicited traffic

While a source plays, the receiver re-sends the whole `OPSMLALL` and `OPSML` list about every 4.5 seconds, 12 to 15 times a minute, along with repeated `SYSDA`, `SYSMI`, `SSINFAISSIG` and `OPINF` lines. It keeps doing so in standby. A minute of capture is about 1,000 lines. The library must compare each list with the last one and update state only when something changed.

### Undocumented lines

| Line | Example | Meaning |
| --- | --- | --- |
| `OPINFASP` | `22222222000000000000000220022000` (32 digits) | One digit per speaker position. Hypothesis: 2 = playing, 1 = installed but silent, 0 = not installed. Stereo shows two 2s, PCM 5.1 six, Atmos and upmixed stereo eight plus four heights. Which position is which isn't confirmed |
| `OPINFINS` | `22222211111111111111` (20 digits) | Input channels, same digit scheme: two 2s for stereo, six for 5.1 |
| `OPSTS` | `0000000000000020000000000220` (28 digits) | Unknown; seen in standby |

### Query forms that matter

- `SSHOS ?` returns the HDMI setup group (`SSHOSCONARC`, `SSHOSPAS` and more), with no `SSHOSALS` line; `SSHOSALS ?` alone is silent.
- `MNZST?` answers; `MNZST ?` with a space doesn't.
- `BTTX ?` answers with two lines on the same code: on/off (`BTTX OFF`) and the output mode (`BTTX SP`). The parser keeps the mode as its own code, `BTTXOUT`.
- `PVSTM` (picture mode Streaming) starts with `PVST` (saturation). Longest-prefix matching alone gets this wrong: treat `PVST` as saturation only when a space and digits follow.

### Sound modes by input

The third digit of each `OPSML` entry is the selected flag (`021` = entry 02, selected). `MS?` reports a status string that often differs from anything that can be sent (see the sound mode table in `docs/SPEC.md`).

| Input | `MS?` reported | Modes offered (`OPSML`) |
| --- | --- | --- |
| Dolby Atmos (TrueHD) | `DOLBY ATMOS` | Stereo, Dolby Audio - Dolby TrueHD, Dolby Atmos/DSur, Dolby Audio - TrueHD + Neural:X, Multi Ch Stereo, Mono Movie, Virtual |
| DTS:X | `DTS:X MSTR` | Stereo, DTS:X MSTR, Multi Ch Stereo, Mono Movie, Virtual |
| PCM 2.0, Pure group | `DIRECT` | Direct, Pure Direct, Auto |
| PCM 5.1 | `MULTI CH IN` | Stereo, Multi Ch In, Multi In + DSur, Multi In + Neural:X, Multi Ch Stereo, Mono Movie, Virtual |
| Network stereo, Music group | `DOLBY AUDIO-DSUR`, later `NEURAL:X` | Stereo, Dolby Audio - Dolby Surround, DTS Neural:X, Multi Ch Stereo, Rock Arena, Jazz Club, Matrix, Virtual |

`OPSMLALL` gives every group at once: 22 entries for PCM 2.0 and 25 for PCM 5.1, across Movie, Music, Game and Pure. Upmixer names change with the input channel count, so the sound mode select must use the receiver's list for the current input.

### Settings that follow the input or the preset

- **Per input:** lip sync (`PSDELAY` read 44, 24, 52 and 0 ms on four inputs), Audio Restorer (Low on `NET`), picture mode (Streaming on `NET`), Center Spread and the sound mode group.
- **Per preset:** subwoofer count (`SSSPCSWF 2SP` on preset 1, `1SP` on preset 2), every channel level, distance and crossover, crossover mode (`SSCFR ALL` or `IDV`), subwoofer mode and LFE low-pass. With one subwoofer, `PSSWL2` and `CVSW2` aren't reported at all, but `SSLEV` still lists `SW2` at 0 dB. Take which channels exist from `SSSPC` and `CV`, never from `SSLEV`.
- **Level adjust is calibration:** in both presets `PSCLV` equals `SSLEVC`, `PSSWL` equals `SSLEVSW` and `PSSWL2` equals `SSLEVSW2`.
- **MultEQ and Dynamic EQ are per input:** in one session, 8K read Audyssey while NET and SAT/CBL read Off, each with its own Dynamic EQ value \[LIVE-A\]. MultEQ Off is often reported with Dynamic EQ On (also in the Atmos and DTS:X captures).
- **Direct mode:** `PSBAS ?` is marked unanswered in six states, Direct among them, but `session.jsonl` shows `PSBAS 50` arriving within about 1 s of the query in every state. The capture's answered check gave up too early; the same happened to `OPSMLALL ?` and `SSCFR ?` in some states. Tone control is still ignored in Direct, per the manual and the write tests below.

### Write tests (2026-12-01)

Most settings in `lib/pydenonconnect/settings.py` were changed and restored on the X3700H, with no input signal, on SAT/CBL (analog) and on Media Player in Direct and in Stereo \[LIVE-A\]. The bullets below list what was covered. The 12 V trigger and quick select weren't tested. Cinema EQ, Neural:X, center spread, speaker virtualizer, input mode and effect speakers weren't reached: each needs a sound mode or signal the test didn't set up.

- **Accepted and echoed:** IMAX subwoofer mode, IMAX audio and both IMAX filters, Bluetooth transmitter and output, dimmer, ECO, auto standby, picture mode, aspect ratio, HDMI audio out, HDMI monitor, video mode, sleep timer, channel trims, All Zone Stereo; in Stereo also tone control, graphic EQ, subwoofer output, Audio Restorer and lip sync.
- **Ignored in Direct, accepted in Stereo:** tone control, graphic EQ, subwoofer output, Audio Restorer and lip sync (`PSDELAY`). Direct and Pure Direct bypass processing.
- **Ignored with no signal in both modes:** Dynamic EQ, LFC, reference level, Dynamic Volume (MultEQ was Off), MultEQ itself, loudness management, headphone EQ, dynamic compression, front speaker A/B, IMAX mode, output resolution, containment amount, LFE level, dialog control, effect level, delay time, noise reduction and the picture levels. Each probably needs a signal, mode or hardware state the test didn't have; none is confirmed.
- **MultEQ on Media Player went from Audyssey to Off during the sweep, cause unknown.** It read Audyssey in Direct and Off shortly after switching to Stereo. Graphic EQ was turned on and off in between, but the owner's manual says graphic EQ can be set only while MultEQ is Off, so its acceptance means MultEQ was already Off by then. Afterwards the receiver ignored every `PSMULTEQ:` value on Media Player and NET, over telnet and over HTTP (`formiPhoneAppDirect.xml`), with no manual condition (Direct, headphones, DTS:X above 48 kHz) in effect. Retry with a signal playing.
- **All Zone Stereo:** the echo of `MNZST ON` arrives after 2.2 to 3.5 s, followed by a second burst of zone lines. A command sent in that burst can stop the receiver sending anything, on every telnet connection, for minutes. It still accepts connections and some commands, and standby flushes the held output. Waiting 3 s after the echo avoided it in two full cycles.
- **Busy receiver:** for about 5 s after power on and while the sound mode changes, replies are slow and some queries get no answer at all. The 2026-12-05 test measured this more closely (below).
- **Speaker and volume setup:** `SSLFL 120`, `SSSWM L+M`, `SSVCTZMAMLV 040` and `SSVCTZMADIS ABS` are each echoed, and restoring works. `SSVCTZMALIM 70` is echoed as `70`, so the volume limit takes a master volume step; the reported `76` is a step too, not one of the documented options.
- **Volume unmutes:** any volume command unmutes the receiver, even one for the current volume. While muted, `MUOFF` arrived right after the `MV575` echo \[LIVE-A\] (2026-12-01). So the library never sends an unchanged volume.
- **Not tested:** speaker sizes, distances and crossovers, which Audyssey calibration sets; the 12 V trigger, which may power connected equipment; quick select recall, which changes input and volume.

### Milestone 4 test (2026-12-05)

The library itself drove the receiver from standby: power on, `NET`, HEOS play (Spotify, 2-ch PCM 44.1 kHz), every mapped sound mode in each group, next and previous, a preset switch and back, center level up and back, and HEOS pause, play, repeat and shuffle. Every value was restored afterwards \[LIVE-A\]. The raw log is in `local/captures/20261205-live-m4/` (gitignored).

- **Power on:** after `ZMON` from standby (echoed in 0.5 s), `MUON` sent 0.5 s later was ignored, and `SINET` sent 3 s later wasn't echoed until 10.5 s after it was sent, long after the library had timed out. Queries sent 1.5 s after the echo went unanswered until about 7 s after it, and a query 12 s after power on was answered at once. The fix was to hold every command and query for 8 s after the main zone turns on, which the re-test below showed is too short. One power-on came up on `SAT/CBL` instead of the last input, with video output active, which looks like HDMI-CEC from the TV or a source; not confirmed.
- **Sound mode lists while busy:** after an input, signal or mode change, `OPSML` lines arrived as slowly as one every 2 to 4 s. Some lists arrived as only their tail (`OPSML 060Jazz Club` to `END`), and one switched version part way through: `030Multi Ch Stereo`, `040Rock Arena` and `050Rock Arena` came from different lists. An `END` from such a tail can also arrive in place of the answer to an `OPSML ?` sent just before it. `state.py` therefore keeps these lists whole (section 5).
- **Mode list in standby:** `OPSML ?` lists placeholder slots: `010Stereo`, `020Stereo`, `031Stereo`, `040Multi Ch Stereo`, `050Mono Movie`, `060Virtual`, with slot 3 selected while `MS?` reports `DOLBY ATMOS`. The library lists each name once.
- **Timing:** a mode change was echoed in 1.1 to 1.8 s, and its new list was complete 4 to 7 s after the command. A group change was confirmed in 5 to 8 s and a preset switch, with its full re-read, in 9.4 s. `PSCLV` read `445` (−5.5 dB) on preset 2 and `57` on preset 1.
- **Group memory:** `NET` started in Music with Neural:X; after Movie modes were tried on it, `MSMUSIC` brought back Neural:X. Media Player had reported Movie with Dolby Surround at power on, but after the test it reported Pure with Direct, although no sound mode command was sent while it was selected. Restored by hand with `MSMOVIE` and `MSDOLBY DIGITAL`. Cause unknown.
- **HEOS:** `player/set_play_state` is followed by `event/player_state_changed`, but `player/set_play_mode` gets only its reply, with no `repeat_mode_changed` or `shuffle_mode_changed` event. HEOS play from standby switched the receiver to `NET` by itself.

### Milestone 4 re-test (2026-12-05)

The same run with the fixes, starting from standby on Media Player with Dolby Surround \[LIVE-A\]. The raw log is `live2.log` in the same folder.

- **Power on:** the 8 s hold is not enough. `ZMON` was echoed 0.5 s after it was sent; `MV20`, sent when the hold ended 8 s later, got no echo. A burst of unasked status lines followed from 8.2 s to 10 s after the echo, with `PWON` 9.3 s after it, and `MUON` sent 10 s after the echo was confirmed in 1.95 s. In the first test `PWON` came 13.5 s after the echo, and `SINET`, sent before it, was echoed 10.5 s late, just before `PWON`: the receiver seems to accept commands once it has reported `PWON`. Neither run had sent `PW?`, so `PWON` came unasked. The library now holds until `PWON` (section 4). This power-on again came up reporting `SAT/CBL` with Stereo in Music.
- **Sound modes:** all 20 mode selections across Music, Movie and Game returned with the mode they asked for, in 5.5 to 7 s each, including Rock Arena, Jazz Club and Matrix in Music. `MSRIGHT` from Virtual in Game went to Direct and `MSLEFT` came back to Virtual. After `MSMUSIC`, `NET` was back on Neural:X without a mode command.
- **HEOS:** repeat and shuffle read the new values as soon as `set_play_mode` returned.
- **Mode list in standby:** listed six names, each once.
- **Restore:** Media Player came back with Movie and Dolby Surround, so the Pure Direct change from the first test didn't recur.

### Power-on check (2026-12-05)

A third power-on from standby, with the hold that waits for `PWON` \[LIVE-A\]. The raw log is `poweron.log` in the same folder.

- **Two `PWON` lines:** this time the receiver sent `PWON` 0.1 s after `ZMON` was sent, before the `ZMON` echo (0.5 s), and a second `PWON` 9.1 s after the echo, inside the unasked status burst. In the two earlier runs only the late one came. Because `PW` was already `ON` when `ZM` turned on, the library took it for another zone's power-on and held for the fixed 8 s, and `MV20` sent then was ignored again.
- **After the late `PWON`:** `MUON` sent 0.9 s after it was confirmed.
- **Fix:** a `PWON` within 2 s of leaving standby no longer ends the hold, and an early `PWON` followed by `ZMON` counts as a power-on from standby (section 4).
- **Re-check with the fix:** a fourth power-on, logged in `poweron2.log`, again sent `PWON` 0.1 s after `ZMON` was sent and again 9.2 s after its echo. The library held through the early one. `MV20`, sent as the late `PWON` arrived, was confirmed in 0.12 s, and `MUON` after it in 0.06 s. The receiver came up reporting `SAT/CBL` once more.
- **Slow after the hold:** when the hold ended, the library sent its full re-read (59 queries) and the replies ran for about 4 s. `SIMPLAY`, sent as the re-read finished going out, was confirmed 4.1 s after it was sent, so the library's 2 s command timeout reported it as failed though it took effect. Earlier input changes away from start-up were confirmed in 1.2 to 1.7 s. The re-read was started by the input the start-up report switched to (`SAT/CBL`), 0.8 s before the late `PWON`. Fix: after a power-on from standby, commands also wait for that re-read to be answered (section 4).
- **Input:** the receiver again came up reporting `SAT/CBL` with Stereo in Music, the third time in three power-ons from Media Player. `SIMPLAY` brought back Movie with Dolby Surround.

### Network sources

With Spotify Connect playing on input `NET`, no `NS` or `NSE` line arrived in 80 seconds of listening. `NSE` was never queried, so whether it answers a query is still open. Now-playing on this model uses the HEOS CLI (`docs/protocol/HEOS.md`).

### Zone 2

Zone 2 queries answer whether the zone is on or off, so its state can be read at any time.

### Zone 2 check (2026-12-06)

The library drove Zone 2 from standby, with the main zone off, and restored every value afterwards \[LIVE-A\]. The raw logs are `zone2.log`, `zone2b.log` and `restore.log` in `local/captures/20261206-zone2/`.

- **Power on from standby:** `Z2ON` was echoed in 0.5 s. It brings the same start-up as the main zone, and the receiver sent no `PW` line besides these:
  - an early `PWON` before the echo, seen in two of three runs;
  - a late `PWON`, with `Z2ON` again, 9.3 s and 11.6 s after `Z2ON` was sent.
- **Commands during start-up:** a bass probe was ignored or confirmed late in the first 4 s, then confirmed from 4 to 6 s. `Z2TV`, sent 7.5 s in, got no echo. `Z2SOURCE`, at 9.6 s, was confirmed only with the late `PWON`. `Z2DVD`, sent 1.6 s after the late `PWON`, was confirmed 2 s later. In the first run, `Z210` and `Z2MUON` sent right after the echo were ignored, and `Z2OFF` took 2.6 s. The library now holds after a zone's power-on from standby just as after the main zone's (section 4).
- **While Zone 2 is off:** `Z2MUON`, `Z210` and `Z2PSBAS 52` got no echo, and none took effect. After `Z2OFF`, `Z2MU?` answers `Z2MUOFF` even if the zone was muted.
- **An input while Zone 2 is off turns it on:** with the main zone on, `Z2TV` was echoed after 2.2 s, then `Z2ON` and `Z2SLPOFF`. Zone 2 was turned off again 8 s later (`zone2off.log`). The other zone settings weren't tried while the zone was off, since any of them might turn it on too. Volume, mute, input and settings are refused while a zone is off; turning it on is left to the power command.
- **Volume:** `Z2UP` and `Z2DOWN` step 1 dB (`Z210` → `Z211`) and unmute, with `Z2MUOFF` after the new volume. Mute and unmute were echoed in 0.06 s.
- **Follow main:** `Z2SOURCE` is echoed as `Z2SOURCE`, and `Z2?` then reports `Z2SOURCE` as the zone's input.
- **Settings, with Zone 2 on:** each was echoed in under 0.1 s and restored:
  - bass and treble (`Z2PSBAS 55`, `Z2PSTRE 47`);
  - channel levels (`Z2CVFL 52`, `Z2CVFR 48`; the receiver answers a level change with both channels);
  - high pass filter (`Z2HPFON`), channel setting (`Z2CSMONO`), sleep (`Z2SLP010`) and auto standby (`Z2STBY2H`).
- **HDMI audio:** `Z2HDA PCM` got no echo and the setting stayed `THR`. The input was DVD (HDMI) with the main zone off; the condition isn't known, so the setting isn't offered.
- **Not tried:** quick select recall, which can change the zone's volume, so zone quick select is disabled by default; Zone 3, which the X3700H doesn't have.

### Switch-over check (2026-12-06)

Home Assistant ran the receiver steps of a theater script through Denon Connect after the old integrations were removed \[LIVE-A\]. The script had Music Assistant start AirPlay, waited for `HEOS Music` and for "Dolby Audio - Dolby Surround" in the mode list, then selected that mode.

- **An input change brings its remembered mode first:** the input became `NET` (HEOS Music) with the mode still Stereo. 0.6 s later the receiver reported `MSDOLBY AUDIO-DSUR`, the mode HEOS Music had last used. The `OPSML` list that selects it arrived 6.3 s after that. Until then the old input's list still marked Stereo as selected, and it offered Dolby Surround too, so the script's wait passed at once.
- **The current mode's command gets no echo:** the library sent `MSDOLBY DIGITAL` while the list was stale, and it timed out. Sent again later, with Dolby Surround selected and the list current, it got no `MS` line at all, only the `OPSMLALL` push every few seconds that playback brings (`msresend.log` in `local/captures/20261206-switchover/`). That contradicts Denon's FY23 rule E, which says re-selecting the current mode returns it. The X3700H treats a sound mode like every other setting: a command for the value it already has goes unanswered. The sound mode setter now waits for any re-read in progress before it compares, so it sees the new input's list.
- **Commands just after an input change:** a script that selected an input and then set the volume failed: `MV53`, sent as soon as the input change was confirmed, got no echo. A probe then switched between two inputs and sent a 0.5 dB volume step at set delays after each input echo, restoring the input and volume after (`inputdeaf.log`, same folder). Sent 0.02 s after the echo, the step was ignored. Sent 0.9 s and 1.2 s after, it was confirmed in 0.1 s. Sent 2.6 s and 5 s after, while the library's re-read of the input's settings was being answered, it was confirmed in 5.6 s and 4.9 s, past the 2 s command timeout. The input commands themselves took 1.2 to 7 s to confirm when they overlapped a re-read. Every command now waits for any re-read in progress (section 4). That re-read starts 1 s after the input change, so it also covers the window in which the receiver ignores commands. With that change, the same steps run from Home Assistant (Apple TV, volume, NVIDIA Shield, volume) had both volume commands confirmed, each about 6.5 s after its input change. A later check of 1.0.0 from standby (turn on, NVIDIA Shield, volume, Apple TV, volume; times from Home Assistant's history of the media player) passed the power-on steps, but `SIMPLAY` timed out: the receiver switched about 2 s after the command, while it was still answering a re-read. 1.0.0 counted the 10 s cap from when the re-read task started, and that task had started at power-on, was held while the receiver started up, and was extended by the input and mode changes, so the command didn't wait. The cap now counts from each command's own wait. With that, the same check passed: the input went out once the receiver had started (9.2 s after the power-on), and each volume command once its input's re-read was answered, 7.5 s and 8.8 s after the input change.
- **Power-on, then an input:** a script that turned the receiver on from standby and then selected Apple TV had its input command held about 8 s while the receiver started up, and finished in 11 s with no timeout.
- **Center level needs a center channel:** while comparing the integrations side by side earlier the same day, `PSCLV 575` sent in Stereo got no echo. After a switch to Dolby Surround the same command was confirmed, and the level was set back to `57`. No other mode was tried. The library doesn't gate it, since which modes drive the center isn't known for every input; the error says the receiver ignored the change.

## 7. When settings apply

Each rule below has a source: the AVR-X3700H owner's manual (pages under `https://manuals.denon.com/AVRX3700H/NA/EN/`, read 2026-12-01), a footnote in Denon's protocol sheets, or the live tests in section 6. `lib/pydenonconnect/settings.py` turns the rules it can check from telnet state into gates, which refuse a change and say why without sending it. Rules that depend on something telnet doesn't show (the input signal, headphones, the speaker wiring) become the reason given when the receiver ignores a change.

**Storage.** Surround parameters are stored per sound mode (manual, Surround Parameter page `GFNFSYvdfworfs`). MultEQ, Dynamic EQ, Reference Level Offset, Dynamic Volume, LFC and Containment Amount are stored per input (Audyssey page `GFNFSYphwaueoj`), as are tone (`SEHFSYrsdmuabm`), channel level adjust (`SEHFSYqmvyxgdd`) and Picture Adjust (`GFNFSYafailgul`).

| Setting | Applies when | Source | In the library |
| --- | --- | --- | --- |
| MultEQ | Not in Direct or Pure Direct. Needs Audyssey Setup. Turned Off automatically with headphones. Audyssey menu unavailable with DTS:X above 48 kHz | `GFNFSYphwaueoj` | Gate: Direct. Ignored: reason |
| Dynamic EQ, Dynamic Volume, LFC | MultEQ not Off. Not in Direct, Pure Direct or Virtual:X modes | `GFNFSYphwaueoj` | Gate: Direct, MultEQ Off |
| Reference Level Offset | Effective only while Dynamic EQ is On, so needs MultEQ on | `GFNFSYphwaueoj` | Gate: MultEQ Off |
| Containment Amount | LFC On | `GFNFSYphwaueoj` | Gate: Direct, MultEQ Off, LFC Off |
| Graphic EQ | MultEQ Off. Not in Direct or Pure Direct | `GFNFSYuyviicam` | Gate: Direct, MultEQ on |
| Headphone EQ | Headphones connected | `GFNFSYuyviicam` | Ignored: reason |
| Tone control, bass, treble | Not in Direct or Pure Direct. Not while Dynamic EQ is On. Not with no audio signal or with HDMI Audio Out set to TV. Bass and treble need tone control On | `SEHFSYrsdmuabm` | Gate: Direct, HDMI audio TV, Dynamic EQ On (tone); tone control Off (bass, treble) |
| Cinema EQ | Not in Direct, Pure Direct, Stereo or the original sound modes | `GFNFSYvdfworfs` | Gate: Direct, Pure Direct, Stereo |
| Loudness Management | Dolby Digital, Dolby Digital Plus, TrueHD or Atmos input | `GFNFSYvdfworfs` | Ignored: reason |
| Dynamic Compression | Dolby or DTS input. Auto not for DTS | `GFNFSYvdfworfs` | Ignored: reason |
| Dialog Control | DTS:X input that supports it | `GFNFSYvdfworfs` | Ignored: reason |
| LFE level | The signal has an LFE channel | `GFNFSYvdfworfs` | Ignored: reason |
| Speaker Virtualizer | Dolby Atmos, Dolby Surround or "+Dolby Surround" modes, and only without height or surround speakers | `GFNFSYvdfworfs` | Gate: sound mode. Ignored: reason |
| DTS Neural:X | DTS:X or DTS:X MSTR mode | `GFNFSYvdfworfs` | Gate: sound mode |
| Center Spread | Not in the manual. Works in Dolby Surround | section 6, FY21 sheet | Gate: Dolby Surround |
| Effect Level | Rock Arena, Jazz Club, Mono Movie, Video Game | `GFNFSYvdfworfs` | Gate: sound mode |
| Delay Time | Matrix | `GFNFSYvdfworfs` | Gate: sound mode |
| Subwoofer on/off | Direct or Stereo with Subwoofer Mode LFE + Main | `GFNFSYvdfworfs` | Ignored: reason. Not a gate: the receiver echoed it in Stereo with LFE |
| IMAX | On only for IMAX DTS 5.1 content; not with headphones | `GFNFSYvdfworfs` | Ignored: reason |
| IMAX filters and subwoofer mode | IMAX Audio Settings Manual | `GFNFSYvdfworfs` | None: the receiver echoed them on Auto |
| Audio Restorer | Analog input or PCM at 44.1 or 48 kHz. Not in Direct or Pure Direct | `GFNFSYqdawoiqw`, section 6 | Gate: Direct. Ignored: reason |
| Lip sync (`PSDELAY`) | Ignored in Direct with no signal, accepted in Stereo | section 6 only | Gate: Direct |
| Front speaker A/B | Amp Assign set to Front B | FY20, FY21, FY23 sheets `@9`; `GFNFSYvpauanet` | Ignored: reason |
| Channel level adjust | Only speakers currently playing (the ones `CV` lists). Not with HDMI Audio Out set to TV | `SEHFSYqmvyxgdd` | Gate: both |
| All Zone Stereo | Not with HDMI Audio Out set to TV | `GFNFSYecctxnhb` | Gate |
| Picture Mode | HDMI assigned to the input, no 4K or 8K signal, Video Mode not Bypass, i/p Scaler on, not in IMAX DTS modes | `GFNFSYafailgul` | Gate: Video Mode Bypass. Ignored: reason |
| Contrast, brightness, saturation, noise reduction, enhancer | As Picture Mode, and Picture Mode set to Custom | `GFNFSYafailgul` | Gate: Bypass, not Custom. Ignored: reason |
| Output resolution | HDMI assigned, no 4K or 8K input, i/p Scaler on, not in IMAX modes | `GFNFSYmlxuhedk` | Ignored: reason |
| Setting the current value | The receiver doesn't echo a command for the value it already has (power, mute, volume, input and settings, live). Any volume command also unmutes | section 1.1, section 6 | Every setter returns without sending |

The manual's Surround Parameter Table PDF (the mode-by-parameter matrix) and its table of modes per input signal are images and haven't been read.

**Gaps the manual opens.** Room Size (Rock Arena, Jazz Club, Mono Movie, Video Game) isn't a setting yet. The manual lists a −20 dB muting level and a 60 to 80 volume limit. The live check in section 6 found that the limit is a master volume step (`SSVCTZMALIM 70` echoes `70`, and the receiver reports `76`). Whether the receiver accepts a −20 dB muting level, and which limit steps it takes, still need checking.

**Value sets on the X3700H.** Where Denon's documents differ by model, the library follows the X3700H:

- Speaker Select (`PSSP:`) offers only Floor and Floor & Height \[S21 rows 403–405\], as does `Deviceinfo.xml`. `PSSP:FR` is gone from the library.
- The IMAX high-pass and low-pass filters have no 70 Hz step \[S21 rows 487, 489\], per `Deviceinfo.xml` and the manual. `070` is gone from the library, although the receiver echoed `070` live \[LIVE-A\].
- Delay Time (`PSDEL`) moves in 3 ms steps up to 60 ms and 10 ms steps above \[S23 7/15\], as in `Deviceinfo.xml`.
- Effect level reads `00` outside the modes it applies to, and a subwoofer level of `00` means off \[S21 row 30\]. The library reads a value outside a number's range as unknown.
- `PSSWL` carries both on/off and a level on one code \[S21 row 438\]. On the X3700H the sheet lists only `00` (off) and 38 to 62 for it; `PSSWL ON` and `OFF` are FY17 to FY20 only. The library offers the level and reads `00` as unknown.

