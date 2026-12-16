# Settings are module-local: import this in every justfile and module.
# Each module also sets working-directory to the repository root, so path arguments resolve there.
# The setting takes only a literal, relative to the module rather than to this file.
set positional-arguments
set shell := ['bash', '-euo', 'pipefail', '-c']

# List recipes recursively from the importing module.
[default]
[private]
default:
    @just --justfile {{ quote(module_file()) }} --list --list-submodules

repo_root := source_directory() / '../..'
nix_dev := if env('IN_NIX_SHELL', '') == '' { 'nix develop ' + quote(repo_root) + ' --command' } else { '' }
# Validation enters the current shell even from inside an older one.
# A shell entered before a check was added runs a repochk that silently skips it.
nix_fresh := 'nix develop ' + quote(repo_root) + ' --command'
nix_analysis := 'nix develop ' + quote(repo_root + '#analysis') + ' --command'
export NIX_CONFIG := env('NIX_CONFIG', '') + "\nwarn-dirty = false"
export UV_PYTHON_DOWNLOADS := 'never'
