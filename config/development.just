import '../tools/just/prelude.just'

set working-directory := '..'

# Build OpenBeken firmware and select IDE context.
mod openbeken 'openbeken.just'
# Capture the fan board's UART lines and read or write module flash.
mod bench 'bench.just'
# Log in to the Xiaomi cloud and fetch firmware images.
mod cloud 'cloud.just'
# Run the isolated Home Assistant lab against the emulated stock MCU or the physical fan.
mod lab 'lab.just'
# Investigation tools for new products and fan revisions.
mod research 'research.just'

# Format parent-owned files.
format *args:
    {{ nix_dev }} repofmt {{ args }}

# Check formatting, lint, types, lockfiles, Python tests, and the Nix flake.
validate: lockcheck format-check lint (pytest '-q')
    nix flake check {{ quote(repo_root) }}

# Run the slow checks: host tests, emulator, and Home Assistant lab; --only selects steps.
test *args:
    @{{ nix_analysis }} python {{ quote(repo_root / 'tools/suite.py') }} "$@"

# Verify stock MCU behavior in bounded, resumable batches, or probe unsupported hardware; see --help.
mcu-check *args:
    @{{ nix_analysis }} python {{ quote(repo_root / 'devices/xiaomi/fan_p45/renode/mcu.py') }} "$@"

[private]
format-check:
    {{ nix_fresh }} repofmt --ci

[private]
lint *args:
    {{ nix_fresh }} repochk {{ args }}

[private]
pytest *args:
    {{ nix_fresh }} python -m pytest --rootdir {{ quote(repo_root) }} -c {{ quote(repo_root / 'pyproject.toml') }} {{ args }}

# Enter the development shell.
shell:
    nix develop {{ quote(repo_root) }}

# Enter the shell with firmware analysis and emulation tools.
analysis:
    nix develop {{ quote(repo_root + '#analysis') }}

# Refresh Nix flake inputs.
update:
    nix flake update --flake {{ quote(repo_root) }}

# Report upstream Nix inputs and direct locked Python releases without updating locks.
outdated *args:
    nix run {{ quote(repo_root + '#outdated') }} -- {{ args }}

[private]
lockcheck:
    {{ nix_fresh }} bash -c 'uv lock --check --offline --project "$1" --python "$UV_PYTHON"' -- {{ quote(repo_root) }}

# Fetch the public reference documents listed in each ref/sources.json, verified by SHA-256.
references:
    {{ nix_dev }} python {{ quote(repo_root / 'tools/references.py') }}

# Fetch reference documents, prepare build workspaces, build firmware, and generate compiler databases.
setup: references
    {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/manage.py') }} setup
    {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/manage.py') }} build-host normal
    {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/manage.py') }} build-bl602
    {{ nix_dev }} python {{ quote(repo_root / 'tools/openbeken/flash_vars.py') }}

# Show tool versions, source checkouts, and code navigation readiness.
doctor *args:
    @{{ nix_dev }} python {{ quote(repo_root / 'tools/doctor.py') }} "$@"
