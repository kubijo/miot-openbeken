# Xiaomi cloud firmware

`just dev::cloud` logs in to Xiaomi's cloud, looks up a model's firmware metadata and saves verified images into the
device's `ref/`, with provenance in its `firmware.json` catalog. The fan's MCU application, the peer for every emulator
test, comes from here.

## Use

Run `just dev::cloud api login`, then `just dev::cloud api lookup`, then `just dev::cloud fetch`. Prompts are hidden.
The session, a pending email-verification challenge and the saved metadata stay in ignored `private/xiaomi/`; a
challenge needs its emailed code before lookup continues.

The login, email verification and request signing follow
[Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor).

An image is kept only if it matches the metadata's MD5. The catalog adds its SHA-256, size, version and the regions that
offered it, and drops the URL's expiring query. Identical images are reused.

## Findings

- Metadata comes from the signed, RC4-encrypted `/app/home/latest_version` call, keyed by model. Its reply carries
  module and MCU versions, URLs and MD5s. Bluetooth firmware uses a separate, device-based interface in Xiaomi's
  [SDK reference](https://miecosystem.github.io/miot-plugin-sdk/module-miot_service_smarthome.html).
- Lookups need a login: anonymous requests return `auth error`, and an API code of zero alone doesn't mean success.
- Germany, Singapore, the US and Russia served identical MCU bytes; the China host rejected the session.
- No lookup returned a BL602 module image. The module image only comes from reading the module's own flash, a
  [hardware gate](../fan_p45/README.md#hardware-gates); an MCU OTA image can't stand in for it.
- The CDN answers 403 to a stored URL without its signature, so downloading again needs a fresh lookup.
- A [public catalog](https://vacuum.mindsolo.net/en/models/xiaomi.fan.p45) lists older and alpha MCU releases without
  usable download links; they haven't been collected.
