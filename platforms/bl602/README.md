# Bouffalo BL602

Chip-level reference for BL602 Wi-Fi modules. Board wiring lives under [devices/](../../devices/).

## References

`just dev::references` fetches Bouffalo's BL602/BL604 datasheet (v1.6), reference manual (v1.2), ISP protocol notes and
Pine64's PineNut-01S schematic into `ref/`, pinned by SHA-256 in [`ref/sources.json`](ref/sources.json). `renode/` holds
the Renode platform and peripheral models ([coverage](../../tools/renode/README.md)); [`flashmap.py`](flashmap.py)
parses the flash layout.

| Function                                 | BL602 GPIO                         | QFN32 pin    |
| ---------------------------------------- | ---------------------------------- | ------------ |
| UART0 RX (bootloader)                    | GPIO7 / RXD0                       | 16           |
| UART0 TX (bootloader)                    | GPIO16 / TXD0                      | 27           |
| BOOT strap: 0 = flash, 1 = UART download | GPIO8                              | 17           |
| CHIP_EN                                  | —                                  | 12           |
| 40 MHz XTAL                              | XTAL_IN / XTAL_OUT                 | 18 / 19      |
| VDD33                                    | AVDD33_1/2, AVDD33_AON, VDD33_DCDC | 7, 8, 15, 23 |

## Flashing and restore

GPIO8 high at power-on selects download mode on UART0. Wiring and step order are in the fan's
[flashing sequence](../../devices/xiaomi/fan_p45/hardware.md#flashing-and-restore).

- **Back up:** `just dev::bench::flasher` runs OpenBeken's
  [BK7231GUIFlashTool](https://github.com/openshwprojects/BK7231GUIFlashTool) in ignored `private/flash/`; a full read
  is `fread --chip BL602`, 85 s for 4 MiB. A second read straight after needs a few sync attempts. Bouffalo's
  `bflb-mcu-tool` cannot read flash. No open tool reads eFuses; the ROM's read command (`0x41`) would need a script.
- **Restore:** `fwrite <dump> --chip BL602 --port <device>`. For a full `BFNP` dump it erases the range, writes the file
  unchanged and checks the chip's SHA-256.
- **Inspect:** `just dev::bench flashmap <dump>` prints the partition table and populated regions.

The fan's [OpenBeken image](../../devices/xiaomi/fan_p45/hardware.md#openbeken-image) is a full flash image written the
same way.

## OpenBeken on BL602

- `/api/ota` keeps running the old image until `/api/reboot`. MQTT settings saved on `/cfg_mqtt` apply without a reboot.
- The console on `U0TXD` runs at 2,000,000 baud. Flag 31 accepts commands on that UART and needs flag 26 so drivers stay
  on UART1. The first line after connecting TXD gets no reply, so the console tool sends an empty line first.
- The chip temperature sensor reads nonsense, such as -54.69 °C and -24.51 °C a minute apart.

### Wi-Fi setup

Measured on an Android phone: the setup AP lists about 10 networks within 4 s, and the phone opens the page 3 s after
joining. A wrong password brings the AP back after 33 s with the reason; the right one joins and is saved in 6 s, with
lwIP peaking at 5,064 of 14,336 bytes.

- The SDK's own DNS server answers every name with 192.168.169.1, not the AP's address; the captive DNS binds port 53
  before the AP starts.
- AP and station together fail: the AP drops from scans for ~30 s, transmit descriptors run out (`No enough DESC`), free
  heap falls from 99 KB to 31 KB and the module stops answering. `OpenAP` stops the station and holds back reconnects.
- Android leaves an AP ~20 s after a page loads unless `generate_204` and `gen_204` answer 204, which they do.
- `wifi_mgmr_sta_connect_ext` silently refuses passwords under 8 characters except 5; the setup page rejects them.
- The SDK retries a join every 9 s; an outside retry aborts it with code 23 or 26, so the trial leaves retries to the
  SDK. A wrong password is code 6, 802.11 reason 15. A missing network gives `SSID error` every 5 s until the 30 s
  deadline.
- A PC keeps listing the AP for 30 s after it stops; judge AP state from the console.

### HTTP and lwIP

- The SDK's 8 KB lwIP heap also holds every socket write's copy, so overlapping replies exhaust it and blocked writes
  wait a 1 s poll interval. The build uses 14 KB, the most `ram_wifi` fits.
- Upstream sends every HTTP fragment as its own `send()`: 26 per poll, 386 for `cfg_pins`. `ENABLE_HTTP_BATCHING` sends
  through the 2 KB reply buffer: 1 write per poll, 4 per page.
- Requests are served one at a time: medians 58 ms sequential, 1.2 s for 20 in parallel.
- Power save is off; `PowerSave 1` makes stalls longer.
- **Radio resets:** the closed `libwifi.a` resets the radio when a data frame waits 200 ms, prints `Recovery MAC` and
  loses packets. The limit is a constant in `txl_payload_handle_backup` and the first entry of `TX_TIMEOUT`, both in
  `txl_cntrl.o`; `pre_build.sh` raises both to 2 s. In 5 minutes of pings, resets went from 134 to 0 and loss from 4.1%
  to 0.3%, but the average reply rose from 46 to 68 ms. Management frames entering an idle queue share the limit.
- **Connect timeouts:** lwIP refuses a port it still holds in TIME_WAIT, for up to 2 minutes, and Linux can reuse one
  within seconds. `lwip_reopen_time_wait.diff` lets a newer SYN reopen it; reuse after 0.5–20 s went from 0 to 12 of 12.
  If the old connection was open for more than about 17 s, reuse can still time out.

With both fixes, 2 clients polled `/api/pins` (1.5 KB) every 1 s for 12 hours from 2026-12-16, alongside 20 pings per
second:

- All 86,390 requests were answered: median 70 ms, 99% within 470 ms, 56 over 1 s, slowest 2.0 s.
- No radio resets, restarts or MQTT drops. Free memory was 82,088 bytes at both ends, 58,552 at the lowest.
- 360 of 849,674 pings were lost (0.04%), partly in hourly clusters of 5–8 with an unknown cause.

Browsing on top of polling used to stall some requests for 1.5–4.4 s. With the fixes, 10 minutes of it gave 520 page
loads and 1,200 polls, all answered within 0.8 s, with no radio resets.

The builds below predate both fixes. On 2026-12-15 each was polled the same way for 7 min; every reply arrived whole.

| Build                             | Median | Over 1 s  | Slowest | Refused |
| --------------------------------- | ------ | --------- | ------- | ------- |
| 8 KB heap, no batching (upstream) | 243 ms | 119 / 720 | 6.1 s   | 2       |
| 14 KB heap, no batching           | 309 ms | 74 / 771  | 5.5 s   | 1       |
| 14 KB heap and batching           | 80 ms  | 48 / 802  | 2.7 s   | 0       |

[Chart and data](measurements/2026-12-15-http/), from an earlier rebase of `pr/miot-fan` (`ea36328e`). To repeat, build
the variants with `just dev::openbeken::manage build-bl602 --without <commit> --undefine ENABLE_HTTP_BATCHING`, where
the commit is `BL602: raise the lwIP heap to 14 KB`, then use `just dev::openbeken::device poll` and `compare`.
