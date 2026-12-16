# MIoT serial protocol

Xiaomi's Wi-Fi modules talk to a device's main MCU over MIoT serial: 115200 8N1, ASCII lines, CR terminated. The
[esphome-miot component](https://github.com/dhewg/esphome-miot/blob/f9adeb95322981b789816cdf8366cef40f81ecbd/components/miot/miot.cpp)
is the module-side reference and the [protocol translation](https://blakadder.github.io/miot/) supplies background.

- The MCU polls `get_down` every ~200 ms; the module answers `down <cmd> …` or `down none`.
- Module → MCU: `down set_properties <siid> <piid> <value> …`, `down get_properties …`, `down MIIO_net_change <state>`.
  Supported writes produce results and notifications; some unsupported or incomplete requests get no result.
- MCU → module: `properties_changed <siid> <piid> <value> …`, `event_occured …`, plus boot-time `model`, `mcu_version`,
  `net`, `time` and `get_down`. The module must answer these or the MCU keeps retrying.
- `ble_config set <product ID> <MCU version>` initialises dual-mode modules on each boot, per Xiaomi's
  [dual-mode module guide](https://github.com/MiEcosystem/miio_open/blob/master/wifi-ble/README.md); it doesn't enter
  setup.
- Holding the reset buttons makes the MCU send `restore`, then a new handshake; see
  [network reset](openbeken/PROVISIONING.md#network-reset).
- The MCU beeps once per write request, so related properties belong in one `set_properties` frame.
- MCUs acknowledge writes they don't apply, for example while the device is off; only a readback shows the real state.

## MCU firmware update

The module updates the MCU over the same UART. The translated spec's example is `get_down` → `down update_fw` →
`result "ready"` → `ok`, then an XMODEM download; the MCU answers `"busy"` when it can't update. Stock module firmware
(`BL602/1.0.3`) also sends `down update_fw auto` and `down update_fw force`, and handles the replies `"busy"`,
`"recv_auto"` and `"ready"`. Its XMODEM sender logs a "get crc" error, which suggests the CRC-16 variant, and a
`mcu_boot` status from the MCU. The MCU application images hold no `ready` reply, XMODEM receiver or flash-write code,
so those presumably live in the MCU bootloader, which no downloadable image includes.

Unknown: XMODEM block size, timeouts, what `auto`, `force` and `recv_auto` change, and the `mcu_boot` exchange.
Recording a real update would settle them. The MCU's current firmware can't be backed up first, so an update is one-way.

## OpenBeken driver

The [driver note](openbeken/README.md) covers its behaviour; the
[usage guide](../../repos/OpenBK7231T_App/docs/MIoT.md#home-assistant) covers the `miotFan` Home Assistant binding.
Findings that shaped it:

- BL602's MQTT client buffers 2,048 bytes of output, so discovery sent in one tick fails with `ERR_MEM`. The driver
  sends discovery one message a second from its own outbox once the shared queue is empty, and retries failures.
- `homeassistant/status online` makes the module republish state, not discovery; `scheduleHADiscovery` resends
  discovery.
- HA's number entity sends whole values without a decimal point and passes fractions through. Command templates forward
  the value unchanged, so `miotSet` refuses a typed 0.1, where an `|int` filter would turn it into 0.
- The driver answers `net` with `cloud` once Wi-Fi and MQTT are up; see
  [network-state signaling](openbeken/PROVISIONING.md#network-state-signaling).
