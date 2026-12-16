*** Keywords ***
Prepare Application
    Create Log Tester    2
    Execute Command      include "${CURDIR}/../../platforms/bl602/renode/BL602.cs"
    Execute Command      mach create "bl602-startup"
    Execute Command
    ...                  machine LoadPlatformDescription "${CURDIR}/../../platforms/bl602/renode/bl602.repl"
    Execute Command      flashController LoadImage "${FLASH}"
    Execute Command      sysbus LoadBinary "${ROM}" 0x21000000
    # Symbols aid diagnostics; all instructions and initial data come from FLASH.
    Execute Command      sysbus LoadSymbolsFrom "${ELF}" true
    Execute Command      interruptController ObserveScheduler
    Execute Command      cpu PC 0x23000000
