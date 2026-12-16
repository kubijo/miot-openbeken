# BL602 production startup and MIoT bridge

Runs OpenBeken's generated BL602 flash image in Renode. The stock fan MCU side is the
[fan MCU fixture](../../devices/xiaomi/fan_p45/renode/README.md).

Build the BL602 firmware first (`just dev::setup`, or `just dev::openbeken::image` after source edits), then run
`just dev::test --only renode target`. `just dev::research::bl602 --probe` finds the first unsupported hardware
operation or firmware assertion; it never counts as a pass. `--elf` and `--flash` select another matching pair; the
ELF's loadable bytes must match the image. Raise `--wall-timeout` on slow hosts; it does not change virtual-time
deadlines.

The target bridge runs the same executable against a device's MCU in a second machine. A device declares its peer as a
`PeerMcu` in its own `target.py`; the bridge writes its startup scripts into a LittleFS partition of a flash copy,
without replacing any code. Results, logs and hash-stamped evidence go to `.state/`; editing an input during a run
invalidates it.

The run starts after a synthetic bootloader handoff, with the mask ROM from
[Pine64's BL602 research](https://github.com/pine64/bl602-re/tree/ed05fb4072a649efec11cc242edfa8478ebf7dfc/images)
(dumped from a PineCone BL602L20, pinned by SHA-256 in `manage.py`). Wi-Fi runs initialization only, so association, AP
operation and traffic are out of reach. Register semantics follow the BL602 reference manual from the
[chip references](../../platforms/bl602/README.md#references) and the SDK drivers.
