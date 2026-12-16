{
  self,
  nixpkgs,
  nixpkgs-tools,
  nix-tools,
  waveforms,
  uv2nix,
  pyproject-nix,
  pyproject-build-systems,
}:
let
  inherit (builtins) filter hasAttr;
  system = "x86_64-linux";
  pkgs = import nixpkgs {
    inherit system;
    config = { };
    overlays = [ ];
  };
  inherit (pkgs) lib;
  toolPkgs = nix-tools.lib.toolPkgsFor system;
  # The Windows build check accepts Microsoft's license terms;
  # see devices/xiaomi/openbeken/README.md.
  msvcPkgs = import nixpkgs {
    inherit system;
    config = {
      microsoftVisualStudioLicenseAccepted = true;
      allowUnfreePredicate =
        package:
        builtins.elem (lib.getName package) [
          "xwin-fetch-msvc"
          "win-sdk"
        ];
    };
  };
  msvcSdkSource = "${nixpkgs}/pkgs/os-specific/windows/msvcSdk";
  # OpenBeken's MSVC project builds Win32, so the pinned
  # x86 libraries replace the host's x86_64 ones.
  msvcSdk = msvcPkgs.windows.sdk.overrideAttrs {
    src = msvcPkgs.callPackage "${msvcSdkSource}/fetchWinSdk.nix" { } {
      manifest = "${msvcSdkSource}/manifest.json";
      arch = "x86";
      hash = (lib.importJSON "${msvcSdkSource}/hashes.json").x86;
    };
  };
  # Upstream's MSVC CI links against the prebuilt
  # simulator libraries in this repository.
  obkSimulator = pkgs.fetchFromGitHub {
    owner = "openshwprojects";
    repo = "obkSimulator";
    rev = "19577bf9c8e491a65b5907446a522293732e3892";
    hash = "sha256-BlS/4UXKCC7WoA9FQMMJPb24tBIm2f01Bb52le4vJcU=";
  };
  # OpenBeken's BL602_ALT target builds from its bouffalo_sdk
  # submodule with Bouffalo's xuantie toolchain.
  bouffaloSdk = pkgs.fetchFromGitHub {
    owner = "bouffalolab";
    repo = "bouffalo_sdk";
    rev = "1cd1fd514df7ed0dfc1221be871f5aae03f31bbc";
    hash = "sha256-RKOUNeDTIesq9u7kFBzghAcZNLMOo6d0KmkQh7ThQps=";
  };
  # Upstream's Makefile fetches it from the "default"
  # release, which returned 404 on 2026-12-14.
  #
  # Its binaries expect a conventional loader,
  # so they run inside firmware-env.
  xuantieToolchain =
    pkgs.runCommand "xuantie-gcc-riscv-2.6.1"
      {
        src = pkgs.fetchurl {
          url = "https://github.com/bouffalolab/toolchain/releases/download/compact-old/xuantie-gcc-riscv-v2.6.1-linux-x86_64.tar.xz";
          hash = "sha256-g4F718q2k/wkm7mIad5eR1we3ld/ShiIaf7ZbI27jho=";
        };
      }
      ''
        mkdir "$out"
        tar xJf "$src" -C "$out" --strip-components=1
      '';
  playwrightBrowsers = toolPkgs.playwright-driver.browsers-chromium;
  # The upstream package installs libraries
  # but drops Adept's required USB firmware data.
  adeptRuntime = waveforms.packages.${system}.adept2-runtime.overrideAttrs (old: {
    postInstall = (old.postInstall or "") + ''
      mkdir -p "$out/share"
      cp -a usr/share/digilent "$out/share/"
      cp etc/digilent-adept.conf "$out/etc/digilent-adept.conf"
      substituteInPlace "$out/etc/digilent-adept.conf" \
        --replace-fail /usr/share/digilent "$out/share/digilent"
    '';
  });
  waveformsPackage =
    (waveforms.packages.${system}.waveforms.override {
      adept2-runtime = adeptRuntime;
    }).overrideAttrs
      (old: {
        preFixup = (old.preFixup or "") + ''
          qtWrapperArgs+=(--prefix LD_LIBRARY_PATH : ${lib.makeLibraryPath [ pkgs.pipewire ]})
          qtWrapperArgs+=(--set GTK_MODULES "")
          qtWrapperArgs+=(--prefix GTK_PATH : ${
            lib.makeSearchPath "lib/gtk-3.0" [
              pkgs.libcanberra-gtk3
            ]
          })
        '';
      });

  pythonEnvironment =
    {
      name,
      root,
      python,
    }:
    let
      workspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = root; };
      pythonSet = (pkgs.callPackage pyproject-nix.build.packages { inherit python; }).overrideScope (
        lib.composeManyExtensions [
          pyproject-build-systems.overlays.wheel
          (workspace.mkPyprojectOverlay { sourcePreference = "wheel"; })
          (
            final: prev:
            lib.genAttrs
              (filter (name: hasAttr name prev) [
                "fdt"
                "paho-mqtt"
                "pyyaml"
              ])
              (
                name:
                prev.${name}.overrideAttrs (old: {
                  nativeBuildInputs =
                    (old.nativeBuildInputs or [ ])
                    ++ final.resolveBuildSystem {
                      setuptools = [ ];
                      wheel = [ ];
                    }
                    ++ lib.optionals (name == "pyyaml") (final.resolveBuildSystem { cython = [ ]; });
                  buildInputs = (old.buildInputs or [ ]) ++ lib.optionals (name == "pyyaml") [ pkgs.libyaml ];
                })
              )
          )
        ]
      );
    in
    pythonSet.mkVirtualEnv name workspace.deps.default;

  developmentPython = pythonEnvironment {
    name = "xiaomi-fans-development";
    root = ../.;
    python = pkgs.python315;
  };
  renode = pkgs.callPackage ../tools/renode/package.nix { python = developmentPython; };
  bk7231Flasher = pkgs.callPackage ../tools/bk7231-flasher/package.nix { };

  # The vendor compiler expects a conventional Linux filesystem and loader.
  firmwareEnvironment = pkgs.buildFHSEnv {
    name = "firmware-env";
    targetPkgs = p: [
      p.bash
      p.coreutils
      p.findutils
      p.gnused
      p.gnugrep
      p.gawk
      p.diffutils
      p.git
      p.gnumake
      p.gcc13
      p.which
      p.file
      p.bear
      p.rsync
      p.cmake
      p.ninja
      p.zlib
      p.ncurses
      p.expat
      p.gmp
      p.mpfr
      p.libmpc
      p.libusb1
      p.libnsl
      developmentPython
    ];
    multiArch = false;
    runScript = "bash";
  };

  # Files without a language formatter, fixed and checked
  # against the default EditorConfig policy.
  #
  # Formatter includes are root-relative paths and lint
  # includes are basenames; these read the same in both.
  whitespaceFiles = [
    ".gitattributes"
    ".gitignore"
    ".gitmodules"
    "LICENSE"
    "*.repl"
    "*.ini"
    "*.bat"
    "*.suppressions"
  ];

  project = nix-tools.lib.configure {
    inherit system;
    src = self;
    exclude = [
      "repos/**"
      "**/.state/**"
      ".tmp/**"
      ".venv/**"
      "private/**"
      "compile_commands.json"
      "**/measurements/**/*.png"
    ];
    unexclude = [
      ".ai/**"
      ".gitattributes"
      ".gitignore"
      "**/.gitignore"
      ".gitmodules"
      ".clangd"
    ];
    format = {
      python.configFile = ../pyproject.toml;
      yaml.includes = [
        "*.yaml"
        "*.yml"
        ".clangd"
      ];
      ignoreFile.patterns = [ "**/.gitignore" ];
      whitespace.includes = whitespaceFiles ++ [
        "**/.gitkeep"
        "**/.gitignore"
        "devices/xiaomi/fan_p45/home-assistant/mosquitto.conf"
      ];
      extraFormatters = {
        clang-format = {
          command = lib.getExe' toolPkgs.llvmPackages.clang-unwrapped "clang-format";
          options = [ "-i" ];
          includes = [
            "*.c"
            "*.cpp"
            "*.h"
            "*.hpp"
            "*.java"
          ];
          cacheInputs = [ ];
        };
        clang-format-csharp = {
          command = lib.getExe' toolPkgs.llvmPackages.clang-unwrapped "clang-format";
          options = [
            "-i"
            "--style={BasedOnStyle: Microsoft, NamespaceIndentation: All, ColumnLimit: 100}"
          ];
          includes = [ "*.cs" ];
          cacheInputs = [ ];
        };
        robocop = {
          command = lib.getExe' developmentPython "robocop";
          options = [ "format" ];
          includes = [
            "*.robot"
            "*.resource"
          ];
          cacheInputs = [ ../pyproject.toml ];
        };
      };
    };
    lint = {
      python.configFile = ../pyproject.toml;
      basedpyright.projects.development = {
        configFile = "pyproject.toml";
        python = developmentPython;
        reporter = "rich";
      };
      # Scripts put tools/ on sys.path,
      # and the fan's lab directories also import their own siblings.
      deptry.projects.development.sourceRoots = [
        "tools"
        "platforms"
        "devices"
        "devices/xiaomi/fan_p45/home-assistant"
        "devices/xiaomi/fan_p45/playwright"
      ];
      whitespace.includes = whitespaceFiles ++ [
        ".gitkeep"
        "mosquitto.conf"
      ];
      yaml.includes = [
        "*.yaml"
        "*.yml"
        ".clangd"
      ];
      extraCheckers.taplo = {
        command = lib.getExe toolPkgs.taplo;
        options = [ "check" ];
        includes = [ "*.toml" ];
        batch = true;
      };
      # Parses the root justfile with every module and import,
      # so a missing variable or recipe fails here.
      extraProjectCheckers.just = {
        command = lib.getExe nixpkgs-tools.legacyPackages.${system}.just;
        options = [
          "--justfile"
          "justfile"
          "--summary"
        ];
      };
      # Submodule checkouts are excluded from the flake source,
      # so the sandboxed check can't resolve links into them.
      links.ignoreLinks = [ "/repos/" ];
      extraCheckers.robocop = {
        command = lib.getExe' developmentPython "robocop";
        options = [ "check" ];
        includes = [
          "*.robot"
          "*.resource"
        ];
        batch = true;
      };
    };
    coverage = {
      required = [
        "format"
        "lint"
      ];
      checkerKinds = {
        robocop = "semantic";
        taplo = "syntax";
      };
      projectChecks = {
        "lint:basedpyright-development" = {
          includes = [ "*.py" ];
          kind = "semantic";
          description = "Strict basedpyright over parent-owned Python";
        };
        "lint:deptry-development" = {
          includes = [ "*.py" ];
          kind = "semantic";
          description = "Parent-owned imports match the declared dependencies";
        };
        "lint:just" = {
          includes = [
            "justfile"
            "*.just"
          ];
          kind = "semantic";
          description = "just parses the root justfile with every module and import";
        };
      };
      exceptions = [
        {
          includes = [
            "AGENTS.md"
            "CLAUDE.md"
            ".agents/skills"
            ".claude/skills"
          ];
          reason = "Relative symlinks into .ai/, which is checked";
        }
        {
          includes = [
            "flake.lock"
            "uv.lock"
          ];
          reason = "Generated locks; Nix reads flake.lock and validate checks every uv lock";
        }
        {
          includes = [ "**/measurements/**/*.png" ];
          reason = "Measurement charts";
        }
        {
          includes = [ "**/ref/firmware.json" ];
          stages = [ "lint" ];
          reason = "Reference data; its formatter parses it, and no rules apply";
        }
        {
          includes = [
            "*.c"
            "*.h"
            "*.cs"
            "*.java"
          ];
          stages = [ "lint" ];
          reason = "Compiled by the host build, Renode or Ghidra when their tools run; no standalone linter";
        }
        {
          includes = [
            "*.repl"
            "*.bat"
            "*.suppressions"
          ];
          stages = [ "lint" ];
          reason = "Renode platforms, OpenBeken scripts and sanitizer suppressions, read only by their loaders";
        }
        {
          includes = [
            ".gitkeep"
            ".gitattributes"
            ".gitignore"
            ".gitmodules"
            "LICENSE"
            "*.ini"
            "mosquitto.conf"
          ];
          stages = [ "lint" ];
          reason = "Plain configuration and text without a syntax checker; whitespace lint applies";
        }
      ];
    };
    outdated = {
      concurrency = 2;
      timeout = 45;
      # Native UV inventories copy entire roots, including our downloaded lab state.
      # Check direct locked releases without copying those trees or following state symlinks.
      releases = lib.foldl' (acc: entries: acc // entries) { } (
        lib.mapAttrsToList
          (
            projectName: root:
            let
              manifest = builtins.fromTOML (builtins.readFile (root + "/pyproject.toml"));
              lock = builtins.fromTOML (builtins.readFile (root + "/uv.lock"));
            in
            builtins.listToAttrs (
              map (
                dependency:
                let
                  name = builtins.head (builtins.match "^([A-Za-z0-9_-]+).*" dependency);
                  package = lib.findFirst (package: package.name == name) null lock.package;
                in
                lib.nameValuePair "${projectName}-${name}" {
                  provider = "pypi";
                  project = name;
                  inherit (package) version;
                }
              ) manifest.project.dependencies
            )
          )
          {
            development = ../.;
          }
      );
    };
  };

  outdated = toolPkgs.writeShellApplication {
    name = "repo-outdated";
    runtimeInputs = [ toolPkgs.coreutils ];
    text = ''
      root="$PWD"
      while [ ! -f "$root/flake.nix" ]; do
        if [ "$root" = / ]; then
          echo "Run outdated from the xiaomi-fans workspace." >&2
          exit 2
        fi
        root="$(dirname "$root")"
      done
      mkdir -p "$root/.tmp"
      snapshot="$(mktemp -d "$root/.tmp/outdated.XXXXXXXX")"
      trap 'rm -rf "$snapshot"' EXIT
      cp "$root/flake.nix" "$root/flake.lock" "$snapshot/"
      ${project.apps.outdated.program} --root "$snapshot" "$@"
    '';
  };

  shell =
    analysis:
    (pkgs.mkShell.override { stdenv = pkgs.gcc13Stdenv; }) {
      packages =
        (filter (package: lib.getName package != "repo-outdated") project.packages)
        ++ [
          outdated
          developmentPython
          bk7231Flasher
          firmwareEnvironment
          pkgs.uv
          nixpkgs-tools.legacyPackages.${system}.just
          pkgs.git
          pkgs.gh
          pkgs.ripgrep
          pkgs.rsync
          pkgs.gnumake
          pkgs.cmake
          pkgs.ninja
          pkgs.pkg-config
          pkgs.bear
          # Compilation databases carry their target's system headers.
          # The clang-tools wrapper would inject
          # the host's glibc into cross builds.
          pkgs.llvmPackages.clang-unwrapped
          pkgs.llvmPackages.lld
          pkgs.nixd
          pkgs.nil
          pkgs.basedpyright
          pkgs.pyright
          pkgs.ruff
          pkgs.bash-language-server
          pkgs.yaml-language-server
          pkgs.vscode-langservers-extracted
          pkgs.marksman
          pkgs.taplo
          pkgs.docker-client
          pkgs.docker-compose
          pkgs.mosquitto
          pkgs.file
          pkgs.binutils
          pkgs.unzip
          pkgs.xz
          pkgs.nix-direnv
        ]
        ++ lib.optionals analysis [
          pkgs.ghidra
          pkgs.sigrok-cli
          renode
          playwrightBrowsers
          pkgs.coreutils
          pkgs.util-linux
        ];
      buildInputs = [ pkgs.libnsl ];
      UV_PYTHON_DOWNLOADS = "never";
      UV_PYTHON = "${pkgs.python315}/bin/python";
      GHIDRA_INSTALL_DIR = lib.optionalString analysis "${pkgs.ghidra}/lib/ghidra";
      PLAYWRIGHT_NODEJS_PATH = lib.getExe pkgs.nodejs_24;
      PLAYWRIGHT_BROWSERS_PATH = lib.optionalString analysis "${playwrightBrowsers}";
      PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = "1";
      shellHook = ''
        xiaomi_workspace_root="$PWD"
        while [ ! -f "$xiaomi_workspace_root/config/development.just" ]; do
          if [ "$xiaomi_workspace_root" = / ]; then
            echo "Enter the shell from the xiaomi-fans workspace." >&2
            return 1
          fi
          xiaomi_workspace_root="$(dirname "$xiaomi_workspace_root")"
        done
        export XIAOMI_FANS_ROOT="$xiaomi_workspace_root"
        export UV_CACHE_DIR="$xiaomi_workspace_root/.tmp/cache/uv"
        export UV_PROJECT_ENVIRONMENT="$xiaomi_workspace_root/.tmp/venvs/uv"
        export PYTHONPYCACHEPREFIX="$xiaomi_workspace_root/.tmp/cache/python"
        export RUFF_CACHE_DIR="$xiaomi_workspace_root/.tmp/cache/ruff"
        mkdir -p "$xiaomi_workspace_root/.tmp/venvs"
        ln -sfn ${developmentPython} "$xiaomi_workspace_root/.tmp/venvs/development"
        unset xiaomi_workspace_root
      '';
    };
in
{
  formatter.${system} = project.formatter;
  checks.${system} = project.checks;
  apps.${system} = project.apps // {
    outdated = {
      type = "app";
      program = lib.getExe outdated;
    };
  };
  packages.${system} = {
    waveforms = waveformsPackage;
    repo-outdated = outdated;
    inherit renode;
    bk7231-flasher = bk7231Flasher;
    playwright-browsers = playwrightBrowsers;
    inherit (pkgs) nix-direnv;
    python = pkgs.python315;
    development-python = developmentPython;
    msvc-sdk = msvcSdk;
    obk-simulator = obkSimulator;
    # WoW64 mode runs OpenBeken's 32-bit
    # simulator without 32-bit host libraries.
    wine = pkgs.wineWow64Packages.stable;
    bouffalo-sdk = bouffaloSdk;
    xuantie-toolchain = xuantieToolchain;
  };
  devShells.${system} = {
    default = shell false;
    analysis = shell true;
    waveforms = pkgs.mkShell {
      packages = [
        waveformsPackage
        developmentPython
        pkgs.pulseview
      ];
      DWF_LIBRARY = "${waveformsPackage}/lib/libdwf.so";
      WAVEFORMS_SDK = "${waveformsPackage}/share/digilent/waveforms";
      DIGILENT_ADEPT_CONF = "${adeptRuntime}/etc/digilent-adept.conf";
      LD_LIBRARY_PATH = lib.makeLibraryPath [
        waveformsPackage
        adeptRuntime
      ];
      PYTHONPATH = "${waveformsPackage}/share/digilent/waveforms/samples/py";
      UV_PYTHON_DOWNLOADS = "never";
    };
  };
}
