# Isolated Home Assistant lab

A disposable Home Assistant and Mosquitto pair, connected to the native OpenBeken host build. Its MIoT driver talks over
real UART messages to the unchanged fan MCU image running in Renode. It needs a working Docker daemon.

- `just dev::lab::emulator --help` lists the lifecycle commands. Startup prints the loopback URL and where the login is
  saved; the configuration survives stops, and reset removes only this lab's.
- The **Tower fan** sidebar dashboard puts power, speed, mode, oscillation, angle, profile, timer and remaining time in
  one panel. HA's fan popup has no fields for the extra controls, so they are standard entities.
- `just dev::test --only ha` runs the verification on a fresh Compose project each time.

Ports bind to loopback, and the containers and bridge share at most two CPUs at low priority. MQTT is anonymous inside
the lab, so don't reuse the configuration on a shared network. Credentials, logs and HA state stay in ignored `.state/`;
the UART exchange goes to `exchanges.jsonl` and the host build's log to `peer/host.log`.

## Physical fan

`just dev::lab::fan up --fan-address <ip>` starts a separate session without the emulated MCU, for a flashed fan to
join; later runs reuse the address. Its broker adds one LAN listener that rejects anonymous clients. `up` prints a
per-session login and this host's address for the fan's MQTT settings, waits for the fan and installs the dashboard. If
ufw is active it prints the rule to open the port, because Docker doesn't always bypass it. `record` logs both
directions into `private/captures/`; the session runs until `down`.

## Verification boundary

The check drives HA's real MQTT integration, entity registry and service API, and passes only on MCU-confirmed state.
The bridge synthesizes no driver replies or MCU state; the MCU's motor-board UART gets a stub that only acknowledges,
avoiding the [motor-board timeout](../software.md#mcu-behaviour). These runs establish ordering and recovery, not
timing: [browser verification](../playwright/README.md) covers latency. Not covered: Supervisor, add-ons, HAOS
networking, radio, motors and BL602 resource use.
