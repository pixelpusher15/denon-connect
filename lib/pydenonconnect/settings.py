"""The receiver's settings: how each one is read, written and when it applies.

Every command form and value range here comes from Denon's documents, merged
in docs/protocol/catalog.csv, and the value formats from the X3700H fixtures.
The few speaker and volume setup values Denon doesn't document (LFE low-pass,
subwoofer mode, muting level, volume scale) were verified on the X3700H
(docs/PROTOCOL.md section 6). Sizes, distances and crossovers aren't here:
Audyssey sets them, and changing one may undo its calibration.

When a setting applies comes from the X3700H owner's manual and the live
tests; docs/PROTOCOL.md section 7 lists each rule with its source.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from .parser import Zone
from .protocol import db_to_level, db_to_lfe, level_to_db, lfe_to_db
from .state import State

# Why a setting can't be changed right now, from state the library can see.
# The integration translates these; docs/PROTOCOL.md section 7 cites each.
DYNAMIC_EQ_ON = "dynamic_eq_on"
TONE_CONTROL_OFF = "tone_control_off"
# Zone 2 ignores its settings, volume and mute while it's off (live check).
ZONE_OFF = "zone_off"
NOT_DOLBY_SURROUND = "not_dolby_surround"
NOT_DTS_X = "not_dts_x"
DIRECT_MODE = "direct_mode"
MULTEQ_OFF = "multeq_off"
MULTEQ_ON = "multeq_on"
LFC_OFF = "lfc_off"
HDMI_AUDIO_TV = "hdmi_audio_tv"
CINEMA_EQ_MODE = "cinema_eq_mode"
EFFECT_LEVEL_MODE = "effect_level_mode"
DELAY_TIME_MODE = "delay_time_mode"
SPEAKER_VIRTUALIZER_MODE = "speaker_virtualizer_mode"
PICTURE_MODE_NOT_CUSTOM = "picture_mode_not_custom"
VIDEO_MODE_BYPASS = "video_mode_bypass"
CHANNEL_NOT_PLAYING = "channel_not_playing"
# The likely reason when the receiver ignores a setting, for conditions the
# library can't see (the input signal, headphones, the speaker setup).
AUDYSSEY_CALIBRATION = "audyssey_calibration"
MULTEQ_UNAVAILABLE = "multeq_unavailable"
HDMI_VIDEO = "hdmi_video"
NEEDS_DOLBY_SIGNAL = "needs_dolby_signal"
NEEDS_DOLBY_OR_DTS_SIGNAL = "needs_dolby_or_dts_signal"
NEEDS_DIALOG_CONTROL_SIGNAL = "needs_dialog_control_signal"
NEEDS_LFE_SIGNAL = "needs_lfe_signal"
NEEDS_HEADPHONES = "needs_headphones"
NEEDS_IMAX_CONTENT = "needs_imax_content"
NEEDS_RESTORER_SIGNAL = "needs_restorer_signal"
AMP_ASSIGN_FRONT_B = "amp_assign_front_b"
SPEAKER_VIRTUALIZER_SPEAKERS = "speaker_virtualizer_speakers"
SUBWOOFER_OUTPUT_MODE = "subwoofer_output_mode"
REPORT_ONLY = "report_only"


class SettingBlockedError(Exception):
    """A setting can't be changed in the receiver's current state."""

    def __init__(self, setting: Setting, reason: str, command: str | None = None) -> None:
        super().__init__(f"{setting.key} can't be changed now: {reason}")
        self.setting = setting
        self.reason = reason
        self.command = command


@dataclass(frozen=True, slots=True)
class Codec:
    """Turns a number into the receiver's digits and back."""

    decode: Callable[[str], float]
    encode: Callable[[float], str]


def digits(width: int, offset: int = 0) -> Codec:
    """Whole numbers written with `width` digits, where `offset` means 0.

    digits(2) writes 3 as "03"; digits(2, 50) writes -6 as "44".
    """
    return Codec(
        decode=lambda value: float(int(value) - offset),
        encode=lambda number: f"{round(number) + offset:0{width}d}",
    )


LEVEL = Codec(decode=level_to_db, encode=db_to_level)
LFE = Codec(decode=lambda value: float(lfe_to_db(value)), encode=lambda db: db_to_lfe(round(db)))
SLEEP = Codec(
    decode=lambda value: 0.0 if value == "OFF" else float(int(value)),
    encode=lambda minutes: "OFF" if round(minutes) == 0 else f"{round(minutes):03d}",
)


@dataclass(frozen=True, kw_only=True)
class Setting:
    """One setting: where the receiver reports it and how to change it.

    `command` is everything before the value, so the line sent is the command
    followed by the encoded value. `gate` returns why the setting can't be
    changed right now, or None. `unconfirmed` is the likely reason when the
    receiver ignores a change, for settings that apply only in states the
    library can't see. `timeout` replaces the client's command timeout for a
    slow setting, and `settle` holds every later command for that many seconds
    after the echo, while the receiver is still busy with the change. `zone`
    is the zone the setting belongs to: Zone 2 and 3 lines use the main
    zone's codes (docs/PROTOCOL.md section 3.13).
    """

    key: str
    code: str
    command: str
    map_key: str = ""
    zone: Zone = Zone.MAIN
    gate: Callable[[State], str | None] | None = None
    unconfirmed: str | None = None
    timeout: float | None = None
    settle: float = 0.0

    def raw(self, state: State) -> str | None:
        if self.map_key:
            return state.get_map(self.code, self.zone).get(self.map_key)
        return state.get(self.code, self.zone)

    def blocked(self, state: State) -> str | None:
        return self.gate(state) if self.gate else None

    def read(self, state: State) -> bool | float | str | None:
        """The current value as a switch, number or option key, or None if unknown."""
        raise NotImplementedError


@dataclass(frozen=True, kw_only=True)
class SwitchSetting(Setting):
    on: str = "ON"
    off: str = "OFF"

    def read(self, state: State) -> bool | None:
        value = self.raw(state)
        if value == self.on:
            return True
        if value == self.off:
            return False
        return None

    def encode(self, on: bool) -> str:
        return self.on if on else self.off


@dataclass(frozen=True, kw_only=True)
class SelectSetting(Setting):
    """A named choice. `options` maps the receiver's value to a stable option key.

    `report_only` values are ones the receiver reports but won't accept.
    """

    options: Mapping[str, str]
    report_only: frozenset[str] = frozenset()

    def options_for(self, state: State) -> Mapping[str, str]:
        return self.options

    def read(self, state: State) -> str | None:
        value = self.raw(state)
        return None if value is None else self.options_for(state).get(value)

    def encode_option(self, option: str, state: State) -> str:
        for value, name in self.options_for(state).items():
            if name == option:
                if value in self.report_only:
                    raise SettingBlockedError(self, REPORT_ONLY)
                return value
        raise ValueError(f"{option!r} isn't an option of {self.key}")


@dataclass(frozen=True, kw_only=True)
class QuickSelectSetting(SelectSetting):
    """Quick select, named by the receiver (SSQSNZMA). 0 means none recalled."""

    options: Mapping[str, str] = field(default_factory=dict)

    def options_for(self, state: State) -> Mapping[str, str]:
        names = state.get_map("SSQSNZMA")
        return {
            key[2:]: name
            for key, name in sorted(names.items())
            if key.startswith("QS") and key[2:].isdigit()
        }


# Zone quick selects as the documents list them: Z2QUICK1 to Z2QUICK5.
ZONE_QUICK_SELECTS = {str(number): f"quick_select_{number}" for number in range(1, 6)}


@dataclass(frozen=True, kw_only=True)
class ZoneQuickSelectSetting(SelectSetting):
    """A zone's quick select: as many as the main zone names, 1 to 5 if it names none.

    The X3700H names four (SSQSNZMA); the documents list Z2QUICK1 to 5.
    """

    options: Mapping[str, str] = field(default_factory=lambda: dict(ZONE_QUICK_SELECTS))

    def options_for(self, state: State) -> Mapping[str, str]:
        names = state.get_map("SSQSNZMA")
        numbers = sorted(key[2:] for key in names if key.startswith("QS") and key[2:].isdigit())
        known = {number: self.options[number] for number in numbers if number in self.options}
        return known or self.options


@dataclass(frozen=True, kw_only=True)
class NumberSetting(Setting):
    minimum: float
    maximum: float
    step: float = 1.0
    unit: str = ""
    codec: Codec = field(default_factory=lambda: digits(2))
    # Coarser steps above a point: ((above, step), ...). Delay time moves in
    # 3 ms steps to 60 ms and 10 ms above (FY23 sheet, X3700H Deviceinfo.xml).
    coarse: tuple[tuple[float, float], ...] = ()

    def read(self, state: State) -> float | None:
        """The value, or None if unknown or outside the range.

        Outside the range means "doesn't apply now": effect level reads 00
        outside its sound modes, and a subwoofer level of 00 means off.
        """
        value = self.raw(state)
        if value is None:
            return None
        try:
            number = self.codec.decode(value)
        except ValueError:
            return None
        return number if self.minimum <= number <= self.maximum else None

    def encode(self, number: float) -> str:
        if not self.minimum <= number <= self.maximum:
            raise ValueError(f"{self.key} must be {self.minimum} to {self.maximum}, not {number}")
        start, step = self.minimum, self.step
        for above, coarse_step in self.coarse:
            if number > above:
                start, step = above, coarse_step
        steps = (number - start) / step
        if abs(steps - round(steps)) > 1e-6:
            raise ValueError(f"{self.key} moves in steps of {step}, so {number} isn't valid")
        return self.codec.encode(number)


# State rules, from docs/SPEC.md "Settings that only apply in some states".


def _needs_dynamic_eq_off(state: State) -> str | None:
    return DYNAMIC_EQ_ON if state.get("PSDYNEQ") == "ON" else None


def _needs_tone_control(state: State) -> str | None:
    return TONE_CONTROL_OFF if state.get("PSTONE CTRL") == "OFF" else None


def _needs_dolby_surround(state: State) -> str | None:
    mode = state.get("MS")
    if mode is None or "DSUR" in mode or mode == "DOLBY SURROUND":
        return None
    return NOT_DOLBY_SURROUND


def _needs_dts_x(state: State) -> str | None:
    mode = state.get("MS")
    return None if mode is None or "DTS:X" in mode else NOT_DTS_X


def _not_direct(state: State) -> str | None:
    """Direct and Pure Direct bypass processing, so the receiver ignores these."""
    return DIRECT_MODE if state.get("MS") in ("DIRECT", "PURE DIRECT") else None


def _needs_multeq_on(state: State) -> str | None:
    return MULTEQ_OFF if state.get("PSMULTEQ") == "OFF" else None


def _needs_multeq_off(state: State) -> str | None:
    multeq = state.get("PSMULTEQ")
    return MULTEQ_ON if multeq is not None and multeq != "OFF" else None


def _needs_lfc(state: State) -> str | None:
    return LFC_OFF if state.get("PSLFC") == "OFF" else None


def _needs_hdmi_audio_amp(state: State) -> str | None:
    return HDMI_AUDIO_TV if state.get("VSAUDIO") == "TV" else None


def _needs_picture_custom(state: State) -> str | None:
    picture = state.get("PV")
    return PICTURE_MODE_NOT_CUSTOM if picture is not None and picture != "CTM" else None


def _needs_video_processing(state: State) -> str | None:
    return VIDEO_MODE_BYPASS if state.get("VSVPM") == "BYP" else None


def _needs_mode(reason: str, *modes: str) -> Callable[[State], str | None]:
    """Applies only in the named sound modes, as MS reports them."""

    def gate(state: State) -> str | None:
        mode = state.get("MS")
        return None if mode is None or mode in modes else reason

    return gate


def _not_in_mode(reason: str, *modes: str) -> Callable[[State], str | None]:
    def gate(state: State) -> str | None:
        return reason if state.get("MS") in modes else None

    return gate


def _needs_dolby_atmos_or_surround(state: State) -> str | None:
    mode = state.get("MS")
    if mode is None or mode == "DOLBY ATMOS" or "DSUR" in mode or mode == "DOLBY SURROUND":
        return None
    return SPEAKER_VIRTUALIZER_MODE


def _channel_playing(channel: str) -> Callable[[State], str | None]:
    """A trim applies only to a speaker that's playing, which CV lists."""

    def gate(state: State) -> str | None:
        playing = state.get_map("CV")
        return CHANNEL_NOT_PLAYING if playing and channel not in playing else None

    return gate


def _all(*gates: Callable[[State], str | None]) -> Callable[[State], str | None]:
    """The first reason any of `gates` gives."""

    def gate(state: State) -> str | None:
        return next((reason for check in gates if (reason := check(state))), None)

    return gate


def _named(*values: str) -> dict[str, str]:
    """Options whose key is the receiver's value in lower case."""
    return {value: value.lower() for value in values}


def _hertz(*values: str) -> dict[str, str]:
    """Filter frequencies: "080" becomes the option "80_hz"."""
    return {value: f"{int(value)}_hz" for value in values}


SWITCHES: tuple[SwitchSetting, ...] = (
    SwitchSetting(
        key="dynamic_eq",
        code="PSDYNEQ",
        command="PSDYNEQ ",
        gate=_all(_not_direct, _needs_multeq_on),
        unconfirmed=AUDYSSEY_CALIBRATION,
    ),
    SwitchSetting(
        key="low_frequency_containment",
        code="PSLFC",
        command="PSLFC ",
        gate=_all(_not_direct, _needs_multeq_on),
        unconfirmed=AUDYSSEY_CALIBRATION,
    ),
    SwitchSetting(
        key="tone_control",
        code="PSTONE CTRL",
        command="PSTONE CTRL ",
        gate=_all(_not_direct, _needs_hdmi_audio_amp, _needs_dynamic_eq_off),
    ),
    SwitchSetting(
        key="cinema_eq",
        code="PSCINEMA EQ.",
        command="PSCINEMA EQ.",
        gate=_not_in_mode(CINEMA_EQ_MODE, "DIRECT", "PURE DIRECT", "STEREO"),
    ),
    SwitchSetting(
        key="loudness_management",
        code="PSLOM",
        command="PSLOM ",
        unconfirmed=NEEDS_DOLBY_SIGNAL,
    ),
    SwitchSetting(key="dts_neural_x", code="PSNEURAL", command="PSNEURAL ", gate=_needs_dts_x),
    SwitchSetting(key="center_spread", code="PSCES", command="PSCES ", gate=_needs_dolby_surround),
    SwitchSetting(
        key="speaker_virtualizer",
        code="PSSPV",
        command="PSSPV ",
        gate=_needs_dolby_atmos_or_surround,
        unconfirmed=SPEAKER_VIRTUALIZER_SPEAKERS,
    ),
    SwitchSetting(
        key="graphic_eq",
        code="PSGEQ",
        command="PSGEQ ",
        gate=_all(_not_direct, _needs_multeq_off),
    ),
    SwitchSetting(key="headphone_eq", code="PSHEQ", command="PSHEQ ", unconfirmed=NEEDS_HEADPHONES),
    # The manual allows this only in Direct or Stereo with Subwoofer Mode
    # LFE + Main, but the receiver echoed it in Stereo with LFE too.
    SwitchSetting(
        key="subwoofer_output",
        code="PSSWR",
        command="PSSWR ",
        unconfirmed=SUBWOOFER_OUTPUT_MODE,
    ),
    SwitchSetting(key="imax_subwoofer_mode", code="PSIMAXSWM", command="PSIMAXSWM "),
    # The echo takes over 2 s, and a command sent while the receiver is still
    # switching zones can stop it answering on every connection until standby.
    SwitchSetting(
        key="all_zone_stereo",
        code="MNZST",
        command="MNZST ",
        gate=_needs_hdmi_audio_amp,
        timeout=5.0,
        settle=3.0,
    ),
    SwitchSetting(key="bluetooth_transmitter", code="BTTX", command="BTTX "),
)

# Two presets on FY21 and FY23 models [S21, S23 7/15]. A switch changes
# every calibration value, so the client re-reads everything after it.
SPEAKER_PRESET = SelectSetting(
    key="speaker_preset",
    code="SPPR",
    command="SPPR ",
    options={"1": "preset_1", "2": "preset_2"},
)

SELECTS: tuple[SelectSetting, ...] = (
    SPEAKER_PRESET,
    SelectSetting(
        key="multeq",
        code="PSMULTEQ",
        command="PSMULTEQ:",
        options={"AUDYSSEY": "audyssey", "BYP.LR": "bypass_lr", "FLAT": "flat", "OFF": "off"},
        gate=_not_direct,
        unconfirmed=MULTEQ_UNAVAILABLE,
    ),
    SelectSetting(
        key="reference_level_offset",
        code="PSREFLEV",
        command="PSREFLEV ",
        options={"0": "0_db", "5": "5_db", "10": "10_db", "15": "15_db"},
        gate=_needs_multeq_on,
        unconfirmed=AUDYSSEY_CALIBRATION,
    ),
    SelectSetting(
        key="dynamic_volume",
        code="PSDYNVOL",
        command="PSDYNVOL ",
        options={"OFF": "off", "LIT": "light", "MED": "medium", "HEV": "heavy"},
        gate=_all(_not_direct, _needs_multeq_on),
        unconfirmed=AUDYSSEY_CALIBRATION,
    ),
    SelectSetting(
        key="dynamic_compression",
        code="PSDRC",
        command="PSDRC ",
        options={"AUTO": "auto", "LOW": "low", "MID": "medium", "HI": "high", "OFF": "off"},
        unconfirmed=NEEDS_DOLBY_OR_DTS_SIGNAL,
    ),
    SelectSetting(
        key="dimmer",
        code="DIM",
        command="DIM ",
        options={"BRI": "bright", "DIM": "dim", "DAR": "dark", "OFF": "off"},
    ),
    QuickSelectSetting(key="quick_select", code="MSQUICK", command="MSQUICK"),
    SelectSetting(key="eco_mode", code="ECO", command="ECO", options=_named("ON", "AUTO", "OFF")),
    SelectSetting(
        key="auto_standby",
        code="STBY",
        command="STBY",
        options={"OFF": "off", "15M": "15_min", "30M": "30_min", "60M": "60_min"},
    ),
    SelectSetting(
        key="bluetooth_output",
        code="BTTXOUT",
        command="BTTX ",
        options={"SP": "bluetooth_and_speakers", "BT": "bluetooth_only"},
    ),
    SelectSetting(
        key="input_mode",
        code="SD",
        command="SD",
        options={
            "AUTO": "auto",
            "HDMI": "hdmi",
            "DIGITAL": "digital",
            "ANALOG": "analog",
            "ARC": "arc",
            "EARC": "earc",
            "NO": "no_input",
        },
        report_only=frozenset({"ARC", "EARC", "NO"}),
    ),
    SelectSetting(
        key="restorer",
        code="PSRSTR",
        command="PSRSTR ",
        options={"OFF": "off", "LOW": "low", "MED": "medium", "HI": "high"},
        gate=_not_direct,
        unconfirmed=NEEDS_RESTORER_SIGNAL,
    ),
    SelectSetting(
        key="front_speaker",
        code="PSFRONT",
        command="PSFRONT ",
        options={"SPA": "a", "SPB": "b", "A+B": "a_b"},
        unconfirmed=AMP_ASSIGN_FRONT_B,
    ),
    SelectSetting(
        key="effect_speakers",
        code="PSSP",
        command="PSSP:",
        options={"FL": "floor", "HF": "height_and_floor"},
    ),
    SelectSetting(
        key="imax",
        code="PSIMAX",
        command="PSIMAX ",
        options=_named("AUTO", "ON", "OFF"),
        unconfirmed=NEEDS_IMAX_CONTENT,
    ),
    SelectSetting(
        key="imax_audio",
        code="PSIMAXAUD",
        command="PSIMAXAUD ",
        options=_named("AUTO", "MANUAL"),
    ),
    SelectSetting(
        key="imax_high_pass",
        code="PSIMAXHPF",
        command="PSIMAXHPF ",
        options=_hertz("040", "060", "080", "090", "100", "110", "120", "150", "180", "200", "250"),
    ),
    SelectSetting(
        key="imax_low_pass",
        code="PSIMAXLPF",
        command="PSIMAXLPF ",
        options=_hertz("080", "090", "100", "110", "120", "150", "180", "200", "250"),
    ),
    SelectSetting(
        key="picture_mode",
        code="PV",
        command="PV",
        options={
            "OFF": "off",
            "STD": "standard",
            "MOV": "movie",
            "VVD": "vivid",
            "STM": "stream",
            "CTM": "custom",
            "DAY": "isf_day",
            "NGT": "isf_night",
        },
        gate=_needs_video_processing,
        unconfirmed=HDMI_VIDEO,
    ),
    SelectSetting(
        key="noise_reduction",
        code="PVDNR",
        command="PVDNR ",
        options={"OFF": "off", "LOW": "low", "MID": "medium", "HI": "high"},
        gate=_all(_needs_video_processing, _needs_picture_custom),
        unconfirmed=HDMI_VIDEO,
    ),
    SelectSetting(
        key="aspect_ratio",
        code="VSASP",
        command="VSASP",
        options={"NRM": "normal", "FUL": "full"},
    ),
    SelectSetting(
        key="hdmi_audio_out",
        code="VSAUDIO",
        command="VSAUDIO ",
        options={"AMP": "amp", "TV": "tv"},
    ),
    SelectSetting(
        key="hdmi_monitor_output",
        code="VSMONI",
        command="VSMONI",
        options={"AUTO": "auto", "1": "out_1", "2": "out_2"},
    ),
    SelectSetting(
        key="output_resolution",
        code="VSSCH",
        command="VSSCH",
        options={
            "AUTO": "auto",
            "48P": "480p",
            "10I": "1080i",
            "72P": "720p",
            "10P": "1080p",
            "4K": "4k",
            "8K": "8k",
        },
        unconfirmed=HDMI_VIDEO,
    ),
    SelectSetting(
        key="video_mode",
        code="VSVPM",
        command="VSVPM",
        options={"AUTO": "auto", "GAME": "game", "MOVI": "movie", "BYP": "bypass"},
    ),
    # Speaker and volume setup. Denon doesn't document these set commands;
    # each was confirmed on the X3700H, and the option lists come from the
    # receiver's own web setup lists via the community integration.
    SelectSetting(
        key="lfe_low_pass",
        code="SSLFL",
        command="SSLFL ",
        options=_hertz("080", "090", "100", "110", "120", "150", "180", "200", "250"),
    ),
    SelectSetting(
        key="subwoofer_mode",
        code="SSSWM",
        command="SSSWM ",
        options={"LFE": "lfe", "L+M": "lfe_and_main"},
    ),
    SelectSetting(
        key="muting_level",
        code="SSVCTZMA",
        map_key="MLV",
        command="SSVCTZMAMLV ",
        options={"MUT": "full", "040": "minus_40_db"},
    ),
    SelectSetting(
        key="volume_scale",
        code="SSVCTZMA",
        map_key="DIS",
        command="SSVCTZMADIS ",
        options={"REL": "relative", "ABS": "absolute"},
    ),
)


def _level_adjust(key: str, code: str) -> NumberSetting:
    """Center or subwoofer level adjust: 38 to 62 with half steps, 50 = 0 dB.

    These are the speaker calibration levels for the active preset: PSCLV
    equals SSLEVC and PSSWL equals SSLEVSW (docs/PROTOCOL.md section 6). A
    subwoofer level of 00 means off [S21 row 30] and reads as unknown.
    """
    return NumberSetting(
        key=key,
        code=code,
        command=f"{code} ",
        minimum=-12,
        maximum=12,
        step=0.5,
        unit="dB",
        codec=LEVEL,
    )


NUMBERS: tuple[NumberSetting, ...] = (
    _level_adjust("center_level", "PSCLV"),
    _level_adjust("subwoofer_level", "PSSWL"),
    _level_adjust("subwoofer_2_level", "PSSWL2"),
    _level_adjust("subwoofer_3_level", "PSSWL3"),
    _level_adjust("subwoofer_4_level", "PSSWL4"),
    NumberSetting(
        key="containment_amount",
        code="PSCNTAMT",
        command="PSCNTAMT ",
        minimum=1,
        maximum=7,
        gate=_all(_not_direct, _needs_multeq_on, _needs_lfc),
        unconfirmed=AUDYSSEY_CALIBRATION,
    ),
    NumberSetting(
        key="lfe_level",
        code="PSLFE",
        command="PSLFE ",
        minimum=-10,
        maximum=0,
        unit="dB",
        codec=LFE,
        unconfirmed=NEEDS_LFE_SIGNAL,
    ),
    NumberSetting(
        key="audio_delay",
        code="PSDELAY",
        command="PSDELAY ",
        minimum=0,
        maximum=500,
        unit="ms",
        codec=digits(3),
        gate=_not_direct,
    ),
    NumberSetting(
        key="bass",
        code="PSBAS",
        command="PSBAS ",
        minimum=-6,
        maximum=6,
        unit="dB",
        codec=digits(2, 50),
        gate=_all(_not_direct, _needs_hdmi_audio_amp, _needs_tone_control),
    ),
    NumberSetting(
        key="treble",
        code="PSTRE",
        command="PSTRE ",
        minimum=-6,
        maximum=6,
        unit="dB",
        codec=digits(2, 50),
        gate=_all(_not_direct, _needs_hdmi_audio_amp, _needs_tone_control),
    ),
    NumberSetting(
        key="dialog_control",
        code="PSDIC",
        command="PSDIC ",
        minimum=0,
        maximum=6,
        unconfirmed=NEEDS_DIALOG_CONTROL_SIGNAL,
    ),
    NumberSetting(
        key="sleep_timer",
        code="SLP",
        command="SLP",
        minimum=0,
        maximum=120,
        unit="min",
        codec=SLEEP,
    ),
    NumberSetting(
        key="effect_level",
        code="PSEFF",
        command="PSEFF ",
        minimum=1,
        maximum=15,
        gate=_needs_mode(EFFECT_LEVEL_MODE, "ROCK ARENA", "JAZZ CLUB", "MONO MOVIE", "VIDEO GAME"),
    ),
    NumberSetting(
        key="delay_time",
        code="PSDEL",
        command="PSDEL ",
        minimum=0,
        maximum=300,
        step=3,
        coarse=((60, 10),),
        unit="ms",
        codec=digits(3),
        gate=_needs_mode(DELAY_TIME_MODE, "MATRIX"),
    ),
    NumberSetting(
        key="brightness",
        code="PVBR",
        command="PVBR ",
        minimum=-50,
        maximum=50,
        codec=digits(3, 50),
        gate=_all(_needs_video_processing, _needs_picture_custom),
        unconfirmed=HDMI_VIDEO,
    ),
    NumberSetting(
        key="contrast",
        code="PVCN",
        command="PVCN ",
        minimum=-50,
        maximum=50,
        codec=digits(3, 50),
        gate=_all(_needs_video_processing, _needs_picture_custom),
        unconfirmed=HDMI_VIDEO,
    ),
    NumberSetting(
        key="saturation",
        code="PVST",
        command="PVST ",
        minimum=-50,
        maximum=50,
        codec=digits(3, 50),
        gate=_all(_needs_video_processing, _needs_picture_custom),
        unconfirmed=HDMI_VIDEO,
    ),
    NumberSetting(
        key="enhancer",
        code="PVENH",
        command="PVENH ",
        minimum=0,
        maximum=12,
        gate=_all(_needs_video_processing, _needs_picture_custom),
        unconfirmed=HDMI_VIDEO,
    ),
)


def channel_level(channel: str) -> NumberSetting:
    """The trim of one speaker channel, as CV reports it: "FL", "SW2"."""
    return NumberSetting(
        key=f"channel_level_{channel.lower()}",
        code="CV",
        map_key=channel,
        command=f"CV{channel} ",
        minimum=-12,
        maximum=12,
        step=0.5,
        unit="dB",
        codec=LEVEL,
        gate=_all(_needs_hdmi_audio_amp, _channel_playing(channel)),
    )


def trigger(number: str) -> SwitchSetting:
    """A 12 V trigger output, as TR reports it: "1"."""
    return SwitchSetting(key=f"trigger_{number}", code="TR", map_key=number, command=f"TR{number} ")


# Zone 2 and 3 settings, from docs/PROTOCOL.md sections 2, 3.12 and 3.13
# (FY23 sheet, page 9). Each key starts with the zone: "zone2_bass".
ZONE_STANDBY = {"OFF": "off", "2H": "2_hours", "4H": "4_hours", "8H": "8_hours"}


def zone_on(zone: Zone) -> Callable[[State], str | None]:
    """A zone's settings apply only while the zone is on.

    Zone 2 ignored bass while off. The other settings weren't tried while
    off, since an input sent then turned the zone on.
    """

    def gate(state: State) -> str | None:
        return ZONE_OFF if state.power(zone) is False else None

    return gate


def zone_settings(zone: Zone) -> tuple[Setting, ...]:
    """The settings of Zone 2 or 3, apart from its channel levels.

    HDMI audio (Z2HDA THR/PCM) is reported but left out: the X3700H ignored
    Z2HDA PCM with Zone 2 on (docs/PROTOCOL.md section 6, Zone 2 check).
    """
    prefix = "Z2" if zone is Zone.ZONE2 else "Z3"
    on = zone_on(zone)
    return (
        NumberSetting(
            key=f"{zone}_bass",
            code="PSBAS",
            command=f"{prefix}PSBAS ",
            zone=zone,
            gate=on,
            minimum=-10,
            maximum=10,
            unit="dB",
            codec=digits(2, 50),
        ),
        NumberSetting(
            key=f"{zone}_treble",
            code="PSTRE",
            command=f"{prefix}PSTRE ",
            zone=zone,
            gate=on,
            minimum=-10,
            maximum=10,
            unit="dB",
            codec=digits(2, 50),
        ),
        SwitchSetting(
            key=f"{zone}_high_pass_filter", code="HPF", command=f"{prefix}HPF", zone=zone, gate=on
        ),
        SelectSetting(
            key=f"{zone}_channel_setting",
            code="CS",
            command=f"{prefix}CS",
            zone=zone,
            gate=on,
            options={"ST": "stereo", "MONO": "mono"},
        ),
        NumberSetting(
            key=f"{zone}_sleep_timer",
            code="SLP",
            command=f"{prefix}SLP",
            zone=zone,
            gate=on,
            minimum=0,
            maximum=120,
            unit="min",
            codec=SLEEP,
        ),
        SelectSetting(
            key=f"{zone}_auto_standby",
            code="STBY",
            command=f"{prefix}STBY",
            zone=zone,
            gate=on,
            options=ZONE_STANDBY,
        ),
        ZoneQuickSelectSetting(
            key=f"{zone}_quick_select", code="MSQUICK", command=f"{prefix}QUICK", zone=zone, gate=on
        ),
    )


ZONE_SETTINGS = (*zone_settings(Zone.ZONE2), *zone_settings(Zone.ZONE3))


def zone_channel_level(zone: Zone, channel: str) -> NumberSetting:
    """The level of a Zone 2 or 3 channel, "FL" or "FR": 38 to 62, 50 is 0 dB."""
    prefix = "Z2" if zone is Zone.ZONE2 else "Z3"
    return NumberSetting(
        key=f"{zone}_channel_level_{channel.lower()}",
        code="CV",
        map_key=channel,
        command=f"{prefix}CV{channel} ",
        zone=zone,
        gate=zone_on(zone),
        minimum=-12,
        maximum=12,
        unit="dB",
        codec=LEVEL,
    )


def setting_for_key(key: str) -> Setting | None:
    """Return the setting a key names, including channel trims and triggers.

    Lets a caller keep a setting the receiver once reported but doesn't now.
    """
    for zone in (Zone.ZONE2, Zone.ZONE3):
        level = f"{zone}_channel_level_"
        if key.startswith(level) and key.removeprefix(level).upper() in ("FL", "FR"):
            return zone_channel_level(zone, key.removeprefix(level).upper())
    if key.startswith("channel_level_"):
        return channel_level(key.removeprefix("channel_level_").upper())
    if key.startswith("trigger_") and key.removeprefix("trigger_").isdigit():
        return trigger(key.removeprefix("trigger_"))
    return next((s for s in (*SWITCHES, *SELECTS, *NUMBERS, *ZONE_SETTINGS) if s.key == key), None)


def available_settings(state: State) -> list[Setting]:
    """Return the settings this receiver reports, including one per channel and trigger.

    A receiver that doesn't report a setting doesn't have it.
    """
    settings: list[Setting] = [
        setting
        for setting in (*SWITCHES, *SELECTS, *NUMBERS, *ZONE_SETTINGS)
        if setting.raw(state) is not None
    ]
    settings += [channel_level(channel) for channel in state.get_map("CV")]
    settings += [trigger(number) for number in sorted(state.get_map("TR"))]
    for zone in (Zone.ZONE2, Zone.ZONE3):
        channels = state.get_map("CV", zone)
        settings += [zone_channel_level(zone, ch) for ch in ("FL", "FR") if ch in channels]
    return settings
