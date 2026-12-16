import '../tools/just/prelude.just'

set working-directory := '..'

# Run Home Assistant and MQTT against the emulated stock MCU; see --help.
emulator *args:
    @{{ nix_analysis }} python {{ quote(repo_root / 'devices/xiaomi/fan_p45/home-assistant/manage.py') }} "$@"

# Run Home Assistant against the physical fan, and record its MQTT traffic; see --help.
fan *args:
    @{{ nix_analysis }} python {{ quote(repo_root / 'devices/xiaomi/fan_p45/home-assistant/fan.py') }} "$@"
