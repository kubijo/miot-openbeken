# OpenBeken MIoT driver

The driver is developed in `repos/OpenBK7231T_App` on `pr/miot-fan`. Its
[usage guide](../../../repos/OpenBK7231T_App/docs/MIoT.md) covers mappings, commands and the `miotFan` Home Assistant
binding. Build a flash image with `just dev::openbeken::image`; run the host and bridge checks with `just dev::test`.
`just dev::openbeken::manage test-msvc` builds the Windows project and runs its selftests under Wine, as upstream CI
does. It fetches Microsoft's MSVC CRT and Windows SDK, so running it means accepting Microsoft's license terms for them.

## Behaviour

- One property request is outstanding at a time. A write result is only an acknowledgement: a separate read sets the
  channel, and the next MCU poll closes a request the MCU ignored. A timeout schedules a read and never replays the
  write.
- Notifications change channels only when the whole configured payload is valid.
- An MCU identification announcement, meaning the MCU restarted, drops queued writes and schedules fresh reads.
- Consecutive unsent speed writes collapse to the latest value; other writes keep their order around them.
- Published state, including the retained JSON snapshot, is MCU-confirmed only.
- `net` replies follow setup AP, station Wi-Fi and MQTT state; see
  [network-state signaling](PROVISIONING.md#network-state-signaling).
- MCU `restore` requests are refused unless `miotAllowNetworkReset 1` is set; see
  [network reset](PROVISIONING.md#network-reset).
- Only boolean and integer properties are supported.

## Verification

The native host build and the production BL602 image both run the driver against the unchanged stock MCU image in
Renode: the [stock MCU fixture](../fan_p45/renode/README.md) and the
[production fixture](../../../tools/renode/README.md). Neither models wiring, UART timing, motors or radio. Results on
the fan are in its [software reference](../fan_p45/software.md).

## Generated fault campaigns

`just dev::openbeken fault check` drives the native peer with seeded faulty traffic and checks that channels change only
on confirmed state; `just dev::openbeken fault replay <case>` reruns a saved failure from `.state/faults/`. The
synthetic peer tests the driver's handling, not stock MCU behaviour.

The wire format has no transaction ID, so a late reply can't be told from a newer request for the same property. The
campaigns therefore send late replies only before the next request starts.

## Known upstream limitations

- The UndefinedBehaviorSanitizer host tests stop at upstream invalid shifts: 32-bit `int` masks indexed by channel
  numbers up to 63. The branch fixes the Home Assistant discovery flags in its own commit; the web page's hidden-channel
  mask in `src/httpserver/http_fns.c` and similar masks remain.
- The host editor context reports upstream semaphore declaration issues in the Tuya driver.
