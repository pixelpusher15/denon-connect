# Denon Connect

A Home Assistant integration for Denon AV receivers. It connects over the receiver's IP control protocol, gets changes pushed to it as they happen, and covers the full range of settings on one device.

**Status:** early development, version 0.1.0. Testing is on a Denon AVR-X3700H.

## Features

- A media player for the main zone: power, volume in half steps, mute, input, sound mode, and now playing with transport controls on the network input (through the receiver's HEOS service).
- Zones 2 and 3, each as its own device with a media player and its settings, turned on in the options.
- The receiver's settings as switches, selects and numbers: Audyssey, tone, surround, levels and channel trims, speaker presets, video, and system settings. The everyday ones are enabled; the rest are added disabled, one click away.
- Signal sensors: decoder, sample rate, audio format and sound mode.
- Actions: `denon_connect.send_command` sends a raw protocol line and can return the reply; `denon_connect.resync` reads everything again.
- Discovery over SSDP, and a reconfigure flow to change the receiver's address.
- Diagnostics, with the serial number, MAC address and IP address redacted.

## Supported receivers

| Receiver | Status |
| --- | --- |
| Denon AVR-X3700H | Tested |
| Other Denon AV receivers with IP control | Expected to work. Settings the receiver doesn't report aren't created. |
| Marantz AV receivers | Discovered, but untested |
| Zone 3 | Built the same way as Zone 2, but untested: the X3700H has no Zone 3 |

HEOS speakers and soundbars aren't receivers and aren't supported.

## Requirements

- Home Assistant 2026.9 or newer.
- On the receiver, set **Setup > Network > Network Control** to **Always On**. Otherwise the control port closes in standby and the receiver can't be turned on from Home Assistant.

## Installation

Through HACS, as a custom repository:

1. In HACS, open the menu, choose **Custom repositories**, and add `https://github.com/pixelpusher15/denon-connect` with the type **Integration**.
2. Install **Denon Connect** and restart Home Assistant.

Or copy `custom_components/denon_connect` into your configuration's `custom_components` folder and restart.

## Setup

A receiver on the same network shows up under **Settings > Devices & services** as discovered: choose **Add**. To add one by hand, choose **Add integration**, pick **Denon Connect** and enter the receiver's IP address or host name.

To change the address later, open the receiver's menu on the integration page and choose **Reconfigure**. The new address must answer as the same receiver.

### Options

**Zones:** Zones 2 and 3 are off by default. Turn on the ones you use, and each gets its own device under the receiver, named "Zone 2" and so on. Only the zones the receiver reports are offered; while it hasn't reported them yet, both are. Turning a zone off removes its device and entities.

## Entities

Which entities are enabled, disabled or marked as configuration or diagnostic, and why, is in [docs/ENTITIES.md](docs/ENTITIES.md). In short:

- Settings stay available while the receiver can't apply them right now, such as tone control in Pure Direct. Changing one then raises an error that says why.
- An entity is unavailable only while the connection is down. Standby isn't a lost connection: settings keep their values while the receiver is off.
- A setting the receiver reported once, such as Subwoofer 2's level on another speaker preset, stays and shows unknown until it's reported again.

## Troubleshooting

- **Can't connect:** check the address and that Network Control is set to Always On.
- **A setting doesn't change:** the receiver silently ignores commands that don't apply in its current state. The integration waits for the receiver to confirm every change and raises an error if it doesn't.
- **Logs:** add this to `configuration.yaml` and restart:

  ```yaml
  logger:
    logs:
      custom_components.denon_connect: debug
  ```

- **Diagnostics:** download them from the receiver's device page and attach them to an issue.

Report problems at [the issue tracker](https://github.com/pixelpusher15/denon-connect/issues).

## Docs

- [Build spec](docs/SPEC.md)
- [Protocol reference](docs/PROTOCOL.md)
- [Parity checklist](docs/PARITY.md)
- [Entity exposure policy](docs/ENTITIES.md)
- [Protocol catalog and HEOS CLI summary](docs/protocol/README.md)

## License

MIT. See [LICENSE](LICENSE).

Denon Connect is an independent project and isn't affiliated with or endorsed by Denon or Marantz.
