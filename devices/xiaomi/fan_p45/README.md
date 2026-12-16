# Xiaomi Smart Tower Fan 2 (xiaomi.fan.p45)

Goal: run OpenBeken on the fan's soldered-in BL602 Wi-Fi module, controlled locally from Home Assistant. The stock MCU
still drives the fan; OpenBeken talks to it over MIoT UART.

The end product is an updater TUI in Python for non-developers with a USB-UART adapter. It backs up the stock flash,
installs the tested OpenBeken build, brings the MCU to a known firmware, and can restore stock. Network setup then
happens on the fan itself; see the [decision log](decisions.md).

References: [hardware](hardware.md), [software](software.md), [MIoT protocol](../miot.md),
[BL602](../../../platforms/bl602/README.md). Harnesses: [stock MCU fixture](renode/README.md),
[HA lab](home-assistant/README.md), [browser check](playwright/README.md). Run `just` for commands.

## Status

The fan runs the `miotFan` build. From Home Assistant over MQTT, power, speed, presets, oscillation, swing angle, timer,
light, beeper and child lock round-trip within about a second. Setup runs through the captive portal, state survives a
reboot, HTTP OTA works, and the stock flash backup restores cleanly. A 12-hour polling run passed without a failed
request, restart or MQTT drop; see [HTTP and lwIP](../../../platforms/bl602/README.md#http-and-lwip).

## Hardware gates

All passed:

1. In-place flashing; see [flashing and restore](hardware.md#flashing-and-restore).
2. Backup and restore: the 4 MiB backup matches the chip's own SHA-256, and the restored module boots into the stock MCU
   exchange; see the [flash layout](software.md#stock-module).
3. OpenBeken on the board: handshake, setup AP, saved credentials, a wrong password during setup, OTA and the motor
   controls.

## Remaining work

Remove each entry once it is closed.

On the fan:

- Record MQTT at the broker during a long run; the 12-hour run saw it only from the fan's console.
- The physical Standby + Mode reset; `restore`, cleared credentials and the reopened setup AP are verified only in the
  fixtures.
- Confirm that panel changes push `properties_changed` once the driver reports `cloud`; see
  [network-state signaling](../openbeken/PROVISIONING.md#network-state-signaling).
- Check the fan's Wi-Fi indicator against the reported network state.
- The MCU beeps several times when the setup AP opens; capture the MCU line to see whether it beeps at `offline` or
  `uap`.
- Read the littlefs file list in the stock Data partition; see [stock module](software.md#stock-module).
- BL602 chip temperature and eFuse reads; see the [BL602 notes](../../../platforms/bl602/README.md).

Network setup:

- Design the MQTT step: defaults `homeassistant.lan`, MQTT port 1883, HA port 8123, and a dedicated broker user, since
  the Mosquitto add-on reserves `homeassistant`. After saving, run `scheduleHADiscovery 1`: a reconnect doesn't resend
  discovery, so retained configs show the old firmware version until HA restarts.
- After a failed attempt the phone must rejoin the setup AP by hand. The form says so; that text is untested on a phone.
- Only Android's connectivity checks get a 204; other platforms' checks are redirected and may make the phone leave.
- A configured module that loses its network retries forever; see
  [losing the network](../openbeken/PROVISIONING.md#losing-the-network).
- Compatibility with WPA3 routers is unverified.

Updater and MCU:

- The updater TUI.
- A flashing guide for owners who only want to flash their fan; outline in [TODO](TODO.md).
- The MCU firmware update over UART is only partly known; see [MCU firmware update](../miot.md#mcu-firmware-update).

Before the pull request:

- BL602_ALT: upstream's Makefile fetches its toolchain from Bouffalo's `default` release, which returns 404; the tarball
  is under `compact-old`.

Deferred: Xiaomi BLE onboarding, extra properties and actions, broader peripheral emulation.

## Contributing upstream

Work in `repos/OpenBK7231T_App` on `pr/miot-fan`, based on upstream `main`, in OpenBeken's style; parent tooling stays
here. Upstream squash-merges, so the work goes up as one PR of split `Area: description` commits:

- each change to existing upstream code is its own commit, so it can be dropped or gated;
- new code lands in its final state;
- every commit builds and passes the host self-tests;
- optional commits, such as `NetDiag` and the two SDK patches, come last.

Emulation doesn't verify the hardware or radio. Integration tests use an isolated Home Assistant.
