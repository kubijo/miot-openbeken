import '../tools/just/prelude.just'

set working-directory := '..'

# Test anonymous firmware metadata access for a model and server region.
[group('cloud')]
cloud-probe *args:
    @{{ nix_dev }} python {{ quote(repo_root / 'devices/xiaomi/cloud/manage.py') }} probe "$@"

# Open Ghidra.
[group('mcu')]
ghidra:
    {{ nix_analysis }} ghidra

# Inspect an MCU image's vectors, literals, strings, and reachable code; defaults to the p45 application.
[group('mcu')]
mcu-inspect image=(repo_root / 'devices/xiaomi/fan_p45/ref/xiaomi.fan.p45_mcu_0007_b42a82d8.bin') load_address='3072':
    @{{ nix_analysis }} python {{ quote(repo_root / 'tools/ghidra/mcu.py') }} {{ quote(image) }} --load-address {{ quote(load_address) }}

# Check the BL602 image's startup under emulation, or probe its first unsupported operation; see --help.
[group('emulator')]
bl602 *args:
    @{{ nix_analysis }} python {{ quote(repo_root / 'tools/renode/manage.py') }} "$@"
