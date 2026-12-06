# Denon Connect

A Home Assistant integration for Denon AV receivers. It connects over the receiver's IP control protocol and covers the full range of settings on one device.

**Status:** early development, version 0.1.0. The integration installs through HACS as a custom repository and runs: media player with sound modes and now playing on the network input, signal sensors, the receiver's settings, speaker presets, and the `send_command` and `resync` actions (milestones 2 to 4 of the spec). Zones and discovery are still to come. Testing is on a Denon AVR-X3700H.

## Docs

- [Build spec](docs/SPEC.md)
- [Protocol reference](docs/PROTOCOL.md)
- [Parity checklist](docs/PARITY.md)
- [Entity exposure policy](docs/ENTITIES.md)
- [Protocol catalog and HEOS CLI summary](docs/protocol/README.md)

## License

MIT. See [LICENSE](LICENSE).

Denon Connect is an independent project and isn't affiliated with or endorsed by Denon.
