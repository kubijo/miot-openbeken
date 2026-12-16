# Decision log

- Reflash the BL602 in place with OpenBeken; the module stays soldered.
- OpenBeken supplies the BL602 build, channel API, web configuration and MQTT discovery. The MIoT driver, recovery fixes
  and fan discovery stay reviewable as separate upstream changes.
- Test against the unchanged stock MCU image, from both the host build and the BL602 executable. Extend the fixture only
  when a feature needs it.
- State comes from MCU notifications and readbacks, never from a success reply alone. Outgoing values are checked
  against the property schema.
- Onboarding: the fan owns network setup, not the updater. A captive portal has one page: scanned networks and a
  password. On submit the AP closes and the module tries the network with credentials in RAM; success saves them,
  failure reopens the AP with the reason. A configured module reopens it only on the paths in
  [losing the network](../openbeken/PROVISIONING.md#losing-the-network). AP and station never run together: on BL602 the
  AP then drops out of scans and the module stops transmitting. It is a generic OpenBeken feature behind an `ENABLE_`
  flag. MQTT setup is a later, separate step.
- The updater writes the p45 startup script with `miotAllowNetworkReset 1`. Handling `restore` keeps non-network
  settings; BLE onboarding and a full factory erase are out of scope.
- Build: the fan uses `make VARIANT=miotFan OpenBL602`, without metering, light, sensor, IR and emulation drivers. With
  the portal, the default build takes 814,000 of 819,200 bytes; the variant takes 675,008 and leaves 4 KB more free heap
  (93.5 KB).
- Naming: the startup preset sets the AP name and Home Assistant's name, maker and model with an unsaved `DeviceInfo`
  command. `FriendlyName` stays untouched: it is HA's identifier and the default hostname. Users rename in HA.
- Windows build check: Nix fetches the MSVC CRT and Windows SDK with xwin (x86 only). clang-cl and lld-link build
  OpenBeken's MSVC project, and its selftests run under Wine as in upstream CI.
- Integration tests use a throwaway Mosquitto and Home Assistant, never an existing installation.
