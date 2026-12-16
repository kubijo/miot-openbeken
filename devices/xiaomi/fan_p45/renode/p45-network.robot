*** Settings ***
Library       String
Resource      p45.resource

Test Setup    Prepare Stock MCU


*** Variables ***
# Read-only observation in the hash-pinned image: parser at 0x26A4 loads its
# context from 0x2A8C (0x20000408) and stores the network enum at offset 0x87.
${NETWORK_STATE_ADDRESS}    0x2000048F
&{NETWORK_STATES}           uap=1    offline=2    local=3    cloud=4    unprov=5
${PROPERTY_VALUE}           (?:true|false|-?[0-9]+|"[^"\\r\\n]*")
${PROPERTY_TUPLE}           [1-9][0-9]* [1-9][0-9]* ${PROPERTY_VALUE}


*** Test Cases ***
Stock Firmware Accepts Setup AP State During Handshake
    Check Initial Network State    uap

Stock Firmware Accepts Offline State During Handshake
    Check Initial Network State    offline

Stock Firmware Accepts Local State During Handshake
    Check Initial Network State    local

Stock Firmware Accepts Cloud State During Handshake
    Check Initial Network State    cloud

Stock Firmware Accepts Unprovisioned State During Handshake
    Check Initial Network State    unprov

Stock Firmware Accepts Network Changes Without Losing Fan Settings
    Complete MCU Handshake
    Set MCU Property           2                   1                  true
    Set MCU Property           2                   5                  37
    Set MCU Property           2                   7                  120
    FOR    ${state}    IN    uap    unprov    offline    local    cloud    local
        ${notifications}=          Change MCU Network State    ${state}
        IF    $state == 'cloud'
            Should Contain     ${notifications}    properties_changed 1 5 ""
            Should Contain     ${notifications}    properties_changed 13 3 "a_b_c_d_e_f_g_h"
        ELSE
            Should Be Empty    ${notifications}
        END
        ${lines}=                  Exchange Network Command
        ...                        get_properties 2 1 2 5 2 7
        ...                        ${state}
        Should Contain             ${lines}            result 2 1 0 true 2 5 0 37 2 7 0 120
        Network State Should Be    ${state}
        ${lines}=                  Exchange Network Command
        ...                        set_properties 2 7 60
        ...                        ${state}
        Should Contain             ${lines}            result 2 7 0
        ${lines}=                  Exchange Network Command    get_properties 2 7    ${state}
        Should Contain             ${lines}            result 2 7 0 60
        ${lines}=                  Exchange Network Command
        ...                        set_properties 2 7 120
        ...                        ${state}
        Should Contain             ${lines}            result 2 7 0
    END
    Read MCU Property          2                   7                  120
    Set MCU Property           2                   5                  58
    Read MCU Property          2                   5                  58
    MCU Log Should Be Clean

Stock Firmware Uses Changed Replies To Periodic Network Queries
    Complete MCU Handshake
    Reply To Next Network Query    uap
    Network State Should Be        uap
    MCU Log Should Be Clean

Stock Firmware Ignores Unknown Network States And Recovers
    Complete MCU Handshake
    Change MCU Network State    invalid     expected=local
    Change MCU Network State    uap
    ${lines}=                   Exchange Network Command    get_properties 2 1          uap
    Should Contain              ${lines}    result 2 1 0 false
    MCU Log Should Be Clean

MCU Button Power Changes In Local State
    Check Button Notifications    local    ${False}

MCU Button Power Changes In Cloud State
    Check Button Notifications    cloud    ${True}

MCU Timer Expiry In Local State
    Check Timer Notifications    local    ${False}

MCU Timer Expiry In Cloud State
    Check Timer Notifications    cloud    ${True}


*** Keywords ***
Check Initial Network State
    [Arguments]    ${state}
    Complete MCU Handshake     network_state=${state}
    Network State Should Be    ${state}
    ${lines}=                  Exchange Network Command    get_properties 2 1          ${state}
    Should Contain             ${lines}    result 2 1 0 false
    Network State Should Be    ${state}
    MCU Log Should Be Clean

Network State Should Be
    [Arguments]    ${state}
    ${value}=                      Execute Command    sysbus ReadByte ${NETWORK_STATE_ADDRESS}
    Should Be Equal As Integers    ${value}           ${NETWORK_STATES}[${state}]

Reply To Next Network Query
    [Arguments]    ${state}
    Send Module Reply    down none
    FOR    ${_}    IN RANGE    100
        ${message}=          Wait For Next Line On Uart    timeout=5
        IF    $message.Line == 'net'
            Send Module Reply    ${state}
            MCU Should Send      get_down
            RETURN
        ELSE IF    $message.Line == 'get_down'
            Send Module Reply    down none
        ELSE IF    $message.Line == 'time'
            Send Module Reply    0
        ELSE
            Fail    Unexpected MCU line before network query: ${message.Line}
        END
    END
    Fail                 MCU did not request its network state within the poll bound

Change MCU Network State
    [Arguments]    ${state}             ${expected}=${state}
    VAR    @{notifications}=    @{EMPTY}
    Send Module Reply           down MIIO_net_change ${state}
    FOR    ${_}    IN RANGE    100
        ${message}=                Wait For Next Line On Uart    timeout=5
        # Observe the announcement's effect before replying to any subsequent
        # net query, which could otherwise make an ignored announcement pass.
        Network State Should Be    ${expected}
        IF    $message.Line == 'get_down'
            RETURN    ${notifications}
        ELSE IF    $expected == 'cloud' and $message.Line.startswith('properties_changed ')
            Should Match Regexp
            ...                    ${message.Line}
            ...                    ^properties_changed(?: ${PROPERTY_TUPLE})+$
            Append To List         ${notifications}    ${message.Line}
            Send Module Reply      ok
        ELSE IF    $message.Line == 'net'
            Send Module Reply    ${expected}
        ELSE IF    $message.Line == 'time'
            Send Module Reply    0
        ELSE
            Fail    Unexpected MCU reply to network change: ${message.Line}
        END
    END
    Fail                        MCU did not resume polling after network change

Exchange Network Command
    [Arguments]    ${command}    ${state}
    ${_}    ${lines}=    Exchange MCU Command    ${command}    ${state}
    RETURN         ${lines}

Observe MCU Notifications For
    [Arguments]    ${seconds}    ${state}    ${start}    ${events}
    VAR    ${now}=             ${start}
    ${end}=                    Evaluate     float($start) + float($seconds) * 1000
    WHILE    float($now) < $end    limit=1000
        ${now}                 ${lines}=    Exchange MCU Command    none    ${state}    ${events}
        FOR    ${line}    IN    @{lines}
            Should Match Regexp
            ...                    ${line}
            ...                    ^(?:net|time|properties_changed(?: ${PROPERTY_TUPLE})+)$
        END
    END
    Network State Should Be    ${state}
    RETURN                  ${now}

Property Notification Time
    [Arguments]    ${events}    ${siid}    ${piid}    ${value}
    FOR    ${event}    IN    @{events}
        ${matches}=    Get Regexp Matches
        ...    ${event}[line]
        ...    ^properties_changed(?: ${PROPERTY_TUPLE})* ${siid} ${piid} ${value}(?: ${PROPERTY_TUPLE})*$
        IF    $matches    RETURN    ${event}[milliseconds]
    END
    RETURN    ${None}

Check Button Notifications
    [Arguments]    ${state}      ${should_notify}
    Complete MCU Handshake
    Change MCU Network State         ${state}
    ${lines}=                        Exchange Network Command    get_properties 2 1    ${state}
    Should Contain                   ${lines}               result 2 1 0 false
    # The image scans PB13 into key bit 8, then toggles power on release.
    # Drive only the GPIO boundary; never write button or property state in SRAM.
    FOR    ${power}    IN    true    false
        ${start}                         ${lines}=              Exchange MCU Command
        ...                              none
        ...                              ${state}
        VAR    @{events}=                @{EMPTY}
        TRY
            Execute Command    gpioB SetInput 13 false
            ${released}=       Observe MCU Notifications For
            ...                0.4
            ...                ${state}
            ...                ${start}
            ...                ${events}
        FINALLY
            Execute Command    gpioB ReleaseInput 13
        END
        ${held}=                         Property Notification Time
        ...                              ${events}
        ...                              2
        ...                              1
        ...                              ${power}
        Should Be Equal                  ${held}                ${None}
        Observe MCU Notifications For
        ...                              2
        ...                              ${state}
        ...                              ${released}
        ...                              ${events}
        ${notification}=                 Property Notification Time
        ...                              ${events}
        ...                              2
        ...                              1
        ...                              ${power}
        IF    $should_notify
            Should Not Be Equal    ${notification}        ${None}
            ${delay}=              Evaluate               float($notification) - float($released)
            Should Be True         0 <= $delay <= 1000
            Log
            ...                    ${state}: power=${power} notified ${delay} virtual ms after the pre-release poll
        ELSE
            Should Be Equal    ${notification}    ${None}
            Log
            ...                ${state}: no power=${power} notification during the observation window
        END
        # Read only after observing, so readback cannot substitute for a notification.
        ${lines}=                        Exchange Network Command    get_properties 2 1    ${state}
        Should Contain                   ${lines}               result 2 1 0 ${power}
    END
    MCU Log Should Be Clean

Check Timer Notifications
    [Arguments]    ${state}      ${should_notify}
    Complete MCU Handshake
    Change MCU Network State         ${state}
    ${lines}=                        Exchange Network Command
    ...                              set_properties 2 1 true
    ...                              ${state}
    Should Contain                   ${lines}           result 2 1 0
    ${start}                         ${lines}=          Exchange MCU Command
    ...                              get_properties 2 1 12 2 12 3
    ...                              ${state}
    Should Contain                   ${lines}           result 2 1 0 true 12 2 0 0 12 3 0 0
    VAR    @{idle}=                  @{EMPTY}
    Observe MCU Notifications For    20                 ${state}                ${start}    ${idle}
    ${lines}=                        Exchange Network Command    get_properties 2 1    ${state}
    Should Contain                   ${lines}           result 2 1 0 true
    ${replies_before}=               Execute Command    sysbus.controller Replies
    Should Be True                   int($replies_before, 0) > 0
    ${lines}=                        Exchange Network Command    set_properties 12 2 1    ${state}
    Should Contain                   ${lines}           result 12 2 0
    ${start}                         ${lines}=          Exchange MCU Command
    ...                              get_properties 2 1 12 2 12 3
    ...                              ${state}
    Should Contain                   ${lines}           result 2 1 0 true 12 2 0 1 12 3 0 1
    VAR    @{events}=                @{EMPTY}
    Observe MCU Notifications For
    ...                              55
    ...                              ${state}
    ...                              ${start}
    ...                              ${events}
    ${early}=                        Property Notification Time
    ...                              ${events}
    ...                              2
    ...                              1
    ...                              false
    Should Be Equal                  ${early}           ${None}
    ${now}                           ${lines}=          Exchange MCU Command
    ...                              get_properties 2 1 12 2 12 3
    ...                              ${state}
    Should Contain                   ${lines}           result 2 1 0 true 12 2 0 1 12 3 0 1
    Observe MCU Notifications For
    ...                              10
    ...                              ${state}
    ...                              ${now}
    ...                              ${events}
    ${notification}=                 Property Notification Time
    ...                              ${events}
    ...                              2
    ...                              1
    ...                              false
    IF    $should_notify
        Should Not Be Equal    ${notification}    ${None}
        ${elapsed}=            Evaluate           float($notification) - float($start)
        Should Be True         55000 <= $elapsed <= 66000
        Log
        ...                    ${state}: expiry notification ${elapsed} virtual ms after armed-timer readback
    ELSE
        Should Be Equal    ${notification}    ${None}
        Log                ${state}: no power-off notification during the timer observation window
    END
    ${lines}=                        Exchange Network Command
    ...                              get_properties 2 1 2 2 12 2 12 3
    ...                              ${state}
    Should Contain
    ...                              ${lines}
    ...                              result 2 1 0 false 2 2 0 0 12 2 0 0 12 3 0 0
    ${replies_after}=                Execute Command    sysbus.controller Replies
    Should Be True                   int($replies_after, 0) > int($replies_before, 0)
    MCU Log Should Be Clean
