{
  description = "Xiaomi fan firmware development and bench tools";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    nixpkgs-tools.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    nix-tools = {
      url = "github:kubijo/nix-tools";
      inputs.nixpkgs-pinned.follows = "nixpkgs-tools";
    };
    waveforms = {
      url = "github:liff/waveforms-flake";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Share Python build-library versions with nix-tools.
    uv2nix.follows = "nix-tools/uv2nix";
    pyproject-nix.follows = "nix-tools/pyproject-nix";
    pyproject-build-systems.follows = "nix-tools/pyproject-build-systems";
  };

  outputs = inputs: import ./config/development.nix inputs;
}
