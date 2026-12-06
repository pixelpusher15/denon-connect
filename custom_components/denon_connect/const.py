"""Constants for Denon Connect."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "denon_connect"

CONNECT_TIMEOUT: Final = 30.0
TELNET_CHECK_TIMEOUT: Final = 5.0
DEVICE_INFO_TIMEOUT: Final = 10.0

# Settings enabled on a new install: the everyday ones, tier T1 in
# docs/ENTITIES.md. Everything else ships disabled, one click away.
ENABLED_SETTINGS: Final = frozenset(
    {
        "dynamic_eq",
        "low_frequency_containment",
        "tone_control",
        "cinema_eq",
        "loudness_management",
        "dts_neural_x",
        "center_spread",
        "speaker_virtualizer",
        "multeq",
        "reference_level_offset",
        "dynamic_volume",
        "dynamic_compression",
        "dimmer",
        "quick_select",
        "containment_amount",
        "lfe_level",
        "audio_delay",
        "bass",
        "treble",
        "dialog_control",
        "sleep_timer",
        "speaker_preset",
        "center_level",
        "subwoofer_level",
        "subwoofer_2_level",
        "subwoofer_3_level",
        "subwoofer_4_level",
    }
    # A zone's everyday settings (docs/ENTITIES.md, zones). Quick select is
    # left disabled: recalling one wasn't tried on the receiver.
    | {f"{zone}_{key}" for zone in ("zone2", "zone3") for key in ("bass", "treble", "sleep_timer")}
)

# Speaker channels as CV and SSLEV name them, with the names the receiver's
# menus use. Unlisted channels show their code.
CHANNEL_NAMES: Final = {
    "FL": "Front L",
    "FR": "Front R",
    "C": "Center",
    "SW": "Subwoofer",
    "SW2": "Subwoofer 2",
    "SW3": "Subwoofer 3",
    "SW4": "Subwoofer 4",
    "SL": "Surround L",
    "SR": "Surround R",
    "SB": "Surround back",
    "SBL": "Surround back L",
    "SBR": "Surround back R",
    "FHL": "Front height L",
    "FHR": "Front height R",
    "FWL": "Front wide L",
    "FWR": "Front wide R",
    "TFL": "Top front L",
    "TFR": "Top front R",
    "TML": "Top middle L",
    "TMR": "Top middle R",
    "TRL": "Top rear L",
    "TRR": "Top rear R",
    "RHL": "Rear height L",
    "RHR": "Rear height R",
    "FDL": "Front Dolby L",
    "FDR": "Front Dolby R",
    "SDL": "Surround Dolby L",
    "SDR": "Surround Dolby R",
    "BDL": "Back Dolby L",
    "BDR": "Back Dolby R",
}
