{
  lib,
  stdenvNoCC,
  fetchurl,
  unzip,
  makeWrapper,
  mono,
}:
stdenvNoCC.mkDerivation rec {
  pname = "bk7231-flasher";
  version = "527";

  src = fetchurl {
    url = "https://github.com/openshwprojects/BK7231GUIFlashTool/releases/download/v${version}/BK7231GUIFlashTool-build-${version}.zip";
    hash = "sha256:d8dff0a7c1b2db2b5d8d22931919a7442a7cb81b6fd7e3fb8d7956a3bcb758bd";
  };
  nativeBuildInputs = [
    unzip
    makeWrapper
  ];
  unpackPhase = ''
    unzip -q "$src" -d source
  '';
  installPhase = ''
    mkdir -p "$out/share/${pname}" "$out/bin"
    cp -r source/. "$out/share/${pname}/"
    exe="$(find "$out/share/${pname}" -name BK7231Flasher.exe -print -quit)"
    test -n "$exe"
    makeWrapper ${lib.getExe mono} "$out/bin/${pname}" --add-flags "$exe"
  '';

  meta = {
    description = "OpenBeken's flash tool, including BL602 backup and restore";
    homepage = "https://github.com/openshwprojects/BK7231GUIFlashTool";
    mainProgram = pname;
  };
}
