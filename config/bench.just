import '../tools/just/prelude.just'

set working-directory := '..'

nix_waveforms := 'nix develop ' + quote(repo_root + '#waveforms') + ' --command'

# libdwf opens device configurations under /usr/share/digilent;
# the package's shim redirects those reads to the Nix store.
sdk_python := '''bash -c 'LD_PRELOAD="${DWF_LIBRARY%/*}/rewrite-usr.so" exec python "$@"' python'''

# The flash tool writes backups to ./backups, so it runs from an ignored directory.
flash_dir := repo_root / 'private/flash'

# Record the fan board's UART lines without driving any pin.
capture *args:
    @{{ nix_waveforms }} env PYTHONPATH={{ quote(repo_root / 'tools') }} {{ sdk_python }} {{ quote(repo_root / 'tools/waveforms/capture.py') }} "$@"

# Log the module console through a USB-UART adapter, optionally typing commands and scanning Wi-Fi.
console *args:
    @{{ nix_dev }} python {{ quote(repo_root / 'tools/waveforms/console.py') }} "$@"

# Draw a time window of a saved capture as a timing chart.
chart *args:
    @{{ nix_waveforms }} env PYTHONPATH={{ quote(repo_root / 'tools') }} python {{ quote(repo_root / 'tools/waveforms/chart.py') }} "$@"

# Open a saved capture in PulseView, which decodes UART on demand.
view capture:
    @{{ nix_waveforms }} pulseview --dont-scan -I vcd -i {{ quote(capture / 'capture.vcd') }}

# Read, write, or verify module flash with OpenBeken's flash tool, from private/flash.
flasher *args:
    @mkdir -p -m 700 {{ quote(flash_dir) }}
    @cd {{ quote(flash_dir) }} && {{ nix_dev }} bk7231-flasher "$@"

# Print a BL602 flash dump's partition table and populated regions.
flashmap *args:
    @{{ nix_dev }} python {{ quote(repo_root / 'platforms/bl602/flashmap.py') }} "$@"

# Launch the WaveForms desktop application.
[group('analyser')]
open *args:
    @{{ nix_waveforms }} env QT_QPA_PLATFORM=xcb waveforms "$@"

# Report the WaveForms SDK version and enumerate devices without opening them.
[group('analyser')]
probe *args:
    @{{ nix_waveforms }} python {{ quote(repo_root / 'tools/waveforms/manage.py') }} "$@"

# Run a Python script with libdwf and the vendor SDK modules available.
[group('analyser')]
script script_path *args:
    @{{ nix_waveforms }} {{ sdk_python }} "$@"

# Enter the dedicated WaveForms GUI and SDK environment.
[group('analyser')]
shell:
    nix develop {{ quote(repo_root + '#waveforms') }}
