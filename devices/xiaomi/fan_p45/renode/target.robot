*** Settings ***
Resource      ${CURDIR}/../../../../tools/renode/startup.resource
Resource      p45.resource

Test Setup    Prepare Production Driver Bridge


*** Test Cases ***
Production BL602 Driver Controls The Stock MCU And Reconciles Channels
    Wait For Log Entry                  Firmware entry: MIoT_Init    keep=true
    Execute Command                     mach set "p45-stock-mcu"
    Execute Command                     cpu IsHalted false
    Execute Command                     mach set "bl602-startup"
    Module Should Send                  down get_properties 2 1
    MCU Should Send                     result 2 1 0 false
    Module Should Send                  ok                    next=true
    Channel Should Become               1                     0
    UART1 Should Use The Module Pins
    # The local channel was set to 37, but the powered-off MCU retains speed 1.
    # Only an incoming MCU reply can reconcile the compiled driver's channel.
    Assert Property Transition          5                     37           2    1      reported=1
    Assert Property Transition          1                     true         1    1
    Assert Property Transition          5                     37           2    37
    Assert Property Transition          6                     true         3    1
    Assert Property Transition          7                     120          4    120
    Assert Property Transition          1                     false        1    0
    Should Not Be In Log
    ...                                 .*
    ...                                 treatAsRegex=true
    ...                                 timeout=0
    ...                                 level=Warning
    Should Not Be In Log
    ...                                 .*
    ...                                 treatAsRegex=true
    ...                                 timeout=0
    ...                                 level=Error


*** Keywords ***
Prepare Production Driver Bridge
    Prepare Application
    Execute Command           include "${HT32}/HT32.cs"
    Execute Command           include "${CURDIR}/P45Controller.cs"
    Execute Command           include "${CURDIR}/../../../../tools/renode/models/SerialLink.cs"
    Execute Command           mach create "p45-stock-mcu"
    Execute Command           machine LoadPlatformDescription "${CURDIR}/p45.repl"
    Execute Command           sysbus LoadBinary "${IMAGE}" 0xC00
    Execute Command           cpu VectorTableOffset 0xC00
    Execute Command           cpu IsHalted true
    Execute Command           emulation CreatePacedSerialLink "miotWire"
    Execute Command           mach set "bl602-startup"
    Execute Command           connector Connect sysbus.uart1 miotWire
    ${module}=                Create Terminal Tester
    ...                       sysbus.uart1
    ...                       machine=bl602-startup
    ...                       endLineOption=TreatCarriageReturnAsEndLine
    ...                       defaultPauseEmulation=true
    VAR    ${MODULE_UART}=    ${module}              scope=TEST  # robocop: off=no-test-variable
    Execute Command           uart0 CreateFileBackend @${OUTPUT DIR}/module-uart.log true
    Execute Command           mach set "p45-stock-mcu"
    Execute Command           connector Connect sysbus.uart0 miotWire
    ${mcu}=                   Create Terminal Tester
    ...                       sysbus.uart0
    ...                       machine=p45-stock-mcu
    ...                       endLineOption=TreatCarriageReturnAsEndLine
    ...                       defaultPauseEmulation=true
    VAR    ${MCU_UART}=       ${mcu}                 scope=TEST  # robocop: off=no-test-variable
    Execute Command           mach set "bl602-startup"
    Wait For Log Entry
    ...                       Firmware return: Main_Init
    ...                       pauseEmulation=true
    ...                       keep=true

UART1 Should Use The Module Pins
    # Signals 3, 4, and 5: UART1 CTS (released GPIO3), RX (GPIO20), and TX (GPIO21).
    Register Field Should Be    0x400000C0    0x00FFF000    0x00675000
    # GPIO3 and GPIO4 are plain GPIOs; GPIO20 and GPIO21 belong to the UART.
    Register Field Should Be    0x40000104    0x0F000000    0x0B000000
    Register Field Should Be    0x40000108    0x00000F00    0x00000B00
    Register Field Should Be    0x40000128    0x0F000F00    0x07000700

Register Field Should Be
    [Arguments]    ${address}    ${mask}    ${expected}
    ${value}=         Execute Command    sysbus ReadDoubleWord ${address}
    Should Be True    int($value, 0) & ${mask} == ${expected}
    ...               ${address} is ${value}; expected ${expected} under ${mask}

Channel Should Become
    [Arguments]    ${channel}    ${expected}
    FOR    ${_}    IN RANGE    20
        ${value}=          Execute Command    interruptController ChannelValue ${channel}
        IF    int($value, 0) == int($expected)    RETURN
        Execute Command    emulation RunFor "0.025"
    END
    Fail               Channel ${channel} did not become ${expected}

Assert Property Transition
    [Arguments]    ${piid}      ${value}    ${channel}    ${expected}    ${reported}=${value}
    Module Should Send       down set_properties 2 ${piid} ${value}
    MCU Should Send          result 2 ${piid} 0
    Module Should Send       ok                    next=true
    VAR    ${other}=         (?: [0-9]+ [0-9]+ (?:true|false|-?[0-9]+))*
    MCU Should Send          properties_changed${other} 2 ${piid} ${reported}${other}
    ...                      next=true
    Module Should Send       ok                    next=true
    Module Should Send       down get_properties 2 ${piid}
    MCU Should Send          result 2 ${piid} 0 ${reported}
    Module Should Send       ok                    next=true
    Channel Should Become    ${channel}            ${expected}

Module Should Send
    [Arguments]    ${pattern}    ${next}=false
    Wait For Line On Uart    ^${pattern}$
    ...                      testerId=${MODULE_UART}
    ...                      treatAsRegex=true
    ...                      matchNextLine=${next}

MCU Should Send
    [Arguments]    ${pattern}    ${next}=false
    Wait For Line On Uart    ^${pattern}$
    ...                      testerId=${MCU_UART}
    ...                      treatAsRegex=true
    ...                      matchNextLine=${next}
