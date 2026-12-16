*** Settings ***
Resource      startup.resource

Test Setup    Prepare Application


*** Test Cases ***
Production Startup Reaches Radio Initialization After ADC DMA Setup
    Wait For Log Entry
    ...                            Firmware entry: rfc_init
    ...                            pauseEmulation=true
    ...                            keep=true
    ${source}=                     Execute Command         sysbus ReadDoubleWord 0x4000C100
    Should Be Equal As Integers    ${source}               0x40002004
    ${control}=                    Execute Command         sysbus ReadDoubleWord 0x4000C110
    Should Be True                 int($control, 0) & 1
    ${adc}=                        Execute Command         sysbus ReadDoubleWord 0x4000F90C
    Should Be Equal As Integers    ${{int($adc, 0) & 3}}    3
    # Freeze before the first RF access; this is not application/driver execution.
    Should Not Be In Log
    ...                            .*
    ...                            treatAsRegex=true
    ...                            timeout=0
    ...                            level=Warning
    Should Not Be In Log
    ...                            .*
    ...                            treatAsRegex=true
    ...                            timeout=0
    ...                            level=Error

Production Startup Returns From Radio Initialization
    Wait For Log Entry
    ...                     Firmware return: rfc_init
    ...                     pauseEmulation=true
    ...                     keep=true
    FOR    ${calibration}    IN    fcal    lo_acal    roscal    rccal    txcal
        Wait For Log Entry
        ...                   Firmware entry: rf_pri_${calibration}
        ...                   timeout=0
        ...                   keep=true
    END
    # Completion means firmware executed its RF routines with synthetic analog
    # inputs. Stop before MAC startup; no RF transmission is asserted here.
    Should Not Be In Log    .*                     treatAsRegex=true    timeout=0    level=Warning
    Should Not Be In Log    .*                     treatAsRegex=true    timeout=0    level=Error

Production Startup Completes OpenBeken Initialization With Watchdog Enabled
    Wait For Log Entry
    ...                            Firmware return: Main_Init
    ...                            pauseEmulation=true
    ...                            keep=true
    ${control}=                    Execute Command        sysbus ReadDoubleWord 0x4000A564
    Should Be Equal As Integers    ${control}             3
    ${match}=                      Execute Command        sysbus ReadDoubleWord 0x4000A568
    Should Be Equal As Integers    ${match}               3000
    FOR    ${irq}    IN    ${70}    ${79}    ${31}
        ${enabled}=                    Execute Command    sysbus ReadByte ${{0x02800400 + $irq}}
        Should Be Equal As Integers    ${enabled}         1
    END
    # Run beyond one watchdog deadline; the production main loop must feed it.
    Execute Command                emulation RunFor "3.1"
    ${reset}=                      Execute Command        sysbus ReadDoubleWord 0x4000A570
    Should Be Equal As Integers    ${reset}               0
    Should Not Be In Log
    ...                            .*
    ...                            treatAsRegex=true
    ...                            timeout=0
    ...                            level=Warning
    Should Not Be In Log
    ...                            .*
    ...                            treatAsRegex=true
    ...                            timeout=0
    ...                            level=Error
