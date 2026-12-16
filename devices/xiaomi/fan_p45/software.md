# Xiaomi Smart Tower Fan 2: software reference

The Wi-Fi module talks to the main MCU over [MIoT serial](../miot.md). Behaviour below was observed on the fan or in the
[stock MCU fixture](renode/README.md), which runs the unchanged MCU image; its parser quirks are under
[driver implications](renode/README.md#driver-implications).

## Property map

From the [MIoT schema](https://home.miot-spec.com/spec/xiaomi.fan.p45) and
[PR #79](https://github.com/dhewg/esphome-miot/pull/79/files); the MCU's acceptance rules can differ from the schema.

| SIID.PIID | Property        | Values                       | HA mapping  |
| --------- | --------------- | ---------------------------- | ----------- |
| 2.1       | Power           | bool                         | on/off      |
| 2.2       | Fault           | uint8; 0 = OK                | diagnostic  |
| 2.3       | Mode            | 0 direct, 1 natural, 2 sleep | preset      |
| 2.4       | Natural profile | 1–4                          | preset      |
| 2.5       | Speed           | 1–100                        | percentage  |
| 2.6       | Oscillation     | bool                         | oscillation |
| 2.7       | Swing angle     | 30/60/90/120/150             | select      |
| 5.1       | Indicator light | bool                         | switch      |
| 7.1       | Beeper          | bool                         | switch      |
| 11.1      | Child lock      | bool                         | switch      |
| 12.1      | Delay preset    | bool; see below              | unbound     |
| 12.2      | Delay duration  | uint16; 0–480 min            | number      |
| 12.3      | Remaining delay | uint16; 0–480 min            | sensor      |

Developer properties 13.x take write-only strings for direction and natural-wind curves. PR #79 lists actions 2.3
toggle, 2.4 turn-right, 2.5 turn-left, 13.1 toggle-mode and 13.2 loop-gear.

## MCU behaviour

- Modes 0, 1 and 2 are accepted; mode 3 is rejected with `-4005`, leaving the mode unchanged. In natural mode all four
  profiles are accepted; choosing Sleep resets the profile to 1.
- Writes while the fan is off are acknowledged but not applied, presets and timers included; see
  [MIoT serial](../miot.md).
- Timer: `12.2 = 1` sets duration and remaining time to 1 with the timer disabled; enabling `12.1` overwrites both with
  60; disabling clears all three; 1200 is clamped to 480. The binding therefore writes `12.2` directly and uses 0 to
  cancel. Both fields count down together, the fan switches off on time (59.6 s for 1 minute), and both reset to 0.
- The MCU talks to the motor board over a second UART. Without that peer it shuts the fan off after about 15 s with
  fault 0; on the fan, unplugging the motor board makes it beep three times and switch off. Without motors connected it
  switches off about 1.5 s after an oscillation or angle write.
- Oscillation and angles 30–150 are confirmed within 0.6 s; the sweep is visibly narrower at 30° than at 150°.
- A module reboot leaves the fan running; the driver reads every property back within 2.2 s of boot.
- The MCU sends no `properties_changed` until the module reports `cloud`; panel changes otherwise reach the driver only
  through its 10-second readback. See [network-state signaling](../openbeken/PROVISIONING.md#network-state-signaling).

## Home Assistant

The fan is discovered as "Xiaomi Smart Tower Fan 2": a fan entity for power, percentage and oscillation, the swing angle
as a select, and presets Direct, the four natural profiles and Sleep. A profile goes out in one frame with its mode.
Light, beeper and child lock are configuration switches, with a timer number and a remaining-time sensor. Diagnostic
entities need self-state flags 10 and 2, which the preset sets.

On the fan, every control comes back confirmed within 1 s; the timer box sends one write per step. Free heap dips to
about 42 KB 19 s after boot, during discovery, then holds at 82 KB.

## Stock module

The image in `ref/` is the fan MCU application, [fetched with a Xiaomi account](../cloud/README.md#use). In the stock
module's [flash](hardware.md#flashing-and-restore), image signing and flash encryption are disabled: the first two OTP
bytes, which `bflb-mcu-tool` reads as `sign` and `encrypted`, are zero. The flash is plaintext, with readable boot log
strings and code.

| Partition | Address               | Size          | Stock content                               |
| --------- | --------------------- | ------------- | ------------------------------------------- |
| FW        | `0x010000`/`0x190000` | 1536 KiB each | slot 0: 1260 KiB NuttX app; slot 1 is `mfg` |
| mfg       | `0x190000`            | 1536 KiB      | 176 KiB image, likely factory test firmware |
| Ota       | `0x310000`            | 884 KiB       | zero-filled                                 |
| Data      | `0x3ED000`            | 64 KiB        | littlefs, 4 KiB blocks; 16 KiB in use       |
| BT        | `0x3FD000`            | 8 KiB         | zero-filled                                 |
| phyinit   | `0x3FF000`            | 4 KiB         | zero-filled                                 |

The bootloader occupies `0x0`–`0xD000`; both partition-table copies, at `0xE000` and `0xF000`, pass their CRC checks.
The littlefs Data partition holds the device identity and settings, so a restore must return it intact.
