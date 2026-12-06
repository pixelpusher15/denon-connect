# Entity exposure policy

Every setting the receiver supports gets an entity. A new install shows a clean device with the controls most people use, and everything else ships disabled, one click away. Nothing that has a state is reachable only through the raw command action.

This policy follows the Home Assistant developer docs as of 2026-11. Tier assignments apply when an entity is first registered, and changing one later doesn't affect existing installs, so they should be settled before the first public release.

## Tiers

| Tier | What goes in it | `entity_category` | Enabled by default | Examples |
| --- | --- | --- | --- | --- |
| T0 Primary | Control that fits a `media_player` feature. One player per zone | None | Yes | Power, volume, mute, source, sound mode, transport |
| T1 Everyday | Settings people change in normal use, with no `media_player` feature. Aim for 25 or fewer per zone; the X3700H has 26, counting the sound mode group | `CONFIG` | Yes | Speaker preset, Dynamic EQ, Dynamic Volume, MultEQ mode, Center and subwoofer level, lip sync |
| T2 Signal and status | Read-only values many people look at. Aim for 10 or fewer | `DIAGNOSTIC` | Yes | Audio format, sample rate, video resolution, Audyssey calibrated |
| T3 Full control | Real settings and readings most people don't need: repeated families, install-time values, rarely used features, noisy values | `CONFIG` if writable, `DIAGNOSTIC` if read-only | No | Channel trims, speaker distances, crossovers, picture settings, 12 V triggers |
| T4 Action only | Things with no state to show. Reached through the `remote` entity or `send_command` | None | n/a | Menu cursor, IR codes, undocumented queries |

## What each setting does in Home Assistant

| | Enabled | Disabled |
| --- | --- | --- |
| Runs and records history | Yes | No: it costs nothing until someone turns it on |
| On the device page | In its Configuration or Diagnostic section | Behind the "disabled entities" link |
| Auto-generated dashboards | T0 only | No |
| Voice assistants, by default | T0 only | No |
| Hit by "turn off this device or area" | T0 only | No |

Categorized entities stay out of dashboards, voice and device-wide actions on their own, so T1 and T2 add no clutter there. Enabling a disabled entity reloads the config entry after 30 seconds, so unload and reload must be clean, and entities subscribe in `async_added_to_hass`.

Use `entity_registry_visible_default=False` (hidden) only for an enabled entity that is part of something bigger. Hidden entities still run and write history, so hidden is never a substitute for disabled.

## Decision rules

Apply these in order to every command in `docs/protocol/catalog.csv`.

1. **Receiver doesn't have it:** create no entity. Not unavailable, not disabled.
2. **Fits a `media_player` feature:** it lives on the player, with no duplicate entity. There is no `select.source`, `switch.power` or `number.volume`.
3. **Pick the platform from the value:**

| Value | Platform |
| --- | --- |
| Settable on/off | `switch` |
| Read-only on/off | `binary_sensor` |
| Settable named choice | `select` |
| Settable number | `number` |
| Read-only number or choice | `sensor`, with device class `ENUM` for choices |
| One-shot action | `button` |
| Key presses and menu navigation | `remote` |

4. **Category:** writable setting is `CONFIG`, read-only information is `DIAGNOSTIC`, and the player has none. Sensors can't use `CONFIG`.
5. **Enabled by default:** only for an everyday receiver-wide or zone-wide setting, or a read-only value most people look at. Disable per-channel families, install-time settings, debug values and anything that changes more than once every few seconds.
6. **Device info, not sensors:** model, firmware, serial and MAC go in device info.
7. **Attribute or entity:** use an entity for anything that changes on its own, or that people will graph or automate on. Lists, and text over 255 characters, go in attributes, diagnostics or action responses.
8. **Families follow the setup:** create channel entities from the channels the receiver reports, not the protocol maximum. This is how Subwoofer 2 appears. What the receiver reports changes with its state: one preset on the test unit has one subwoofer instead of two, `CV` lists only the channels the input signal is playing, and a busy or sleeping receiver leaves some queries unanswered. Keep an entity once the receiver has reported its setting (the integration reads them back from the entity registry), add entities for settings that appear later, and show unknown while the setting isn't reported. Deleting and recreating it on every change would break dashboards and history.

## Settings that apply only in some states

Some settings are ignored in certain states, such as Dynamic EQ on a preset with no calibration, Center Spread outside Dolby Surround, or tone control and lip sync in Direct and Pure Direct.

- The entity keeps existing and stays available. It's never created and removed as the state changes.
- It shows the receiver's last reported value, or unknown if there is none.
- Setting it raises a translated error that says why. When a known rule (`docs/PROTOCOL.md` section 7) says it can't apply, the change isn't sent and it raises `ServiceValidationError` with the reason. When the receiver ignores a change after it's sent, it raises `HomeAssistantError` with the likely reason if one is known, else `not_confirmed`. A value off the setting's steps or range raises `ServiceValidationError` with `invalid_value`.
- The condition is exposed as its own entity, such as `binary_sensor.audyssey_calibrated`, so a dashboard can grey out a control without guessing.
- `unavailable` means only that the connection is down. Going unavailable on a mode change would leave gaps in history and fire automations for no reason.
- Standby isn't a lost connection. The receiver answers nearly every query in standby, so settings stay available with real values while it's off, and only the media player shows off. Signal sensors read unknown when there is no signal.

## Zones

The main zone is the receiver device. Zones 2 and 3 are child devices (`ChildDeviceInfo`, Core 2026.9 or newer), not `via_device`, which is deprecated and removed in 2027.8. Zones are created only when the receiver reports them and the user enables them in the options flow. A deselected zone isn't created, and is removed from the registries.

A zone's entities belong to its device. The player's entity ID follows the device name, so Zone 2 of a receiver named "Living Room" is `media_player.living_room_zone_2`, the pattern the community integration used. Its unique IDs start with the zone (`<id>_zone2_media_player`, `<id>_zone2_bass`); the main zone's are unchanged.

| Zone entity | Tier |
| --- | --- |
| Media player | Enabled |
| Bass, treble, sleep timer | Enabled, config |
| Channel levels FL and FR, high pass filter, channel setting, auto standby, quick select | Disabled, config. Quick select recall wasn't tried on the receiver |

The options flow is for structural choices like this. It doesn't offer feature-group checkboxes, because disabled-by-default already does that job.

## Actions

`send_command` is an admin action with a required `config_entry_id`, registered in `async_setup`, with `SupportsResponse.OPTIONAL`. `resync` is registered the same way and returns nothing. Both need `services.yaml`, `strings.json` and `icons.json` entries, and errors are always exceptions.

## Sources

- [Entity registry and disabling](https://contributors.home-assistant.io/core/entities/registry/)
- [Quality scale rules](https://contributors.home-assistant.io/core/quality-scale/rules/)
- [Device registry and child devices](https://contributors.home-assistant.io/core/integrations/device-registry/)
- [Actions](https://contributors.home-assistant.io/core/integrations/actions/)
- [Custom integration brand images](https://contributors.home-assistant.io/core/integrations/brands/)
- [HACS integration requirements](https://www.hacs.xyz/docs/publish/integration/)
