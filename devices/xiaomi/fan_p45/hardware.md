# Xiaomi Smart Tower Fan 2: hardware reference

| Item            | Detail                                                     |
| --------------- | ---------------------------------------------------------- |
| Fan             | BPTS02DMU; MIoT xiaomi.fan.p45                             |
| Wi-Fi module    | Xiaomi MHCWB5G-B; Bouffalo BL602; LCC-18                   |
| Main controller | Inferred HT32F50230-compatible target; marking unconfirmed |

Paths were measured by continuity on the unpowered, populated board; in-place component values are approximate. The
[BL602 reference](../../../platforms/bl602/README.md) covers the chip, flashing and OpenBeken behaviour.

The controller marking reads `ARM / M782994 / C4277000102`, with no part-number match. It has 12 leads per side, like
Holtek's 24-pin SSOP, and the measured UART, debug and reset leads fit that pinout if the dimple marks pin 1.

## Board markings

`MJFS-P45 HW B1-CTRL-V1.0` is the top control panel: buttons S1–S5, LEDs D1–D5 and D10–D12, and the programming header.
No module pad reaches a button or LED, so the controller drives every LED, including the Wi-Fi indicator.

Test points:

- beside the module: `RX`, `TX`, `GND`, `3V3`;
- beside the controller: `MCU_RX`, `MCU_TX`;
- between them, by the series resistors: `WIFI_TXD`, `WIFI_RXD`;
- controller header: `GND`, `RESET`, `SWCLK`, `SWDIO`, `VDD5`;
- `XP1`: `GND`, `TX`, `RX`, `+5V`, a ribbon to `XP3` on the board with the 12 V input, probably the
  [motor-board link](software.md#mcu-behaviour).

The stock device tree maps `/dev/ttyS1` to GPIO3/GPIO4; `startDriver MIoT 21 20` moves it to GPIO21 TX and GPIO20 RX.

## Module footprint: LCC-18, 18 × 20 mm

Top view, antenna up, pads counter-clockwise from the upper left. Pads 1 and 18 measure 0 Ω to `3V3` and `GND`; pad 8
measures 10 kΩ to GND. The shield dot sits near pad 18, not pad 1.

```text
                             antenna
                             ═══════
                         ┌──────────────┐
  3V3 ──────(0R)──── 1 o─┤           *  ├─o 18 ──(0R)── GND
                     2 o─┤              ├─o 17
                     3 o─┤              ├─o 16
                     4 o─┤  MHCWB5G-B   ├─o 15
 WIFI_RXD ──[100R]── 5 o─┤              ├─o 14
 WIFI_TXD ──[100R]── 6 o─┤              ├─o 13
                     7 o─┤              ├─o 12 ── TX test point
  GND ──────(10k)─── 8 o─┤              ├─o 11 ── RX test point
  GND ────────────── 9 o─┤              ├─o 10
                         └──────────────┘
```

Roles as measured and exercised on this board; — connects to nothing. The centre paddle is pad 19 (GND).

| Pad | On this board               |
| --- | --------------------------- |
| 1   | 3V3                         |
| 2   | Pulled up                   |
| 3   | Pulled up inside module     |
| 4   | —                           |
| 5   | GPIO20, MCU UART RX         |
| 6   | GPIO21, MCU UART TX         |
| 7   | —                           |
| 8   | GPIO8 BOOT, 10 kΩ to GND    |
| 9   | GND                         |
| 10  | —                           |
| 11  | GPIO7 UART0 RX, `RX` point  |
| 12  | GPIO16 UART0 TX, `TX` point |
| 13  | —                           |
| 14  | —                           |
| 15  | —                           |
| 16  | —                           |
| 17  | —                           |
| 18  | GND                         |

## Continuity map

The MCU UART is level-shifted between the 5 V controller and the 3.3 V module; both sides carry identical traffic.

```mermaid
flowchart LR
    MCU6["MCU pin 6"] --- TX["MCU_TX"]
    MCU7["MCU pin 7"] --- RX["MCU_RX"]
    TX --- D8["D8"] --- WIFI["WIFI_RXD"]
    WIFI --- R100["100 Ω"] --- MOD["MHCWB5G-B pad 5 (U1RXD)"]
    WIFI --- RXPULL["~10 kΩ"] --- V3["3V3"]
    MODTX["MHCWB5G-B pad 6 (U1TXD)"] --- R100TX["100 Ω"] --- WTX["WIFI_TXD"]
    WTX --- R47["R47 ~4.7 kΩ"] --- Q8["Q8"]
    RX --- R5["R5 ~10 kΩ"] --- VDD5["VDD5"]
```

Pads 2–4, 7, 10 and 13–17 connect to nothing beyond pad 2's pull-up, not even the controller's `RESET`. The preset needs
no extra pin handling.

Controller, antenna north, assuming the upper-right dimple is pin 1:

```text
                         antenna ^

                         MCU_RX   MCU_TX
                              v   v
         12  11  10   9   8   7   6   5   4   3   2   1
        ┌─┴───┴───┴───┴───┴───┴───┴───┴───┴───┴───┴───┴─┐
        │             ARM controller                  * │
        │                                               │
        └─┬───┬───┬───┬───┬───┬───┬───┬───┬───┬───┬───┬─┘
         13  14  15  16  17  18  19  20  21  22  23  24
          ^                   ^   ^
      RESET               SWCLK   SWDIO
```

`MCU_RX`/`MCU_TX` reach pins 7/6; `RESET`, `SWCLK` and `SWDIO` reach pins 13, 18 and 19. On the HT32F50230 24-pin SSOP
those pins are PA3 / UART0 RX, PA2 / UART0 TX, nRST, SWCLK and SWDIO, which supports but does not prove the chip model.

## Passive logic-analyser capture

Out of the fan, the control board runs from 5.0 V at `XP1` (500 mA limit, ribbon off) and draws 70 mA. The `3V3`/`GND`
rail can power the module alone.

With board power off, connect the analyser's ground to the module `GND` point and its `DIN` inputs to the signals.
Outputs and power leads stay disconnected; nothing drives BOOT, EN or either UART. `DIN` takes 0–5 V
([Digilent's input table](https://files.digilent.com/manuals/WaveForms/3.24.3/start4.html)), so the 5 V side is safe.
Decode at 4 MSa/s as 115200 8N1, idle high, CR-terminated ASCII.

Observed:

- The controller sends `get_down` every ~199 ms; the module answers `down none`.
- At boot the controller sends `model`, then `ble_config set 19551 0005` until the module stops answering `error`, then
  `mcu_version` and `set_mcu_auto_ota`. An unprovisioned module answers `net` with `offline`, and the controller then
  reports no panel presses.
- The stock firmware prints its NuttX boot log on `TX` (pad 12) ~50 ms after power-up. BOOT stays low. `WIFI_TXD` picks
  up crosstalk from `TX` until about 0.4 s after power-up.
- With BOOT held high at power-on, the module stays silent on its MCU UART while the controller repeats `model`.

## Flashing and restore

The commands, speeds and tool limits are in the
[BL602 reference](../../../platforms/bl602/README.md#flashing-and-restore).

1. Power: the control board from 5.0 V at `XP1`, as in the [capture setup](#passive-logic-analyser-capture), or the
   module alone from the `3V3`/`GND` points. Leave it off.

2. Wire a 3.3 V USB-UART adapter, still unplugged from USB:

   | Adapter | Board              |
   | ------- | ------------------ |
   | GND     | module `GND` point |
   | TXD     | `RX` (pad 11)      |
   | RXD     | `TX` (pad 12)      |
   | VCC, 5V | unconnected        |

3. Jumper BOOT (pad 8) to `3V3`.

4. Power on, then remove the jumper.

5. Plug the adapter into USB.

6. Read: the tool reports flash ID `C8401680` (4 MiB, GigaDevice). Two reads were byte-identical and matched the chip's
   SHA-256. Reads land in ignored `private/flash/backups/`.

7. Write: a restore needs no retries, ends with a matching hash, and boots exactly as before.

8. Power off and disconnect the adapter's TXD and RXD. Left unpowered on the console lines, it echoes output onto
   `U0RXD`; the stock firmware then asserts 18 ms after boot and never talks to the MCU.

### OpenBeken image

`just dev::openbeken::image` builds `private/flash/openbeken-p45.bin`, a complete 4 MiB image written like a restore. It
holds the SDK's GigaDevice image with the p45 preset and `miotAllowNetworkReset 1` in LittleFS; everything else is
erased. On first boot the module answers the MCU and opens the `Xiaomi-Fan-p45-<8 hex>` setup network, named after the
last 8 hex digits of its MAC. Safe mode skips the preset and uses OpenBeken's default `OpenBL602_<MAC suffix>`.
