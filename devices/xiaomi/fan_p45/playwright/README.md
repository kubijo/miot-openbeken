# Browser verification

`just dev::test --only latency` starts a disposable [HA lab](../home-assistant/README.md#verification-boundary) and
Chromium, logs into the real dashboard, and times how fast the fan tile follows service commands, simulated power-button
presses and timer expiry. Every sample needs fresh MCU confirmation and a live MQTT message.

`latency.json` keeps each sample's UART exchange, MQTT message and timestamps. Times start at the command or button
release; the timer row starts at the notification. Browser times are upper bounds that include Playwright's polling.
They describe the paced emulator, not hardware latency.

Screenshots, logs and `trace.zip` stay in `.state/<run>/`; open the trace in Playwright's Trace Viewer. The Playwright
Python client and Chromium are pinned separately, so update them together and check that their Chromium revisions match.
