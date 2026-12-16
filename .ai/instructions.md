# Workspace layout

- Keep agent entry points as relative symlinks to shared instructions and skills under `.ai/`.
- Consolidate disposable caches under `.tmp/` using supported tool settings.
- Keep temporary content, such as pull request drafts, reminders and review trackers, in untracked files under `.tmp/`.
- Keep reusable automation tracked; reserve each tool directory's `.state/` for downloaded inputs and generated
  state/results.
- Preserve native CLI and IDE configuration discovery. Put explicitly loaded configuration modules under `config/`.
- Scope material by what it applies to: one device under `devices/<maker>/<device>/`, a manufacturer's devices under
  `devices/<maker>/`, a chip under `platforms/<chip>/`, and only device-independent material under `tools/`. Each scope
  keeps its reference data in its own `ref/`.

# Collaboration

- When reporting a completed milestone or commit, always suggest the next concrete step.
- Ask the user before starting long-running or CPU-heavy work, including emulator sessions, integration labs, and
  substantial builds. State the expected duration and resource use before asking.
- Run CPU-heavy checks at low scheduling priority, with explicit wall-clock limits and bounded concurrency.
- Shut down workspace emulators, probes, and lab services before making changes. Do not leave them running between work
  sessions unless the user explicitly requests it.
- Record durable preferences, findings, and decisions in this repository: here, or in the docs of the scope they apply
  to. Agent-local memory outside the repository is lost when the work moves to another machine or checkout.

# Bench work

- Give one bench action at a time and wait for its result. Wiring instructions are complete tables, including GND.
- Point at pads, test points, and connector pins with an ASCII top view showing orientation landmarks, such as the
  antenna or a pin-1 dot, and an arrow at the target. Use only ASCII and box-drawing characters in diagrams (`o`, `*`,
  `->`, `^`, `#1`); circled digits, arrows, and other symbols render at uneven widths. Prose positions like "two past
  pad 6" get misread.
- Ask for a measurement only when its result is unknown and would change the next step; skip checks that only reassert
  board labels, such as ground continuity on a labelled connector.
- Propose only parts already on the bench. A plain wire serves as a jumper.
- Passive captures use analyser digital inputs only, with outputs and power pins unconnected. Never connect a USB
  adapter's VCC or 5 V pin. Driving any board line is a deliberate, stated step, never a side effect.

# Tooling

- Script captures and measurements end to end, then inspect the saved results; don't rely on live GUI sessions with
  manually timed triggers. Every run writes human-viewable output beside its data, such as charts, and stores data in
  open formats that standard viewers read.
- Draw charts on a dark background.
- After converting data to a new format and verifying the result, delete the superseded files and any one-off conversion
  scripts.
- Combine steps that run quickly under one `just` target rather than separate recipes. When a recipe grows complex, move
  its logic into typed Python.
- Keep research tools that would help with another product or fan revision, grouped apart from daily workflows.

# Documentation

- Keep every Markdown table source line below 120 columns, including padding and separators. Shorten cells, split
  tables, or move detail into prose or lists when necessary.
- Do not duplicate recipe catalogs or help that `just` can list. Point readers to `just`, `just dev`, or the relevant
  tool module for command discovery; document workflow context and constraints instead.

# Python tooling

- Keep parent-owned Python fully annotated and passing Basedpyright in strict mode.
- Use tyro for command-line interfaces.
- Use Rich for terminal styling and tabular layouts.
- Use msgspec for JSON, YAML, and TOML parsing and serialization. Decode into explicit types and validate external data
  at the boundary.
- Manage Python dependencies with uv and uv2nix.
- Keep uv's writable project environment separate from Nix store environments.
- Put scripts in files; do not use heredoc scripts.
- Keep changes to parent tooling outside the contribution submodules.
