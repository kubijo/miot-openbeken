import '../tools/just/prelude.just'

set working-directory := '..'

# Prepare, build, test, and select IDE context for OpenBeken; see --help.
manage *args:
    {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/manage.py') }} "$@"

# Build the BL602 firmware and a 4 MiB p45 flash image at a .bin destination, appending any further scripts.
image destination=(repo_root / 'private/flash/openbeken-p45.bin') *scripts:
    {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/manage.py') }} build-bl602
    shift; {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/manage.py') }} image --destination {{ quote(destination) }} {{ quote(repo_root / 'repos/OpenBK7231T_App/docs/autoexecs/Xiaomi-Smart-Tower-Fan-2-p45.bat') }} {{ quote(repo_root / 'devices/xiaomi/fan_p45/startup.bat') }} "$@"

# Check or replay fault scenarios against the native peer build; see --help.
fault *args:
    {{ nix_dev }} python {{ quote(repo_root / 'devices/xiaomi/openbeken/fault_check.py') }} "$@"

# Check that a flashed module answers HTTP requests whole; see --help.
device *args:
    {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/device_check.py') }} "$@"
