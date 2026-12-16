# WaveForms bench tools

Digilent Digital Discovery capture and SDK scripts. `just dev::bench` lists the recipes; they run in the `.#waveforms`
shell, which supplies the GUI, `libdwf` and the vendor Python module. Digilent's software is unfree and enabled
explicitly. USB access needs Adept udev rules and the `plugdev` group on the host; this workspace installs none.

1. Run the probe. It enumerates devices without opening one or driving pins. An empty list means the runtime works, not
   that USB access does.
2. Wire passive digital inputs only, following the fan's
   [capture setup](../../devices/xiaomi/fan_p45/hardware.md#passive-logic-analyser-capture). Vendor examples may enable
   outputs or supplies; read them before running.
3. Capture up to eight named inputs. Each run writes a new directory under ignored `private/captures/`:
   - `capture.vcd`: one wire per input at 4 MSa/s;
   - `report.json`: per-line statistics and lines decoded as 115200 8N1;
   - `overview.png`: the whole capture, labelling only lines that don't repeat, so one-off messages stand out.
4. Redraw a window or the overview with the chart recipe. The view recipe opens the VCD in PulseView, whose UART decoder
   reads it directly, even while a capture holds the analyser.
