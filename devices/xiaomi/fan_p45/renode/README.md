# Stock fan MCU execution

Runs the unmodified stock MCU application in Renode, with the harness acting as its Wi-Fi module.
`just dev::test --only mcu` runs the check, `--only driver` runs the OpenBeken driver against it, and
`just dev::research::mcu-inspect` inspects the image.

The stock MCU image is not redistributed. Fetch it into `ref/` [with a Xiaomi account](../../cloud/README.md#use);
without it the emulator tests skip.

`just dev::mcu-check` runs the checks in batches, one CPU core each at low priority; `--batch` selects one, `--refresh`
reruns it, and `--probe` finds the first unsupported hardware access instead. A batch's result is reused only while
firmware and fixture hashes match.

## Driver implications

- Power on before setting speed or oscillation: those writes succeed on an inactive fan but change nothing.
- Validate outgoing values against the schema: out-of-range values can still change state, and malformed tokens are
  coerced.
- Unknown writes, incomplete property tuples and unknown commands can resume polling with no result; tolerate missing
  replies.
- Power off alone does not prove timer expiry: the [motor-board timeout](../software.md#mcu-behaviour) also switches the
  fan off.

A synthetic motor-board peer answers the `PANE`/`PANS` requests with a checksummed, zero-fault `CTRL` frame, so the
timeout stays quiet in normal runs; it can be disabled or made to send bad checksums.

## Target identification

Vector targets, reset code, interrupt layout, register map and image size point to an **HT32F50230-compatible** MCU. The
physical chip is unconfirmed. The vector layout matches Holtek's
[startup file](https://github.com/cmsis-packs/cmsis-dfp-ht32/blob/ad6431ee783969f38d3370fe67d80f86d4884e83/ARM/Startup/Holtek/HT32F5xxxx/startup_ht32f50220_30.s).

## Production target

[`target.py`](target.py) declares this MCU as the [BL602 target bridge's](../../../../tools/renode/README.md) peer. The
startup is the contribution's p45 preset plus a UART1 selection on GPIO21 TX / GPIO20 RX. The test checks power, speed,
oscillation and angle through ordered write, notification and readback, and that a speed write while off reconciles back
to the MCU's value. Simultaneous power-on is not modelled.

## Not covered

The bootloader, updates, low-power modes, physical timing, configuration EEPROM, motor feedback and PWM waveforms. UART
transmission is synchronous; unsupported peripheral use produces diagnostics rather than silent success.
