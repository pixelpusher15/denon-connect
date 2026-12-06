Tags as in `docs/PROTOCOL.md`: `[LIVE-A]` verified live on a test AVR-X3700H, `[LIVE-D]` observed in Home Assistant state and diagnostics for a test AVR-X3700H, `[LIB]` denonavr 1.3.3, `[HA]` core integration source, `[CUS]` custom 1.1.2 source, `[S23]` FY23 spec.

## 0. Inventory summary

|  | Official `denonavr` | Custom `denon_avr` |
| --- | --- | --- |
| Entities | **1**: `media_player.…` (zone2/zone3 options off) | **168** registry entries: **130 enabled** + **38 disabled by integration** (26 channel trim/distance numbers for 13 unconfigured channels, 6 crossover selects, 6 speaker-size selects) |
| By domain (enabled) | media\_player 1 | media\_player 2, sensor 7, binary\_sensor 1, select 49, switch 21, number 47, button 3 (= 130) |
| Devices | 1 (model "Denon AVR-X3700H", hw `avr-x-2016`, no sw\_version, serial not set on device) | 6: main "AVR-X3700H" (23 entities, sw 3.139.173, serial [redacted], MAC connection) + sub-devices Audio (23), Speakers (83 incl. 38 disabled), Video (18), Picture (6), Graphic EQ (15), linked via `via_device_id` |
| Entity category (custom, from code) | — | sensors from SSINFAI/SYS\* and the Sound Mode sensor, connectivity: `diagnostic`; every switch, number, button and every select except Sound Mode / Sound Mode Group: `config`; media players and Volume sensor: none |
| Options | `show_all_sources`, `zone2`, `zone3`, `update_audyssey`, `use_telnet` (default true for new installs) | none (no options flow) |
| Services | `denonavr.get_command`, `denonavr.set_dynamic_eq`, `denonavr.update_audyssey` | none |
| Diagnostics | yes (entry data/options, receiver type/port/telnet health, per-zone power/state/volume/input lists/sound mode/dynamic\_eq) | yes (device identity, 128 FuncNames, zones, sources, channels, labels, ranges, sound-mode lists, full state) |

## 1. Media player core (main zone)

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Main zone entity | `media_player.…` (device\_class receiver) | `media_player.…` (device\_class receiver) | — | Both run telnet side by side \[LIVE-A\] |
| State | on/off/playing/paused/idle (stopped→idle) | off/on; playing/paused when HEOS reports an active now-playing | `ZM`; HEOS `player_state_changed` | Official derives playing from NSE; custom from HEOS |
| Turn on/off | `ZMON`/`ZMOFF` (PWON/PWSTANDBY if DeviceZones = 1) | `ZMON`/`ZMOFF` | `ZM` \[S23 5/15\] | Neither waits 1 s after PWON \[S23 4/15 J\] |
| System power (all zones) | — | — (tracked internally `system_power`) | `PW` | Gap: no PW entity |
| Main power switch | — | `switch.…_main_power` (config) | `ZM` | Duplicates media player |
| Volume level | `volume_level` = (dB+80)/100 → 0.58 at −22 dB; set: dB = level×100−80, capped +18 | `volume_level` = raw/ceiling, ceiling = MVMAX (76) → 0.763 at −22 dB; set rounds to 0.5 | `MV`, `MVMAX` \[S23 4/15 I\] | **Official telnet setter `MV{int(dB+80):02d}` truncates half-steps** \[LIB volume.py\]. The two scales differ: 0.58 vs 0.763 for the same volume \[LIVE-D\]. Denon Connect matches the official mapping (`LEVEL_SCALE` in `protocol.py`), with half steps |
| Volume in dB | — | `sensor.…_volume` (dB, measurement, no category) | `MV` | Read-only; no dB setter entity in either |
| Volume step | `MVUP`/`MVDOWN` | `MVUP`/`MVDOWN` | `MV` | Step size set on receiver |
| Mute | `is_volume_muted`, `MUON/OFF` | `is_volume_muted` + `switch.…_main_mute` (config) | `MU` |  |
| Supported features | 69004 (vol set/step/mute, on/off, source, sound mode); adds play/pause/stop/prev/next/play\_media only while a net source is selected | 89533 (adds play/pause/stop/next/prev permanently on main zone) | — |  |
| media\_content\_type | `channel` (music when playing/paused) | `music` only when HEOS active, else none | — |  |
| media\_title when not a net source | input name | none | — |  |
| Icon per source | — | `icon` from source code/name (e.g. `mdi:cast-audio`) | — |  |
| Availability | HTTP/telnet error decorator; polling 10 s skipped while telnet healthy | Unavailable when telnet down; 60 s HTTP StatusLite poll | — |  |
| Connectivity sensor | — | `binary_sensor.…_connectivity` (diagnostic) | telnet link |  |

## 2. Zones

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Zone 2 entity | `media_player.<name>_zone2` when option `zone2` on | `media_player.…_zone_2` (features 3468) | `Z2`, `Z2MU` | Custom zone list from Deviceinfo DeviceZones (2) |
| Zone 3 | option `zone3` | created when DeviceZones = 3 | `Z3` | X3700H has 2 zones \[LIVE-D\] |
| Zone power/volume/source | `Z2ON/OFF`, `Z2nn`, `Z2<src>` | same; volume step implemented as raw ± step | \[S23 9/15\] |  |
| Zone mute | `Z2MU?` queried at connect | not queried at connect (`is_volume_muted` null \[LIVE-D\]) | `Z2MU` | Custom gap |
| Zone source parsing | `Z2<param>` mapped to SI only if param in source set | any non-ON/OFF/MU/digit payload stored as source → Zone 2 source = `SLPOFF` \[LIVE-D\] | `Z2SLP`, `Z2STBY`, `Z2CS` … | Custom bug |
| Zone sound mode | — | — | n/a | Zones have no MS |
| Zone tone, channel level, HPF, CS, sleep, auto-standby, HDMI audio, quick select | — (lib has Z2STBY only) | — | \[S23 9/15\] | Gap; Denon Connect has all but HDMI audio, which the X3700H ignored \[LIVE-A\] |
| All Zone Stereo | sound mode `ALL ZONE STEREO` in list → `MNZST ON`; leaving → `MNZST OFF` | `switch.…_all_zone_stereo` (config) | `MNZST`; MS reports `ALL ZONE STEREO` | Custom derives state from MS; queries `MNZST ?` (spec form is `MNZST?`) |

## 3. Sources

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Source list | `source_list` (11, alphabetical): renamed inputs plus Bluetooth and HEOS Music | `source_list` (9, receiver order): renamed inputs | Official: HTTP Deviceinfo InputSource + AppCommand GetRenameSource/GetDeletedSource. Custom: `SSFUN ?` + `SSSOD ?` | Official also lists Bluetooth and HEOS Music (not in SSFUN output on this unit) \[LIVE-D\]. Official re-fetches sources over HTTP on **every** `SS*` telnet event \[LIB input.py\] |
| Hidden sources | honoured unless `show_all_sources` | honoured (`SSSOD … DEL`) | `SSSOD` |  |
| Select source | `SI<code>`; HEOS favourites via `ZM<FAVORITEn>`; Online Music/Internet Radio etc. via CHANGE\_INPUT\_MAPPING | `SI<code>` | `SI` |  |
| Current source | `source` = renamed name | `source` = renamed name | `SI` |  |
| Input (audio) mode | — | `select.…_input_mode` (options from Deviceinfo labels No Input/Auto/HDMI/Digital/Analog/7.1CH IN/ARC/eARC) | `SD` | ARC/eARC/NO are event-only per spec; selecting them may be ignored |
| Video select | — | — (value parsed, no entity) | `SV` | Gap |

## 4. Sound modes

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Sound mode list | `sound_mode_list`: 23 fixed generic keys (MUSIC, MOVIE, GAME, AUTO, STANDARD, VIRTUAL, MATRIX, ROCK ARENA, JAZZ CLUB, VIDEO GAME, MONO MOVIE, SUPER STADIUM, CLASSIC CONCERT, WIDE SCREEN, DIRECT, PURE DIRECT, DOLBY DIGITAL, DTS SURROUND, AURO3D, AURO2DSURR, MCH STEREO, STEREO, ALL ZONE STEREO) | `sound_mode_list`: OPSMLALL ∪ OPSML (12 on 2-ch PCM) | Official: static map \[LIB const.py\]. Custom: `OPSMLALL ?`/`OPSML ?` | Official list contains modes this unit cannot select (Auro, Wide Screen, Super Stadium, Classic Concert) |
| Current sound mode | `sound_mode` = generic key (e.g. `DTS SURROUND`) | `sound_mode` = OPSML selected display name (e.g. `DTS Neural:X`), else raw MS | `MS`, `OPSML` flag digit |  |
| Raw MS | attribute `sound_mode_raw` (e.g. `NEURAL:X`) | `sensor.…_sound_mode` (e.g. `NEURAL:X`, diagnostic) | `MS` |  |
| Select sound mode | sends `MS<generic key>`: `MSDOLBY DIGITAL` → Dolby Surround, `MSDTS SURROUND` → Neural:X on 2-ch PCM | sends override or upper-cased display name: `MSDOLBY AUDIO-DSUR` (**not accepted** \[LIVE-A\]); `MSDTS NEURAL:X` for "DTS Neural:X" (not in spec; acceptance unverified) | `MS` | Official tokens work for these two \[LIVE-A\]; `MSNEURAL:X`, `MSDOLBY SURROUND` also rejected \[LIVE-A\] |
| Sound mode select (current group) | — | `select.…_sound_mode` (options = OPSML list, no category) | `OPSML ?`, `MS` | Same setter bug as above |
| Genre group | — | `select.…_sound_mode_group` (Movie/Music/Game/Pure) | `SSSMG ?`; set `MSMOVIE`/`MSMUSIC`/`MSGAME`/`MSPURE DIRECT` | Genre names from Deviceinfo SoundMode/Genre \[LIVE-A for commands\] |
| Mode info text | — | `sensor.…_mode_info` (diagnostic) | `SYSMI ?` |  |
| Next/previous mode | (lib only) | — | `MSRIGHT`/`MSLEFT` | Gap |
| Quick select | (lib only) | `select.…_quick_select` (options Quick Select 1–4, config) | `MSQUICKn`, `MSQUICK ?`, names `SSQSNZMA ?` | `unknown` while MSQUICK = 0 (nothing recalled). No store (MEMORY) entity |
| Re-query after mode/source change | — | coalesced re-query of OPSML/audio info/speaker data | §4 of protocol doc |  |

## 5. Audio info sensors

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Sample rate | — | `sensor.…_sample_rate` (diagnostic) | `SSINFAISFSV ?` | `NON` → None |
| Channel format | — | `sensor.…_audio_format` (diagnostic) | `SSINFAISFOR ?` |  |
| Input signal | — | `sensor.…_input_signal` (diagnostic) | `SSINFAISSIG ?` | Raw numeric code, no decode table |
| Decoder | — | `sensor.…_decoder` (diagnostic) | `SYSDA ?` |  |
| Mode info | — | see §4 | `SYSMI ?` |  |

## 6. Audyssey / EQ

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Dynamic EQ | attribute `dynamic_eq`; service `set_dynamic_eq` | `switch.…_audio_dynamic_eq` (config) | `PSDYNEQ` | Ignored on a preset with no Audyssey calibration \[LIVE-A\], but needs a recheck: Dynamic EQ is also ignored in Direct and with MultEQ Off (docs/PROTOCOL.md section 7); neither confirms by echo |
| MultEQ | — (lib only) | `select.…_audio_multeq` (options Audyssey/Byp.Lr/Flat/Manual/Off, config) | `PSMULTEQ:` | Deviceinfo labels (4) ≠ profile values (5) so humanised wire tokens are shown; `MANUAL` unverified |
| Reference level offset | — | `select.…_audio_reference_level_offset` | `PSREFLEV` |  |
| Dynamic volume | — | `select.…_audio_dynamic_volume` | `PSDYNVOL` |  |
| LFC | — | `switch.…_audio_low_frequency_containment` | `PSLFC` |  |
| Containment amount | — | `number.…_audio_containment_amount` (0–7) | `PSCNTAMT` | Spec range 1–7 |
| Room size | — | `select.…_audio_room_size` | `PSRSZ` |  |
| Audyssey refresh | service `update_audyssey`; option `update_audyssey` polls AppCommand0300 | n/a (telnet push) | HTTP `AppCommand0300.xml` GetAudyssey | Telnet covers all four values |
| Graphic EQ on/off | — | `switch.…_graphic_eq_enabled` | `PSGEQ` |  |
| Graphic EQ bands | — | 9 × `number.…_graphic_eq_{63_hz…16_khz}` (−20..+6 step 0.5) | HTTPS 10443 `/ajax/audio … type=10` | Values unknown while GEQ off/MultEQ on |
| Graphic EQ channel / speaker selection | — | `select.…_graphic_eq_channel`, `select.…_graphic_eq_speaker_selection` | 10443 |  |
| Graphic EQ actions | — | `button.…_graphic_eq_apply`, `…_copy_curve`, `…_default` | 10443 set\_config | Bands staged locally until Apply |
| Headphone EQ | — | — (profile entry gated on HeadphoneEq FuncName, absent) | `PSHEQ` |  |
| Dirac | — | — | `PSDIRAC` (lib only) | Not on X3700H |

## 7. Levels & speakers

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Channel trims | — (lib parses CV) | 12 enabled `number.…_speakers_{center,subwoofer,front_l,front_r,surround_l,surround_r,surround_back_l,surround_back_r,top_front_l,top_front_r,top_rear_l,top_rear_r}_trim` (−12..+12 step 0.5) + 13 disabled (`…_speakers_{surround_back,front_height_l/r,top_middle_l/r,rear_height_l/r,front_dolby_l/r,surround_dolby_l/r,back_dolby_l/r}_trim`) | `CV<ch>`, `CV?` | **No Subwoofer 2 trim** although `CVSW2` is reported \[LIVE-D\]: channel list comes from Deviceinfo `Ch`, which omits SW2. Trims differ from PSCLV/PSSWL \[LIVE-A\] |
| Channel distances | — | same 12 enabled + 13 disabled `…_distance` (m, 0–18 step 0.1, box) | `SSSDE` | No SW2 distance |
| Subwoofer 1 level adjust | — | `number.…_audio_subwoofer_level` (dB, −12..+12 step 0.5) | `PSSWL` |  |
| Subwoofer 2 level adjust | — | — | `PSSWL2` \[LIVE-A\] | Gap (value visible only in SSLEV diagnostics \[LIVE-D\]) |
| Subwoofer level enable | — | `switch.…_speakers_subwoofer_switch` | `PSSWR` |  |
| Center level adjust | — | `number.…_audio_dialog_level` (stays `unknown`) | custom uses `PSDIL`; correct is `PSCLV` \[LIVE-A\] | Custom bug: PSDIL not answered on X3700H; Deviceinfo calls this feature "Center Level Adjust" |
| LFE level | — | `number.…_audio_lfe` (−10..0) | `PSLFE` | Custom encodes/decodes as signed int: sends `PSLFE -5`, parses `PSLFE 05` as +5; spec: `05` = −5 dB \[S23 7/15\], lib negates. Custom bug (code review) |
| Speaker calibration levels | — | — (diagnostics `channel_levels` only) | `SSLEV ?` | Contains C/SW/SW2 adjust values \[LIVE-A\] |
| Speaker size | — | 5 enabled `select.…_speakers_{center,front,surround,top_front,top_rear}_speaker_size` + 6 disabled (front height, top middle, rear height, front/surround/back Dolby) | `SSSPC<GRP>` | No surround-back size entity (SBK is a count group) |
| Subwoofer count | — | `select.…_speakers_subwoofers` | `SSSPCSWF` |  |
| Crossover per group | — | 6 enabled `…_{center,front,surround,surround_back,top_front,top_rear}_crossover` (`unavailable` while mode = All) + 6 disabled | `SSCFR<GRP>` |  |
| Crossover mode / All | — | `select.…_speakers_crossover_speaker_selection`, `select.…_speakers_all_crossover` | `SSCFR IDV\|ALL`, `SSCFRALL` |  |
| LPF for LFE | — | `select.…_speakers_lpf_for_lfe` | `SSLFL` |  |
| Subwoofer mode | — | `select.…_speakers_subwoofer_mode` | `SSSWM` |  |
| Front speaker A/B | — | `select.…_speakers_front_speaker` | `PSFRONT` | Needs Amp Assign = Front B |
| Amp assign | — | `select.…_speakers_amp_assign` | 10443 `/ajax/speakers type=2` | Current value not resolved on this unit |
| Floor layout / height speakers | — | `select.…_speakers_floor_layout`, `select.…_speakers_height_speakers` | 10443 |  |
| Speaker preset | — (lib has `SPPR`) | — | `SPPR` | Gap; after switching, a full re-query is needed and the custom integration does not do one \[LIVE-A\] |
| Reset trims | — | — | `CVZRL` | Gap |

## 8. Tone & surround parameters

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Tone control | — | `switch.…_audio_tone_control` | `PSTONE CTRL` |  |
| Bass / treble | — | `number.…_audio_bass`, `number.…_audio_treble` (−6..+6 step 1) | `PSBAS`, `PSTRE` |  |
| Loudness management | — | `switch.…_audio_loudness_management` | `PSLOM` |  |
| Cinema EQ | — | `switch.…_audio_cinema_eq` | `PSCINEMA EQ.` |  |
| Center spread | — | `switch.…_audio_center_spread` | `PSCES` | Applies only in Dolby Surround \[LIVE-A\] |
| DTS Neural:X | — | `switch.…_audio_dts_neural_x` | `PSNEURAL` | Applies only with DTS:X content \[LIVE-A\] |
| Speaker virtualizer | — | `switch.…_audio_speaker_virtualizer` | `PSSPV` |  |
| Effect level | — | `number.…_audio_effect_level` (0–15) | `PSEFF` | Spec 1–15; DSP modes only |
| Dialog control | — | `number.…_audio_dialog_control` (0–6) | `PSDIC` |  |
| Dynamic compression | — | `select.…_audio_dynamic_compression` | `PSDRC` |  |
| Restorer | — | `select.…_audio_restorer` | `PSRSTR` |  |
| Audio delay (lip sync) | — | `number.…_audio_audio_delay` (ms, 0–200 step 10) | `PSDELAY nnn` | Max below receiver range (spec 0–500); values above need raw command \[LIVE-A\]; step 10 can't represent a value such as 24 |
| Auto lip sync | — | `switch.…_video_auto_lip_sync` | `SSHOSALS` | Defaults to off when unreported |
| IMAX / IMAX audio | — (lib only) | — | `PSIMAX*` | Gap; FuncNames present \[LIVE-D\] |
| Dialog enhancer, bass sync, effect speaker selection, DSP delay time | — (lib only) | — | `PSDEH`, `PSBSC`, `PSSP:`, `PSDEL` | Gaps / some not on X3700H |

## 9. Video

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Video processing mode | — (lib only) | `select.…_video_video_mode` (options Auto/Game/Movi) | `VSVPM` | Missing Bypass; label "Movi" is a humanised wire token |
| HDMI monitor output | — (lib only) | `select.…_video_hdmi_video_output` | `VSMONI` |  |
| Aspect ratio | — | `select.…_video_aspect_ratio` | `VSASP` |  |
| HDMI audio out | — (lib only) | `select.…_video_hdmi_audio_out` | `VSAUDIO` |  |
| Output resolution | — | — (gated on `ResolutionHdmi`; unit advertises `Resolution`) | `VSSCH` | Gap |
| Picture mode | — | `select.…_picture_picture_mode` | `PV` | **Label bug**: receiver reports `PVOFF` \[LIVE-D\] but shows "Standard"; Deviceinfo labels (Standard…Off) are paired by position with wire order (OFF, STD, …), so every option is mislabeled and selecting "Off" sends `PVNGT` (code review) |
| Contrast / brightness / saturation / enhancer | — | `number.…_picture_{contrast,brightness,saturation,enhancer}` | `PVCN`, `PVBR`, `PVST`, `PVENH` | Writes need active HDMI video |
| Noise reduction | — | `select.…_picture_noise_reduction` | `PVDNR` |  |
| HDMI control (CEC) | — | `switch.…_video_hdmi_control` | 10443 `/ajax/video type=3` | Lib has CEC IR codes only |
| ARC | — | `switch.…_video_arc` | 10443 | Greyed out on receiver |
| TV audio switching | — | `switch.…_video_tv_audio_switching` | 10443 |  |
| HDMI power-off control | — | `select.…_video_hdmi_power_off_control` | 10443 |  |
| HDMI power saving | — | `switch.…_video_hdmi_power_saving` | 10443 |  |
| Smart menu | — | `switch.…_video_smart_menu` | 10443 |  |
| HDMI pass-through | — | `switch.…_video_hdmi_pass_through`, `select.…_video_pass_through_source` | 10443 |  |
| RC select | — | `select.…_video_rc_select` | 10443 |  |
| OSD volume / info / now playing | — | `select.…_video_on_screen_volume`, `switch.…_video_on_screen_info`, `select.…_video_now_playing_display` | 10443 type=7 |  |
| TV format | — | `select.…_video_tv_format` | 10443 type=9 |  |
| 4K signal format | — | — (menu not advertised) | 10443 type=8 |  |

## 10. System

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Dimmer | — (lib only) | `select.…_dimmer` | `DIM` |  |
| ECO | — (lib only) | `select.…_eco_mode` | `ECO` |  |
| Sleep timer | — (lib only) | `number.…_sleep_timer` (min, 0–120 step 5) | `SLP` | Custom queries `SLP ?` (spec `SLP?`) |
| Volume scale | — | `select.…_volume_scale` | `SSVCTZMADIS` |  |
| Volume limit | — | `select.…_volume_limit` (`unknown` when the reported value isn't an option; Off/−20/−10/0 dB) | `SSVCTZMALIM` | Receiver reports `76`, not in option set \[LIVE-D\] |
| Muting level | — | `select.…_muting_level` | `SSVCTZMAMLV` |  |
| Auto standby | — (lib only) | — | `STBY` | Gap |
| Triggers | — (lib only) | — | `TR1`, `TR2` | Gap. The X3700H reports only `TR1` \[CAP\] |
| Bluetooth transmitter | — (lib only) | — | `BTTX` | Gap |
| Panel / remote lock | — (lib only) | — | `SYPANEL`, `SYREMOTE` | Gap |
| Menu / cursor remote | — (lib only; `get_command` can tunnel) | — | `MN*` | Gap (remote entity) |

## 11. Network / now playing

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Title / artist / album | `media_title`, `media_artist`, `media_album_name` (falls back to tuner frequency/band/station) | `media_title`, `media_artist`, `media_album_name` while HEOS active | Official: telnet `NSE` polled every 5 s while source ∈ {HEOS Music, Bluetooth, NET}; HTTP NetAudio status skipped for avr-x-2016. Custom: HEOS CLI 1255 | No `NS` or `NSE` line seen in 80 s of Spotify on the X3700H, but `NSE` was never queried, so NSE support is still unverified; S23 says NS ops use HEOS CLI |
| Album art | `media_image_url` = `http://<host>:8080/NetAudio/art.asp-jpg?<hash>` (tested once; disabled after HTTP error) | `media_image_url` = HEOS `image_url` | HTTP / HEOS | Custom doc: goform now-playing returns 403 on HEOS-era firmware (unverified here) |
| Play / pause / stop | telnet `NS9A` / `NS9B` / `NS9C` (only for net sources) | HEOS `set_play_state` (no-op until a pid is known) | NS / HEOS |  |
| Next / previous | HTTP POST `/NetAudio/index.put.asp` CurDown/CurUp | HEOS `play_next` / `play_previous` | HTTP / HEOS |  |
| Play state accuracy | assumes playing on "Now Playing"; pause inferred from own commands | from HEOS events | — |  |
| Tuner info | frequency/band/station via `TFAN?`, `TFANNAME?`; HD radio `HD?` | — | `TF`, `HD` | Tuner hidden on this unit |
| Browse / play\_media | PLAY\_MEDIA flag advertised, no implementation | — | HEOS | Gap |

## 12. Setup / info / device

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Device model | `Denon AVR-X3700H` (UPnP modelName) | `AVR-X3700H` (Deviceinfo ModelName, `*` stripped) | HTTP 60006 / 8080 |  |
| Firmware | — | sw\_version `3.139.173`; diagnostics: AIOS `4.025`, revision | 60006 aios\_device.xml |  |
| Serial / MAC | serial in unique\_id only | serial\_number + MAC connection | 60006 / Deviceinfo |  |
| hw\_version | `avr-x-2016` | `avr-x-2016` | port detection |  |
| Configuration URL | `http://<host>/` | `https://<host>:10443/` | — |  |
| Capability gating | none (fixed feature set) | Deviceinfo `FuncName` (128 on this unit) | 8080 Deviceinfo.xml | Gating misses telnet-only capabilities (e.g. PSCLV, PSSWL2) |
| Diagnostics | receiver type/port/telnet health, zone lists | full discovery + state | — |  |

## 13. Services

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| Raw command | `denonavr.get_command` (`command`: HTTP path, e.g. `/goform/formiPhoneAppDirect.xml?RCKSK0410370`) | — | HTTP 8080 GET | Returns response text; no telnet raw-command service in either. Needed today for PSDELAY > 200, PSCLV, PSSWL2, SPPR \[LIVE-A\] |
| Dynamic EQ | `denonavr.set_dynamic_eq` (`dynamic_eq`: bool, default true) | (switch entity) | `PSDYNEQ` (telnet) or AppCommand0300 |  |
| Audyssey refresh | `denonavr.update_audyssey` | — | AppCommand0300 GetAudyssey |  |

## 14. Discovery / config

| Capability | Official denonavr | denon\_avr custom | Protocol source | Notes |
| --- | --- | --- | --- | --- |
| SSDP matchers | MediaRenderer:1, MediaServer:1, `urn:schemas-denon-com:device:AiosDevice:1` × manufacturers Denon / DENON / DENON PROFESSIONAL / Marantz (12 matchers); ignores HEOS 1/3/5/7; aborts HEOS-only devices that fail to connect | AiosDevice:1, manufacturer Denon only (no Marantz) | SSDP |  |
| Manual discovery | user step with blank host runs `denonavr.async_discover()` (M-SEARCH) | host required | SSDP UDP 1900 |  |
| Unique ID | `<model>-<serial>` (`Denon AVR-X3700H-[redacted]`); falls back to entry id | MAC (`[redacted]`), else serial, else host | 60006 / Deviceinfo |  |
| Reconfigure host | dev branch yes; not in the release tested (`supports_reconfigure: false`) | yes (checks MAC matches) | — |  |
| Options | show\_all\_sources, zone2, zone3, update\_audyssey, use\_telnet | none | — |  |
| Polling | 10 s, skipped while telnet healthy | 60 s HTTP reconcile | — |  |
| Initial entity set | fixed | built at setup from Deviceinfo + one-shot telnet probe; channel entities disabled once for unconfigured speakers | — | Entities added only at setup; new capabilities need reload |

## 15. Gaps neither integration covers (protocol supports; useful for a home theater)

1. Speaker preset select `SPPR 1|2` with automatic full re-query after a change \[S23 7/15, LIVE-A\].
2. Center level adjust `PSCLV` and Subwoofer 2 level `PSSWL2` (also SW3/SW4 where present), plus SW2 channel trim/distance \[LIVE-A\].
3. Working sound-mode setter: per-mode token table (e.g. Dolby Surround → `MSDOLBY DIGITAL`, Neural:X → `MSDTS SURROUND` on PCM) driven by OPSML, with echo confirmation and timeout \[LIVE-A\].
4. Audio delay over the full receiver range (spec 0–500 ms) with correct step \[S23 7/15, LIVE-A\].
5. IMAX mode and IMAX audio settings (`PSIMAX`, `PSIMAXAUD/HPF/LPF/SWO`) — FuncNames present \[LIVE-D\].
6. HDMI output resolution `VSSCH`, video processing Bypass `VSVPMBYP` \[S23 6/15\].
7. Auto standby `STBY`, 12 V trigger `TR1`, Bluetooth transmitter `BTTX` \[S23\].
8. Raw telnet command service with response capture (query → reply lines), not just HTTP GET.
9. Sensors: decoded input signal type (`SSINFAISSIG` code table), active speaker preset, MultEQ-calibration-present indicator (Dynamic EQ silently ignored on uncalibrated preset \[LIVE-A\]; recheck, since MultEQ Off and Direct cause the same), MVMAX/limit in dB.
10. Quick select store (`MSQUICKn MEMORY`), next/previous sound mode (`MSRIGHT/LEFT`), trim reset (`CVZRL`), setup-menu cursor remote (`MN*`).
11. Zone 2 extras: tone, channel level, HPF, stereo/mono, sleep, auto-standby, quick select \[S23 9/15\].
12. Command confirmation semantics: report failure (or revert optimistic state) when no echo arrives, since the receiver silently ignores inapplicable commands \[LIVE-A\].

## 16. Denon Connect status

What the new integration covers so far, by section above. Entity keys and English names are in `custom_components/denon_connect/strings.json`; tiers are in `docs/ENTITIES.md` and `const.py` (`ENABLED_SETTINGS`).

| Section | Covered | Still open |
| --- | --- | --- |
| 1. Media player core | Power, volume with half steps, volume step, mute, source; `volume_level` uses the official mapping (0 to 98 value / 100, so −22 dB is 0.58); playing, paused and idle from HEOS on the network input | Connectivity sensor |
| 2. Zones | Zones 2 and 3 as child devices, turned on in the options flow: power, volume, volume step, mute and input; bass, treble, channel levels FL and FR, high pass filter, channel setting, sleep timer and auto standby, all set on the receiver, and quick select (disabled by default). `Z2SLPOFF`, `Z2UP` and the like are never read as an input; `Z2SOURCE` (follow main) is | HDMI audio (`Z2HDA PCM` ignored); quick select recall and store not tried; Zone 3 untestable on the X3700H |
| 3. Sources | Source list from `SSFUN`/`SSSOD` plus HEOS Music and Bluetooth; input mode (`SD`) with ARC, eARC and No input shown but refused as targets | Video select (`SV`) |
| 4. Sound modes | Sound mode select on the media player, named from `OPSML`, with working commands for every mode verified or documented (`sound_modes.py`); sound mode group select; next and previous buttons; re-read after a mode change; raw `MS` attribute and sensor; quick select (named from `SSQSNZMA`) | Commands for the input-named upmixers and decoders (Dolby, DTS and multichannel inputs), reached by next and previous until tested; quick select store |
| 5. Audio info sensors | Decoder, mode info, sample rate, audio format | Decoded input signal |
| 6. Audyssey / EQ | MultEQ, Dynamic EQ, reference level, Dynamic Volume, LFC, containment amount, graphic EQ on/off, headphone EQ | Graphic EQ bands (port 10443); calibration detection per preset (milestone 4) |
| 7. Levels & speakers | Speaker preset select with a full re-read after a change from anywhere; center and subwoofer 1 to 4 level adjust (`PSCLV`, `PSSWL`…`PSSWL4`, half steps); channel trims from `CV`, Subwoofer 2 included and kept across presets; LFE level (sign correct); subwoofer output; front speaker A/B; LFE low-pass and subwoofer mode (set commands verified live) | Sizes, distances and crossovers (reported; Audyssey sets them, so their setters weren't tested); trim reset |
| 8. Tone & surround | Tone control, bass, treble, loudness management, Cinema EQ, center spread, Neural:X, speaker virtualizer, effect level, dialog control, dynamic compression, restorer, audio delay 0 to 500 ms, delay time, IMAX mode and settings, effect speakers | Auto lip sync (`SSHOSALS ?` is silent on the X3700H) |
| 9. Video | Video mode with Bypass, HDMI monitor output, aspect ratio, HDMI audio out, output resolution, picture mode (labels paired by value), contrast, brightness, saturation, enhancer, noise reduction | HDMI setup items (port 10443) |
| 10. System | Dimmer, ECO, sleep timer, auto standby, 12 V triggers (one per `TR` line the receiver reports; the X3700H reports only `TR1`), Bluetooth transmitter and output, all zone stereo (with a settle time so the receiver doesn't stall), volume scale, muting level | Volume limit (the value is a volume step, the option set isn't known); panel and remote lock (no query answers) |
| 11. Network / now playing | Title, artist, album, art, position and duration on the network input (`NET`) from the HEOS CLI, with play, pause, stop, next, previous, shuffle and repeat | Bluetooth (not checked); tuner |
| 13. Services | `send_command` (raw line, admin only, optional reply with `wait_for`), `resync`, and a diagnostic button to read everything again | Dynamic EQ and Audyssey refresh services aren't needed: the switch and push updates cover them |
| 14. Discovery / config | SSDP for Denon and Marantz `AiosDevice` (HEOS speakers abort); manual setup by address; reconfigure the address, checked against the receiver's ID; options flow for zones | Manual discovery with a blank address |
