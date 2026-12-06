import asyncio
from dataclasses import replace

import pytest

from fake_receiver import FakeReceiver
from pydenonconnect import (
    CommandTimeoutError,
    NumberSetting,
    Receiver,
    SelectSetting,
    Setting,
    SettingBlockedError,
    State,
    SwitchSetting,
    Zone,
    available_settings,
    parse,
)
from pydenonconnect.settings import (
    CHANNEL_NOT_PLAYING,
    CINEMA_EQ_MODE,
    DELAY_TIME_MODE,
    DIRECT_MODE,
    DYNAMIC_EQ_ON,
    EFFECT_LEVEL_MODE,
    HDMI_AUDIO_TV,
    LEVEL,
    LFC_OFF,
    LFE,
    MULTEQ_OFF,
    MULTEQ_ON,
    NEEDS_DOLBY_SIGNAL,
    NOT_DOLBY_SURROUND,
    NOT_DTS_X,
    PICTURE_MODE_NOT_CUSTOM,
    REPORT_ONLY,
    SLEEP,
    SPEAKER_VIRTUALIZER_MODE,
    TONE_CONTROL_OFF,
    VIDEO_MODE_BYPASS,
    ZONE_OFF,
    channel_level,
    digits,
    setting_for_key,
    zone_channel_level,
)


def settings(client: Receiver) -> dict[str, object]:
    return {setting.key: setting for setting in available_settings(client.state)}


def state_of(*lines: str) -> State:
    state = State()
    for line in lines:
        state.apply(parse(line))
    return state


async def test_found_from_what_the_receiver_reports(client: Receiver) -> None:
    found = settings(client)
    assert len(found) == 82
    # One trim per reported channel, including Subwoofer 2 (docs/PARITY.md section 7).
    assert "channel_level_sw2" in found
    assert "trigger_1" in found
    assert {"speaker_preset", "center_level", "subwoofer_level", "subwoofer_2_level"} <= set(found)
    # Not on the X3700H: never answered, so no setting.
    assert "panorama" not in found
    assert "subwoofer_3_level" not in found


async def test_reads_decode_receiver_values(client: Receiver) -> None:
    found = settings(client)
    read = {key: setting.read(client.state) for key, setting in found.items()}  # type: ignore[attr-defined]
    assert read["dynamic_eq"] is True
    assert read["multeq"] == "off"
    assert read["audio_delay"] == 44
    assert read["sleep_timer"] == 0
    assert read["effect_speakers"] == "height_and_floor"
    assert read["output_resolution"] == "4k"
    assert read["lfe_low_pass"] == "150_hz"
    assert read["subwoofer_mode"] == "lfe"
    assert read["muting_level"] == "full"
    assert read["volume_scale"] == "relative"
    # Nothing recalled yet.
    assert read["quick_select"] is None


async def test_bluetooth_lines_kept_apart(client: Receiver) -> None:
    found = settings(client)
    transmitter = found["bluetooth_transmitter"]
    output = found["bluetooth_output"]
    assert isinstance(transmitter, SwitchSetting)
    assert isinstance(output, SelectSetting)
    assert transmitter.read(client.state) is False
    assert output.read(client.state) == "bluetooth_and_speakers"


async def test_quick_select_named_by_the_receiver(client: Receiver) -> None:
    quick = settings(client)["quick_select"]
    assert isinstance(quick, SelectSetting)
    assert list(quick.options_for(client.state).values()) == [
        f"Quick Select {n}" for n in range(1, 5)
    ]


def test_codecs() -> None:
    assert digits(2).encode(3) == "03"
    assert digits(2, 50).encode(-6) == "44"
    assert digits(3, 50).decode("040") == -10
    assert digits(3).encode(24) == "024"
    assert LEVEL.encode(-5.5) == "445"
    assert LEVEL.decode("525") == 2.5
    assert LFE.encode(-5) == "05"
    assert LFE.decode("05") == -5
    assert SLEEP.encode(0) == "OFF"
    assert SLEEP.encode(10) == "010"
    assert SLEEP.decode("OFF") == 0


def test_number_range_and_step() -> None:
    trim = channel_level("FL")
    assert trim.encode(1.5) == "515"
    with pytest.raises(ValueError, match="-12"):
        trim.encode(13)
    with pytest.raises(ValueError, match="steps"):
        trim.encode(1.25)


def test_unreadable_number_is_unknown() -> None:
    trim = channel_level("FL")
    assert trim.read(state_of("CVFL XX")) is None
    assert trim.read(State()) is None


def test_switch_reads_unknown_values_as_none() -> None:
    switch = SwitchSetting(key="x", code="PSLOM", command="PSLOM ")
    assert switch.read(state_of("PSLOM AUTO")) is None


def test_select_rejects_report_only_and_unknown_options() -> None:
    state = state_of("SDEARC")
    mode = next(s for s in available_settings(state) if s.key == "input_mode")
    assert isinstance(mode, SelectSetting)
    assert mode.read(state) == "earc"
    with pytest.raises(SettingBlockedError) as blocked:
        mode.encode_option("earc", state)
    assert blocked.value.reason == REPORT_ONLY
    with pytest.raises(ValueError, match="isn't an option"):
        mode.encode_option("vinyl", state)


@pytest.mark.parametrize(
    ("key", "lines", "reason"),
    [
        ("tone_control", ("PSTONE CTRL OFF", "PSDYNEQ ON"), DYNAMIC_EQ_ON),
        ("bass", ("PSBAS 50", "PSTONE CTRL OFF"), TONE_CONTROL_OFF),
        ("center_spread", ("PSCES ON", "MSDOLBY ATMOS"), NOT_DOLBY_SURROUND),
        ("dts_neural_x", ("PSNEURAL ON", "MSDOLBY ATMOS"), NOT_DTS_X),
        # Direct bypasses processing, and comes before the other rules.
        ("tone_control", ("PSTONE CTRL OFF", "PSDYNEQ ON", "MSDIRECT"), DIRECT_MODE),
        ("bass", ("PSBAS 50", "PSTONE CTRL ON", "MSPURE DIRECT"), DIRECT_MODE),
        ("graphic_eq", ("PSGEQ OFF", "MSDIRECT"), DIRECT_MODE),
        ("audio_delay", ("PSDELAY 044", "MSDIRECT"), DIRECT_MODE),
        # From the X3700H owner's manual (docs/PROTOCOL.md section 7).
        ("dynamic_eq", ("PSDYNEQ OFF", "PSMULTEQ:OFF"), MULTEQ_OFF),
        ("dynamic_volume", ("PSDYNVOL OFF", "PSMULTEQ:OFF"), MULTEQ_OFF),
        ("containment_amount", ("PSCNTAMT 04", "PSMULTEQ:AUDYSSEY", "PSLFC OFF"), LFC_OFF),
        ("graphic_eq", ("PSGEQ OFF", "PSMULTEQ:AUDYSSEY"), MULTEQ_ON),
        ("tone_control", ("PSTONE CTRL OFF", "PSDYNEQ OFF", "VSAUDIO TV"), HDMI_AUDIO_TV),
        ("cinema_eq", ("PSCINEMA EQ.OFF", "MSSTEREO"), CINEMA_EQ_MODE),
        ("effect_level", ("PSEFF 10", "MSSTEREO"), EFFECT_LEVEL_MODE),
        ("delay_time", ("PSDEL 030", "MSSTEREO"), DELAY_TIME_MODE),
        ("speaker_virtualizer", ("PSSPV ON", "MSSTEREO"), SPEAKER_VIRTUALIZER_MODE),
        ("brightness", ("PVBR 050", "PVOFF"), PICTURE_MODE_NOT_CUSTOM),
        ("picture_mode", ("PVOFF", "VSVPMBYP"), VIDEO_MODE_BYPASS),
        ("all_zone_stereo", ("MNZST OFF", "VSAUDIO TV"), HDMI_AUDIO_TV),
    ],
)
def test_state_rules_block(key: str, lines: tuple[str, ...], reason: str) -> None:
    state = state_of(*lines)
    setting = next(s for s in available_settings(state) if s.key == key)
    assert setting.blocked(state) == reason


@pytest.mark.parametrize(
    ("key", "lines"),
    [
        ("tone_control", ("PSTONE CTRL OFF", "PSDYNEQ OFF")),
        ("bass", ("PSBAS 50", "PSTONE CTRL ON")),
        ("center_spread", ("PSCES ON", "MSDOLBY AUDIO-DSUR")),
        ("center_spread", ("PSCES ON", "MSM CH IN+DSUR")),
        ("dts_neural_x", ("PSNEURAL ON", "MSDTS:X MSTR")),
        ("dts_neural_x", ("PSNEURAL ON",)),
        ("audio_delay", ("PSDELAY 044", "MSSTEREO")),
        ("subwoofer_output", ("PSSWR ON", "MSDOLBY ATMOS")),
        ("graphic_eq", ("PSGEQ OFF", "PSMULTEQ:OFF")),
        ("effect_level", ("PSEFF 10", "MSROCK ARENA")),
        ("delay_time", ("PSDEL 030", "MSMATRIX")),
        ("speaker_virtualizer", ("PSSPV ON", "MSDOLBY ATMOS")),
        ("speaker_virtualizer", ("PSSPV ON", "MSDOLBY AUDIO-DSUR")),
        ("brightness", ("PVBR 050", "PVCTM", "VSVPMAUTO")),
    ],
)
def test_state_rules_allow(key: str, lines: tuple[str, ...]) -> None:
    state = state_of(*lines)
    setting = next(s for s in available_settings(state) if s.key == key)
    assert setting.blocked(state) is None


def test_trim_needs_a_playing_speaker() -> None:
    state = state_of("CVFL 50", "CVFR 50", "CVEND")
    assert channel_level("C").blocked(state) == CHANNEL_NOT_PLAYING
    assert channel_level("FL").blocked(state) is None
    assert channel_level("FL").blocked(state_of("CVFL 50", "CVEND", "VSAUDIO TV")) == HDMI_AUDIO_TV


async def test_set_switch(client: Receiver, fake: FakeReceiver) -> None:
    cinema = settings(client)["cinema_eq"]
    assert await client.set_setting(cinema, True) == "ON"  # type: ignore[arg-type]
    assert fake.received[-1] == "PSCINEMA EQ.ON"


async def test_set_select(client: Receiver, fake: FakeReceiver) -> None:
    picture = settings(client)["picture_mode"]
    assert await client.set_setting(picture, "movie") == "MOV"  # type: ignore[arg-type]
    assert fake.received[-1] == "PVMOV"


async def test_set_number(client: Receiver, fake: FakeReceiver) -> None:
    delay = settings(client)["audio_delay"]
    assert await client.set_setting(delay, 120) == "120"  # type: ignore[arg-type]
    assert fake.received[-1] == "PSDELAY 120"


async def test_set_channel_level_waits_for_its_channel(
    client: Receiver, fake: FakeReceiver
) -> None:
    trim = settings(client)["channel_level_fr"]
    assert isinstance(trim, NumberSetting)
    # Another channel's line doesn't confirm this one.
    task = asyncio.create_task(client.set_setting(trim, -1.5))
    await asyncio.sleep(0)
    fake.push("CVFL 52")
    assert await task == "485"
    assert fake.received[-1] == "CVFR 485"
    assert trim.read(client.state) == -1.5


async def test_set_keyed_volume_setting(client: Receiver, fake: FakeReceiver) -> None:
    muting = settings(client)["muting_level"]
    assert await client.set_setting(muting, "minus_40_db") == "040"  # type: ignore[arg-type]
    assert fake.received[-1] == "SSVCTZMAMLV 040"
    # The other volume values on the same code are untouched.
    assert settings(client)["volume_scale"].read(client.state) == "relative"  # type: ignore[attr-defined]


async def test_all_zone_stereo_holds_the_next_command(client: Receiver, fake: FakeReceiver) -> None:
    stereo = settings(client)["all_zone_stereo"]
    assert stereo.timeout is not None and stereo.timeout > 2.5  # the echo takes over 2 s
    quick = replace(stereo, settle=0.2)
    loop = asyncio.get_running_loop()
    await client.set_setting(quick, True)
    echoed = loop.time()
    await client.set_setting(settings(client)["dimmer"], "dim")  # type: ignore[arg-type]
    assert loop.time() - echoed >= 0.19
    assert fake.received[-2:] == ["MNZST ON", "DIM DIM"]


async def test_settle_holds_after_a_timeout_too(client: Receiver, fake: FakeReceiver) -> None:
    stereo = replace(settings(client)["all_zone_stereo"], settle=0.2, timeout=0.05)
    fake.ignored.add("MNZST ON")
    loop = asyncio.get_running_loop()
    with pytest.raises(TimeoutError):
        await client.set_setting(stereo, True)
    failed = loop.time()
    await client.send_command("PW?", wait_for="PW")
    assert loop.time() - failed >= 0.19


async def test_set_blocked_by_state_sends_nothing(client: Receiver, fake: FakeReceiver) -> None:
    sent = len(fake.received)
    with pytest.raises(SettingBlockedError) as blocked:
        await client.set_setting(settings(client)["tone_control"], True)  # type: ignore[arg-type]
    assert blocked.value.reason == DYNAMIC_EQ_ON
    assert len(fake.received) == sent


async def test_ignored_setting_says_why(client: Receiver, fake: FakeReceiver) -> None:
    # Loudness management needs a Dolby signal, which the library can't see.
    fake.ignored.add("PSLOM ON")
    with pytest.raises(SettingBlockedError) as blocked:
        await client.set_setting(settings(client)["loudness_management"], True)  # type: ignore[arg-type]
    assert blocked.value.reason == NEEDS_DOLBY_SIGNAL
    assert blocked.value.command == "PSLOM ON"


async def test_ignored_setting_without_a_known_reason_times_out(
    client: Receiver, fake: FakeReceiver
) -> None:
    fake.ignored.add("DIM DIM")
    with pytest.raises(TimeoutError):
        await client.set_setting(settings(client)["dimmer"], "dim")  # type: ignore[arg-type]


async def test_wrong_value_type_raises(client: Receiver) -> None:
    with pytest.raises(TypeError):
        await client.set_setting(settings(client)["cinema_eq"], "on")  # type: ignore[arg-type]


def test_setting_for_key() -> None:
    assert setting_for_key("dimmer") is not None
    trim = setting_for_key("channel_level_sw2")
    assert trim is not None and (trim.key, trim.map_key) == ("channel_level_sw2", "SW2")
    trigger_1 = setting_for_key("trigger_1")
    assert trigger_1 is not None and trigger_1.map_key == "1"
    assert setting_for_key("trigger_x") is None
    assert setting_for_key("volume") is None


async def test_set_value_already_set_sends_nothing(client: Receiver, fake: FakeReceiver) -> None:
    sent = len(fake.received)
    for key in ("dimmer", "dynamic_eq", "audio_delay", "channel_level_fl"):
        setting = settings(client)[key]
        current = setting.read(client.state)  # type: ignore[attr-defined]
        assert await client.set_setting(setting, current) == setting.raw(client.state)  # type: ignore[arg-type]
    assert len(fake.received) == sent


def test_base_setting_has_no_reader() -> None:
    with pytest.raises(NotImplementedError):
        Setting(key="x", code="X", command="X").read(State())


def test_every_reason_has_a_message() -> None:
    import json
    from pathlib import Path

    from pydenonconnect import settings as module

    reasons = {v for k, v in vars(module).items() if k.isupper() and isinstance(v, str)}
    strings = Path(__file__).parents[2] / "custom_components/denon_connect/strings.json"
    messages = json.loads(strings.read_text(encoding="utf-8"))["exceptions"]
    assert reasons <= messages.keys()


async def test_zone2_settings_found_and_read(client: Receiver) -> None:
    found = settings(client)
    zone2 = {key: setting for key, setting in found.items() if key.startswith("zone2_")}
    read = {key: setting.read(client.state) for key, setting in zone2.items()}  # type: ignore[attr-defined]
    assert read == {
        "zone2_bass": 0,
        "zone2_treble": 0,
        "zone2_high_pass_filter": False,
        "zone2_channel_setting": "stereo",
        "zone2_sleep_timer": 0,
        "zone2_auto_standby": "off",
        "zone2_quick_select": None,
        "zone2_channel_level_fl": 0,
        "zone2_channel_level_fr": 0,
    }
    # The X3700H has no Zone 3, so it never answers for one.
    assert not any(key.startswith("zone3_") for key in found)


def test_zone_settings_read_their_own_zone() -> None:
    state = state_of("PSBAS 44", "Z2PSBAS 55", "Z3PSBAS 46", "CVFL 50", "Z2CVFL 53")
    found = {setting.key: setting for setting in available_settings(state)}
    assert found["bass"].read(state) == -6  # type: ignore[attr-defined]
    assert found["zone2_bass"].read(state) == 5  # type: ignore[attr-defined]
    assert found["zone3_bass"].read(state) == -4  # type: ignore[attr-defined]
    assert found["zone2_channel_level_fl"].read(state) == 3  # type: ignore[attr-defined]
    assert "zone2_channel_level_fr" not in found
    assert "zone3_channel_level_fl" not in found


@pytest.mark.parametrize(
    ("key", "zone", "command"),
    [
        ("zone2_bass", Zone.ZONE2, "Z2PSBAS "),
        ("zone3_quick_select", Zone.ZONE3, "Z3QUICK"),
        ("zone2_channel_level_fr", Zone.ZONE2, "Z2CVFR "),
        ("zone3_channel_level_fl", Zone.ZONE3, "Z3CVFL "),
    ],
)
def test_zone_keys_resolve(key: str, zone: Zone, command: str) -> None:
    setting = setting_for_key(key)
    assert setting is not None
    assert (setting.zone, setting.command) == (zone, command)


def test_zone_quick_selects_follow_the_main_zones() -> None:
    quick = setting_for_key("zone2_quick_select")
    assert isinstance(quick, SelectSetting)
    # The X3700H names four.
    named = state_of(*(f"SSQSNZMAQS{n} Quick Select {n}" for n in range(1, 5)))
    assert list(quick.options_for(named).values()) == [f"quick_select_{n}" for n in range(1, 5)]
    # The documents list five, used until the receiver names any.
    assert len(quick.options_for(State())) == 5


def test_only_front_channels_have_zone_levels() -> None:
    assert setting_for_key("zone2_channel_level_c") is None
    assert zone_channel_level(Zone.ZONE2, "FL").map_key == "FL"


async def test_zone2_setters_confirm_on_their_zone(client: Receiver, fake: FakeReceiver) -> None:
    found = settings(client)
    # Zone 2 takes its settings only while on.
    assert await client.set_power(True, Zone.ZONE2) is True
    assert await client.set_setting(found["zone2_bass"], 5) == "55"  # type: ignore[arg-type]
    assert fake.received[-1] == "Z2PSBAS 55"
    assert client.state.get("PSBAS", Zone.ZONE2) == "55"
    assert await client.set_setting(found["zone2_channel_level_fl"], -2) == "48"  # type: ignore[arg-type]
    assert fake.received[-1] == "Z2CVFL 48"
    assert client.state.get_map("CV", Zone.ZONE2)["FL"] == "48"
    assert await client.set_setting(found["zone2_high_pass_filter"], True) == "ON"  # type: ignore[arg-type]
    assert fake.received[-1] == "Z2HPFON"
    assert await client.set_setting(found["zone2_quick_select"], "quick_select_2") == "2"  # type: ignore[arg-type]
    assert fake.received[-1] == "Z2QUICK2"


async def test_a_main_zone_echo_doesnt_confirm_a_zone_setter(
    client: Receiver, fake: FakeReceiver
) -> None:
    await client.set_power(True, Zone.ZONE2)
    fake.ignored.add("Z2PSBAS 55")
    task = asyncio.create_task(client.set_setting(settings(client)["zone2_bass"], 5))  # type: ignore[arg-type]
    await asyncio.sleep(0.05)
    fake.push("PSBAS 55")
    with pytest.raises(CommandTimeoutError):
        await task


async def test_zone_settings_wait_for_the_zone_to_be_on(
    client: Receiver, fake: FakeReceiver
) -> None:
    # Live, 2026-12-06: Z2PSBAS 52 with Zone 2 off got no echo.
    found = settings(client)
    assert client.state.power(Zone.ZONE2) is False
    tries: dict[str, bool | float | str] = {
        "zone2_bass": 1,
        "zone2_channel_level_fl": 1,
        "zone2_quick_select": "quick_select_1",
    }
    for key, value in tries.items():
        with pytest.raises(SettingBlockedError) as error:
            await client.set_setting(found[key], value)  # type: ignore[arg-type]
        assert error.value.reason == ZONE_OFF
    sent = [line for line in fake.received if not line.endswith("?")]
    assert not any(line.startswith("Z2") for line in sent)


def test_zone_hdmi_audio_isnt_offered() -> None:
    # Live, 2026-12-06: Z2HDA PCM was ignored with Zone 2 on; the reason isn't known.
    state = state_of("Z2HDA THR", "Z2ON")
    assert not any(s.key == "zone2_hdmi_audio" for s in available_settings(state))
