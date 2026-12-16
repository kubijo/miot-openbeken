# Wi-Fi setup and recovery on BL602

OpenBeken's own setup access point replaces Xiaomi Home's BLE onboarding, which isn't needed.

## First setup

With no saved network, the module opens a setup AP named `Xiaomi-Fan-p45-<8 hex>`, set by the preset's
`DeviceInfo setupAP`. Safe mode skips the startup script, so its AP carries the device name, `OpenBL602_<MAC suffix>`
unless renamed. Join it; Android opens the setup page by itself, otherwise browse to `http://192.168.4.1/`. Submit the
router's credentials and the module saves them and joins. The portal's measured behaviour is in the
[BL602 notes](../../../platforms/bl602/README.md#wi-fi-setup).

Credentials live in OpenBeken's configuration. Startup scripts and the MIoT mappings they set up are stored separately
and survive a network change.

## Losing the network

A wrong password or a vanished router makes the module retry indefinitely; it doesn't reopen the setup AP by itself.
Three ways reopen it:

1. `OpenAP`, while the web UI or MQTT still answers, opens the AP and keeps the saved credentials.
2. Safe mode: several starts interrupted before boot completes open the AP and skip drivers and startup scripts, MIoT
   included. The `SafeMode` console command triggers it too.
3. Holding Standby and Mode on the fan clears the saved networks, once [network reset](#network-reset) is enabled.

## Network reset

Holding Standby and Mode until a long beep is Xiaomi's documented network reset
([fan FAQ](https://www.mi.com/global/support/faq/details/KA-359236/)). The stock MCU then sends `restore` over the UART.
That is verified against the unchanged image in the [stock MCU fixture](../fan_p45/renode/README.md); the physical
button hold is not yet checked on the fan.

Enable it with `miotAllowNetworkReset 1` after `startDriver MIoT` in the startup script; otherwise the driver replies
`error`. An accepted `restore`:

- clears both Wi-Fi slots, since the alternate one can be picked at startup;
- keeps every other setting and the startup scripts;
- drops queued writes, blocks new ones and reboots once; repeats are acknowledged without delaying the reboot.

After the reboot the MCU repeats its handshake, and fresh reads resynchronise the fan's state.

## Boot counter

Upstream's BL602 flash-vars HAL lost its successful-boot baseline on the second increment, so failed starts never added
up to safe mode. The branch fixes this in its own commit. `just dev::test --only flash-vars` runs its regression, the
real HAL against file-backed EasyFlash.

## Network-state signaling

The driver answers `net` the way stock firmware would, reporting `cloud` once Wi-Fi and MQTT are up; the
[usage guide](../../../repos/OpenBK7231T_App/docs/MIoT.md#state-and-recovery) defines the mapping. A local broker still
gets `cloud`, because only that state makes the stock MCU send notifications:

- A power-button change notifies about 50 ms after the last poll under `cloud`, and not within 2 s under `local`.
- A timer power-off notifies under `cloud` only.

These timings come from the stock MCU fixture. In the [browser lab](../fan_p45/playwright/README.md), losing and
regaining the broker switches the MCU between `local` and `cloud`, and button and timer notifications reach Home
Assistant.

Open items, including WPA3 and the fan's Wi-Fi indicator, are in the fan's
[remaining work](../fan_p45/README.md#remaining-work).
