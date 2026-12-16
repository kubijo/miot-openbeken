*** Settings ***
Library    Collections


*** Variables ***
${HT32}    ${CURDIR}/../../../../platforms/ht32/renode


*** Keywords ***
Prepare Stock MCU
    Create Log Tester              2
    Execute Command                include "${HT32}/HT32.cs"
    Execute Command                include "${CURDIR}/P45Controller.cs"
    Execute Command                mach create "p45-stock-mcu"
    Execute Command                machine LoadPlatformDescription "${CURDIR}/p45.repl"
    ${requests}=                   Execute Command    sysbus.controller Requests
    Should Be Equal As Integers    ${requests}        0
    Execute Command                sysbus LoadBinary "${IMAGE}" 0xC00
    Execute Command                cpu VectorTableOffset 0xC00
    Create Terminal Tester         sysbus.uart0
    ...                            endLineOption=TreatCarriageReturnAsEndLine
    ...                            defaultPauseEmulation=true

MCU Log Should Be Clean
    Should Not Be In Log    .*    treatAsRegex=true    timeout=0    level=Warning
    Should Not Be In Log    .*    treatAsRegex=true    timeout=0    level=Error

Send Module Reply
    [Arguments]    ${reply}
    ${quoted}=    Evaluate
    ...    chr(34) + $reply.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34)) + chr(34)
    Execute Command    sysbus.uart0 QueueLine ${quoted}

Complete MCU Handshake
    [Arguments]    ${configure_ble}=${True}    ${network_state}=local
    Wait For Line On Uart    ^model xiaomi.fan.p45$    treatAsRegex=true
    Send Module Reply        ok
    IF    ${configure_ble}
        Wait For Line On Uart    ^ble_config set .*    treatAsRegex=true
        Send Module Reply        ok
    END
    Wait For Line On Uart    ^mcu_version 0007$    treatAsRegex=true    matchNextLine=true
    Send Module Reply        ok
    Wait For Line On Uart    ^net$                 treatAsRegex=true    matchNextLine=true
    Send Module Reply        ${network_state}
    Wait For Line On Uart    ^set_mcu_auto_ota on$    treatAsRegex=true
    Send Module Reply        ok
    Wait For Line On Uart    ^get_down$            treatAsRegex=true    timeout=5

MCU Should Send
    [Arguments]    ${pattern}
    Wait For Line On Uart    ^${pattern}$    treatAsRegex=true    matchNextLine=true

Acknowledge MCU Message
    [Arguments]    ${pattern}
    MCU Should Send      ${pattern}
    Send Module Reply    ok

MCU Should Report Property
    [Arguments]    ${siid}      ${piid}    ${value}
    VAR    ${other}=           (?: [0-9]+ [0-9]+ (?:true|false|-?[0-9]+))*
    Acknowledge MCU Message    properties_changed${other} ${siid} ${piid} ${value}${other}

MCU Should Resume Polling
    FOR    ${_}    IN RANGE    100
        ${message}=          Wait For Next Line On Uart    timeout=5
        IF    $message.Line == 'get_down'
            RETURN
        ELSE IF    $message.Line == 'net'
            Send Module Reply    local
        ELSE IF    $message.Line == 'time'
            Send Module Reply    0
        ELSE
            Fail    Unexpected MCU line before polling: ${message.Line}
        END
    END
    Fail                 MCU did not resume command polling

Set MCU Property
    [Arguments]    ${siid}    ${piid}    ${value}    ${reported}=${value}    ${code}=0
    Send Module Reply             down set_properties ${siid} ${piid} ${value}
    Acknowledge MCU Message       result ${siid} ${piid} ${code}
    MCU Should Report Property    ${siid}    ${piid}    ${reported}
    MCU Should Resume Polling

Read MCU Property
    [Arguments]    ${siid}    ${piid}    ${value}
    Send Module Reply            down get_properties ${siid} ${piid}
    Acknowledge MCU Message      result ${siid} ${piid} 0 ${value}
    MCU Should Resume Polling

Exchange MCU Command
    [Arguments]    ${command}              ${network_state}=local    ${events}=${None}
    Send Module Reply    down ${command}
    VAR    @{lines}=     @{EMPTY}
    FOR    ${_}    IN RANGE    100
        ${message}=          Wait For Next Line On Uart    timeout=5
        IF    $message.Line == 'get_down'
            RETURN    ${message.Timestamp}    ${lines}
        END
        Append To List       ${lines}            ${message.Line}
        Log                  ${message.Timestamp}: ${message.Line}
        IF    $events is not None
            VAR    &{event}=    milliseconds=${message.Timestamp}    line=${message.Line}
            Append To List      ${events}    ${event}
        END
        IF    $message.Line == 'time'
            Send Module Reply    0
        ELSE IF    $message.Line == 'net'
            Send Module Reply    ${network_state}
        ELSE
            Send Module Reply    ok
        END
    END
    Fail                 MCU did not return to command polling

Serve MCU For
    [Arguments]    ${seconds}
    ${now}     ${_}=       Exchange MCU Command    none
    ${end}=    Evaluate    float($now) + float($seconds) * 1000
    WHILE    float($now) < $end    limit=10000
        ${now}    ${_}=    Exchange MCU Command    none
    END

MCU Readback Should Be
    [Arguments]    ${properties}    ${expected}
    ${_}              ${lines}=    Exchange MCU Command    get_properties ${properties}
    Should Contain    ${lines}     result ${expected}
