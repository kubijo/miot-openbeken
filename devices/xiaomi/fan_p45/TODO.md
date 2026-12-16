# TODO

## Owner flashing guide

A page for owners who only want OpenBeken on their fan, without the development workspace:

1. Disassembly: opening the fan to reach the control board and its Wi-Fi module.
2. Test points: an ASCII top view of the module pads used for flashing, with the antenna as orientation landmark.
3. Flashing: back up the stock flash, then write the OpenBeken image, linking the
   [flashing sequence](hardware.md#flashing-and-restore) instead of repeating it.
4. First setup: join the `Xiaomi-Fan-p45-<8 hex>` access point and enter the Wi-Fi credentials.
5. MQTT: broker host, port and user for Home Assistant discovery.
6. Updates: later OpenBeken releases over OTA.
7. Restore: writing the backup back to return to stock firmware.
