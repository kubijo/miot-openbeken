# OpenBeken on MIoT devices

Many Xiaomi MIoT appliances pair a Wi-Fi module with a separate MCU that runs the appliance. This workspace replaces the
module's firmware with [OpenBeken](https://github.com/openshwprojects/OpenBK7231T_App) and a MIoT serial driver, so Home
Assistant controls the device locally and the stock MCU firmware stays. It holds protocol and hardware notes, emulators,
and build, flashing and test tooling.

## Devices

| Device                                                                 | Module chip               | Status |
| ---------------------------------------------------------------------- | ------------------------- | ------ |
| [Xiaomi Smart Tower Fan 2](devices/xiaomi/fan_p45/) (`xiaomi.fan.p45`) | [BL602](platforms/bl602/) | Works  |

Each device's README holds its goal, status and remaining work. Other MIoT devices with such a module may work with the
same driver, but none has been tested.

## Layout

| Path                        | Contents                                                |
| --------------------------- | ------------------------------------------------------- |
| `devices/<maker>/`          | Manufacturer-wide protocol notes and tooling            |
| `devices/<maker>/<device>/` | One device: goal, hardware, software, decisions, `ref/` |
| `platforms/<chip>/`         | Chip references, emulator models, firmware behaviour    |
| `tools/`                    | Device-independent harnesses and research tools         |
| `repos/OpenBK7231T_App`     | The OpenBeken contribution fork (submodule)             |

Environment and recipe definitions live under [config/](config/).

## Enter the environment

Requires Nix with flakes on x86_64 Linux; direnv is optional.

```sh
git submodule update --init
direnv allow # or: nix develop
just dev::setup
```

Setup downloads the public reference documents, vendor SDKs and compilers, builds OpenBeken for Linux and BL602,
generates compiler databases and runs the flash-vars check. It flashes nothing.

`just` lists modules, `just dev` the development recipes, and `just dev::<tool>` a tool's commands. `XIAOMI_FANS_JOBS`
sets build concurrency. Export `GITHUB_TOKEN` (or `GH_TOKEN`) before direnv loads to authenticate Nix fetches; after
exporting it later, run `direnv reload`.

`nix develop .#analysis` adds Ghidra, sigrok and Renode; their recipes enter it automatically. The
[WaveForms tools](tools/waveforms/README.md) have their own shell.

## Editors

The shell supplies language servers for C, Python, Nix, Bash and YAML. Any editor can use them if it loads `.envrc`
through direnv or is started from `nix develop`.

clangd finds OpenBeken's compilation database through `.clangd` once setup has built it; if the editor was already open,
restart its language servers. `just dev::openbeken::manage context` switches between the host and BL602 databases.

## Builds and generated state

Vendor compilers run inside the Nix-provided `firmware-env` filesystem; no system SDK is needed. Each build copies
uncommitted OpenBeken edits into its private build checkout. Outputs and logs live in each tool's `.state/`: BL602
firmware under `tools/openbeken/.state/workspace/output/`, host binaries under `tools/openbeken/.state/host-<mode>/`.
Delete a `.state/` and rerun setup to start clean. `.tmp/` is disposable; it also holds uv's writable environment.

Keep credentials, session data, flash dumps and captures under ignored `private/`.

## Validate

`just dev::format`, then `just dev::validate`. The flake only sees files Git tracks, so stage new files first. After
editing Python dependencies, refresh the lock with `uv lock`. `just dev::outdated` reports newer Nix inputs and Python
releases without changing anything.

> [!NOTE]
>
> **Prior art**
>
> - Firmware: [OpenBeken](https://github.com/openshwprojects/OpenBK7231T_App) and [dhewg](https://github.com/dhewg)'s
>   [esphome-miot](https://github.com/dhewg/esphome-miot).
> - MIoT: [blakadder's protocol translation](https://blakadder.github.io/miot/) and the
>   [spec catalogue](https://home.miot-spec.com/).
> - BL602: [Pine64's research](https://github.com/pine64/bl602-re).
> - Smart Tower Fan 2: [ccandy79](https://github.com/ccandy79)'s mapping in
>   [esphome-miot PR #79](https://github.com/dhewg/esphome-miot/pull/79) and the
>   [wiki](https://github.com/dhewg/esphome-miot/wiki/Xiaomi-Smart-Tower-Fan-2), and its
>   [MIoT spec](https://home.miot-spec.com/spec/xiaomi.fan.p45).

## License

Parent-owned tooling and documentation are MIT-licensed ([LICENSE](LICENSE)). Submodules and dependencies keep their own
licenses.
