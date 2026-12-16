{
  lib,
  stdenvNoCC,
  stdenv,
  fetchurl,
  autoPatchelfHook,
  makeWrapper,
  dotnetCorePackages,
  gtk3,
  libGL,
  libxkbcommon,
  fontconfig,
  freetype,
  zlib,
  libx11,
  libxrandr,
  libxcb,
  python,
}:
stdenvNoCC.mkDerivation rec {
  pname = "renode";
  version = "1.17.1";

  src = fetchurl {
    url = "https://github.com/renode/renode/releases/download/v${version}/renode-${version}.linux.tar.gz";
    hash = "sha256-1H2y296o8cR81qK2z+CMGZOdVCn62aeTnocoA4eGe74=";
  };
  nativeBuildInputs = [
    autoPatchelfHook
    makeWrapper
  ];
  buildInputs = [
    stdenv.cc.cc.lib
    gtk3
    libGL
    libxkbcommon
    fontconfig
    freetype
    zlib
    libx11
    libxrandr
    libxcb
  ];
  dontBuild = true;
  dontStrip = true;
  installPhase = ''
    runHook preInstall
    mkdir -p "$out/lib/renode" "$out/bin"
    cp -r . "$out/lib/renode/"
    makeWrapper ${dotnetCorePackages.runtime_10_0}/bin/dotnet "$out/bin/renode" \
      --add-flags "$out/lib/renode/bin/Renode.dll"
    makeWrapper ${python}/bin/python3 "$out/bin/renode-test" \
      --prefix PATH : ${lib.makeBinPath [ dotnetCorePackages.runtime_10_0 ]} \
      --add-flags "-u $out/lib/renode/tests/run_tests.py" \
      --add-flags "--robot-framework-remote-server-full-directory $out/lib/renode/bin" \
      --add-flags "--css-file $out/lib/renode/tests/robot.css" \
      --add-flags "--exclude exclude_linux --exclude exclude_host_i386 --skip skip_linux"
    runHook postInstall
  '';
  meta = {
    description = "Official Renode release with its Robot test runner";
    homepage = "https://renode.io";
    license = lib.licenses.mit;
    platforms = [ "x86_64-linux" ];
    mainProgram = "renode";
  };
}
