*** Settings ***
Resource      p45.resource

Test Setup    Prepare MCU Peripherals


*** Test Cases ***
GPIO External Inputs Override Pullups Only While Configured As Inputs
    Execute Command                gpioB SetInput 12 false
    Execute Command                sysbus WriteDoubleWord 0x400B2008 0x3000
    ${value}=                      Execute Command    sysbus ReadDoubleWord 0x400B201C
    Should Be Equal As Integers    ${value}           0x2000
    Execute Command                gpioB SetInput 13 true
    Execute Command                sysbus WriteDoubleWord 0x400B2008 0
    ${value}=                      Execute Command    sysbus ReadDoubleWord 0x400B201C
    Should Be Equal As Integers    ${value}           0x2000
    Execute Command                sysbus WriteDoubleWord 0x400B2000 0x1000
    Execute Command                sysbus WriteDoubleWord 0x400B2020 0x1000
    ${value}=                      Execute Command    sysbus ReadDoubleWord 0x400B201C
    Should Be Equal As Integers    ${value}           0x3000
    Execute Command                gpioB ReleaseInput 13
    ${value}=                      Execute Command    sysbus ReadDoubleWord 0x400B201C
    Should Be Equal As Integers    ${value}           0x1000
    Execute Command                gpioB Reset
    ${value}=                      Execute Command    sysbus ReadDoubleWord 0x400B201C
    Should Be Equal As Integers    ${value}           0
    MCU Log Should Be Clean

UART Gates Receive And Preserves The First Byte On Overrun
    Write Char On Uart             X
    Deliver MCU UART Input
    ${status}=                     Execute Command
    ...                            sysbus ReadDoubleWord 0x40001010
    Should Be Equal As Integers    ${status}          0x180
    Execute Command                sysbus WriteDoubleWord 0x40001004 0x130
    Execute Command                sysbus WriteDoubleWord 0x4000100C 1
    Write Char On Uart             A
    Deliver MCU UART Input
    ${pending}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0xE000E200
    # Robocop reads the shift operator as two '<' comparisons.
    Should Be True  # robocop: off=not-enough-whitespace-around-operator
    ...                            int($pending, 0) & (1 << 25)
    Write Char On Uart             B
    Deliver MCU UART Input
    ${status}=                     Execute Command
    ...                            sysbus ReadDoubleWord 0x40001010
    Should Be Equal As Integers    ${status}          0x1A2
    ${first}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x40001000
    Should Be Equal As Integers    ${first}           0x41
    Execute Command                sysbus WriteDoubleWord 0x40001010 0x22
    ${cleared}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0x40001010
    Should Be Equal As Integers    ${cleared}         0x180
    MCU Log Should Be Clean

UART Prescalers And Word Length Affect Serial Data
    Execute Command                sysbus WriteDoubleWord 0x40088020 0
    Execute Command                sysbus WriteDoubleWord 0x40001024 200
    Execute Command                sysbus WriteDoubleWord 0x40041024 200
    Execute Command                sysbus WriteDoubleWord 0x40088038 0xE0000000
    ${baud0}=                      Execute Command         uart0 BaudRate
    Should Be Equal As Integers    ${baud0}                25000
    ${baud1}=                      Execute Command         uart1 BaudRate
    Should Be Equal As Integers    ${baud1}                12500
    Execute Command                sysbus WriteDoubleWord 0x40088020 1
    ${divided}=                    Execute Command         uart0 BaudRate
    Should Be Equal As Integers    ${divided}              12500
    Execute Command                sysbus WriteDoubleWord 0x40001004 0x30
    Execute Command                uart0 WriteChar 0xC1
    ${seven_bits}=                 Execute Command
    ...                            sysbus ReadDoubleWord 0x40001000
    Should Be Equal As Integers    ${seven_bits}           0x41
    MCU Log Should Be Clean

BFTM Interrupt Uses Virtual Time And Clears By Writing Zero
    Execute Command                sysbus WriteDoubleWord 0x40088020 0
    Execute Command                sysbus WriteDoubleWord 0x40088038 0x2000
    Execute Command                sysbus WriteDoubleWord 0x4007600C 50000
    Execute Command                sysbus WriteDoubleWord 0x40076000 5
    Execute Command                emulation RunFor "0.005"
    ${early}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x40076004
    Should Be Equal As Integers    ${early}              0
    Execute Command                emulation RunFor "0.006"
    ${pending}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0xE000E200
    Should Be True  # robocop: off=not-enough-whitespace-around-operator
    ...                            int($pending, 0) & (1 << 17)
    Execute Command                sysbus WriteDoubleWord 0x40076004 1
    ${kept}=                       Execute Command
    ...                            sysbus ReadDoubleWord 0x40076004
    Should Be Equal As Integers    ${kept}               1
    Execute Command                sysbus WriteDoubleWord 0x40076004 0
    ${cleared}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0x40076004
    Should Be Equal As Integers    ${cleared}            0
    Execute Command                sysbus WriteDoubleWord 0x40076000 1
    Execute Command                sysbus WriteDoubleWord 0x40076008 0
    Execute Command                sysbus WriteDoubleWord 0x40088020 1
    Execute Command                sysbus WriteDoubleWord 0x40076000 5
    Execute Command                emulation RunFor "0.011"
    ${divided_early}=              Execute Command
    ...                            sysbus ReadDoubleWord 0x40076004
    Should Be Equal As Integers    ${divided_early}      0
    Execute Command                emulation RunFor "0.010"
    ${divided_expired}=            Execute Command
    ...                            sysbus ReadDoubleWord 0x40076004
    Should Be Equal As Integers    ${divided_expired}    1
    MCU Log Should Be Clean

BFTM One Shot Clears The Counter And Can Restart
    Execute Command                sysbus WriteDoubleWord 0x40088020 0
    Execute Command                sysbus WriteDoubleWord 0x4007600C 200000
    Execute Command                sysbus WriteDoubleWord 0x40076000 7
    Execute Command                emulation RunFor "0.011"
    ${control}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0x40076000
    Should Be Equal As Integers    ${control}         3
    ${counter}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0x40076008
    Should Be Equal As Integers    ${counter}         0
    Execute Command                sysbus WriteDoubleWord 0x40076004 0
    Execute Command                sysbus WriteDoubleWord 0x40076000 7
    Execute Command                emulation RunFor "0.005"
    ${early}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x40076004
    Should Be Equal As Integers    ${early}           0
    Execute Command                emulation RunFor "0.006"
    ${expired}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0x40076004
    Should Be Equal As Integers    ${expired}         1
    MCU Log Should Be Clean

Watchdog Configuration Lock And Reload Key Control The Counter
    Execute Command                sysbus WriteDoubleWord 0x40068010 0
    Execute Command                sysbus WriteDoubleWord 0x40068004 1
    ${locked}=                     Execute Command
    ...                            sysbus ReadDoubleWord 0x40068004
    Should Be Equal As Integers    ${locked}           0xFFF
    Execute Command                sysbus WriteDoubleWord 0x40068010 0x35CA
    Execute Command                sysbus WriteDoubleWord 0x40068008 0xFFF
    Execute Command                sysbus WriteDoubleWord 0x40068004 0x100FF
    Execute Command                emulation RunFor "0.005"
    Execute Command                sysbus WriteDoubleWord 0x40068000 1
    Execute Command                emulation RunFor "0.004"
    ${expired}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0x4006800C
    Should Be Equal As Integers    ${expired}          1
    Execute Command                sysbus WriteDoubleWord 0x4006800C 1
    Execute Command                sysbus WriteDoubleWord 0x40068000 0x5FA00001
    ${cleared}=                    Execute Command
    ...                            sysbus ReadDoubleWord 0x4006800C
    Should Be Equal As Integers    ${cleared}          0
    Execute Command                emulation RunFor "0.005"
    Execute Command                sysbus WriteDoubleWord 0x40068000 0x5FA00001
    Execute Command                emulation RunFor "0.004"
    ${fed}=                        Execute Command
    ...                            sysbus ReadDoubleWord 0x4006800C
    Should Be Equal As Integers    ${fed}              0
    Execute Command                emulation RunFor "0.005"
    ${expired_again}=              Execute Command
    ...                            sysbus ReadDoubleWord 0x4006800C
    Should Be Equal As Integers    ${expired_again}    1
    MCU Log Should Be Clean

Unsupported Operations Remain Visible
    Execute Command       sysbus ReadDoubleWord 0x40001030
    Wait For Log Entry    Unhandled read from offset 0x30    timeout=0    level=Warning
    Execute Command       sysbus WriteDoubleWord 0x40080010 0x14
    Wait For Log Entry    Unsupported HT32 flash operation    timeout=0    level=Error
    Execute Command       sysbus WriteDoubleWord 0x40001004 0x330
    Wait For Log Entry    Unsupported HT32 UART format    timeout=0       level=Error
    Execute Command       sysbus WriteDoubleWord 0x40088004 0x802
    Wait For Log Entry    Unsupported HT32 system clock source    timeout=0    level=Error
    Execute Command       sysbus WriteDoubleWord 0x4007600C 0
    Wait For Log Entry    Unsupported HT32 zero timer compare    timeout=0    level=Error


*** Keywords ***
Prepare MCU Peripherals
    Prepare Stock MCU
    Execute Command      cpu IsHalted true

Deliver MCU UART Input
    Execute Command    emulation RunFor "0.000001"
