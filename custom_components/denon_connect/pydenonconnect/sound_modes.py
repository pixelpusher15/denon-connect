"""Which command selects each sound mode.

The receiver lists the modes it offers by display name (OPSML) and reports
the active one with a status string (MS) that often matches neither the
name nor the command: "Dolby Audio - Dolby Surround" is selected with
`MSDOLBY DIGITAL` and reported as `DOLBY AUDIO-DSUR` (docs/PROTOCOL.md
section 3.4). So commands are looked up by display name, and only names with
a verified or documented command are listed. A mode with no known command can
still be reached with next and previous.
"""

from __future__ import annotations

# Display name -> command.
SOUND_MODE_COMMANDS: dict[str, str] = {
    # Verified on the X3700H with a PCM 2.0 input [LIVE-A]. The two upmixers
    # are named after the input: on PCM 5.1 they're "Multi In + DSur" and
    # "Multi In + Neural:X", which aren't listed until tested.
    "Stereo": "MSSTEREO",
    "Dolby Audio - Dolby Surround": "MSDOLBY DIGITAL",
    "DTS Neural:X": "MSDTS SURROUND",
    "Multi Ch Stereo": "MSMCH STEREO",
    "Mono Movie": "MSMONO MOVIE",
    "Virtual": "MSVIRTUAL",
    # Commands in Denon's FY21 sheet for the X3700H, with names that don't
    # depend on the input [S21].
    "Rock Arena": "MSROCK ARENA",
    "Jazz Club": "MSJAZZ CLUB",
    "Matrix": "MSMATRIX",
    "Video Game": "MSVIDEO GAME",
    "Direct": "MSDIRECT",
    "Pure Direct": "MSPURE DIRECT",
    "Auto": "MSAUTO",
}

# Sound mode group (SSSMG) -> command. Verified on the X3700H [LIVE-A]; plain
# MSPURE fails.
GROUP_COMMANDS: dict[str, str] = {
    "MOV": "MSMOVIE",
    "MUS": "MSMUSIC",
    "GAM": "MSGAME",
    "PUR": "MSPURE DIRECT",
}

NEXT_MODE = "MSRIGHT"
PREVIOUS_MODE = "MSLEFT"


def command_for(name: str) -> str | None:
    """The command that selects the mode named `name`, or None if none is known."""
    return SOUND_MODE_COMMANDS.get(name)
