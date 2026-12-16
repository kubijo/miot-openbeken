# Holtek HT32

`renode/HT32.cs` models the HT32F5xxxx peripherals the stock Xiaomi fan MCU image uses: clock, flash controller, AFIO,
GPIO, PWM configuration, basic timers, UART, and watchdog. Each device supplies its own platform description and any
board-level peers; the [stock MCU fixture](../../devices/xiaomi/fan_p45/renode/README.md) records what the models cover.
