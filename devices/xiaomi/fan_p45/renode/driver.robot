*** Settings ***
Resource         p45.resource
Library          peer.Peer    ${CURDIR}/.state/driver

Test Setup       Prepare Driver Bridge
Test Teardown    Finish Driver Bridge


*** Test Cases ***
Driver Completes Handshake And Reads Initial State
    Peer Should Have Sent      ok
    Peer Should Have Sent      down get_properties 2 1
    Peer Should Have Sent      down get_properties 2 5
    Peer Should Have Sent      down get_properties 2 6
    Peer Should Have Sent      down get_properties 2 7
    Peer Should Report         1     0
    Peer Should Report         2     1
    Peer Should Report         3     0
    Peer Should Report         4     90
    MCU Log Should Be Clean

Driver Reconciles Writes Which Stock Firmware Ignores While Off
    Set And Reconcile          2    5     37
    Set And Reconcile          2    6     true
    Peer Should Have Sent      down set_properties 2 5 37
    Peer Should Have Sent      down set_properties 2 6 true
    Peer Should Report         1    0
    Peer Should Report         2    1
    Peer Should Report         3    0
    Peer Channel               2    37
    Peer Channel               3    1
    Bridge Until Idle
    Peer Should Report         2    1
    Peer Should Report         3    0
    MCU Log Should Be Clean

Driver Controls Power Speed Oscillation And Angle
    Set And Reconcile          2    1           true
    Peer Should Report         1    1
    FOR    ${speed}    IN    37    100    1
        Set And Reconcile     2    5           ${speed}
        Peer Should Report    2    ${speed}
    END
    Set And Reconcile          2    6           true
    Peer Should Report         3    1
    Set And Reconcile          2    6           false
    Peer Should Report         3    0
    FOR    ${angle}    IN    30    60    90    120    150
        Set And Reconcile     2    7           ${angle}
        Peer Should Report    4    ${angle}
    END
    Set And Reconcile          2    1           false
    Peer Should Report         1    0
    MCU Log Should Be Clean

Driver Serializes Channel Writes And Reconciles Their State
    Peer Channel               1    1
    Peer Channel               2    37
    Peer Channel               3    1
    Bridge Until Idle
    Peer Should Have Sent      down set_properties 2 1 true
    Peer Should Have Sent      down set_properties 2 5 37
    Peer Should Have Sent      down set_properties 2 6 true
    Peer Should Report         1    1
    Peer Should Report         2    37
    Peer Should Report         3    1
    MCU Log Should Be Clean

Driver Recovers From Silent Unknown Writes And Unknown Read Errors
    Peer Command               miotMap 99 1 5 int 0 10 1
    Bridge Until Idle
    Peer Command               miotSet 99 1 7
    Bridge Until Idle
    Peer Should Have Sent      down set_properties 99 1 7
    Peer Should Have Sent      down get_properties 99 1
    Set And Reconcile          2                 1     true
    Set And Reconcile          2                 5     37
    Peer Should Report         1                 1
    Peer Should Report         2                 37
    MCU Log Should Be Clean

Driver Rejects Unsafe Values Before Sending Them To Stock Firmware
    Peer Command               miotSet 2 5 0          4
    Peer Command               miotSet 2 5 101        4
    Peer Command               miotSet 2 5 300        4
    Peer Command               miotSet 2 6 trueish    4
    Peer Command               miotSet 2 1 2          4
    Peer Command               miotSet 2 7 29         4
    Peer Command               miotSet 2 7 45         4
    Peer Command               miotSet 2 7 151        4
    Bridge Until Idle
    Peer Should Report         1                      0
    Peer Should Report         2                      1
    Peer Should Report         3                      0
    Peer Should Report         4                      90
    MCU Log Should Be Clean

Driver Continues Controls Across Periodic Refresh
    FOR    ${_}    IN RANGE    150
        Bridge One Message
        ${elapsed}=           Peer Clock At Least    12
        IF    ${elapsed}    BREAK
    END
    Should Be True        ${elapsed}
    Bridge Until Idle
    Set And Reconcile     2                      1     true
    Set And Reconcile     2                      5     37
    Peer Should Report    1                      1
    Peer Should Report    2                      37
    MCU Log Should Be Clean

Driver Rejects Button Requested Network Reset By Default
    ${before}=                     Peer Seed Configuration
    ${reply}=                      Hold Reset Buttons Until Request
    Should Be Equal                ${reply}                error
    FOR    ${_}    IN RANGE    4
        Peer Main Second
    END
    ${after}=                      Peer Configuration
    Should Be Equal                ${after.credentials}    ${before.credentials}
    Should Be Equal                ${after.settings}       ${before.settings}
    Should Be Equal                ${after.startup}        ${before.startup}
    Should Be Equal As Integers    ${after.reboots}        0
    MCU Log Should Be Clean

Driver Resets Both Networks And Preserves Settings After Button Request
    ${before}=                     Peer Seed Configuration
    Peer Command                   miotAllowNetworkReset 1
    Set And Reconcile              2                       1                     true
    Set And Reconcile              2                       5                     37
    Set And Reconcile              2                       7                     120
    ${reply}=                      Hold Reset Buttons Until Request
    Should Be Equal                ${reply}                ok
    Bridge Reset Handshake
    Bridge Until Idle
    Peer Should Report             1                       1
    Peer Should Report             2                       1
    Peer Should Report             4                       90
    Peer Command                   miotSet 2 5 37          5
    FOR    ${_}    IN RANGE    3
        ${reply}=           Peer Receive    restore
        Should Be Equal     ${reply}        ok
        Peer Main Second
    END
    ${after}=                      Peer Configuration
    Should Be Equal                ${after.credentials}    ${{[False] * 4}}
    Should Be Equal                ${after.settings}       ${before.settings}
    Should Be Equal                ${after.startup}        ${before.startup}
    Should Be Equal As Integers    ${after.reboots}        1
    FOR    ${_}    IN RANGE    3
        Peer Main Second
    END
    ${after}=                      Peer Configuration
    Should Be Equal As Integers    ${after.reboots}        1
    Peer Restart
    FOR    ${_}    IN RANGE    5
        Peer Main Second
    END
    ${after}=                      Peer Configuration
    Should Be Equal                ${after.credentials}    ${{[False] * 4}}
    Should Be Equal                ${after.settings}       ${before.settings}
    Should Be Equal                ${after.startup}        ${before.startup}
    Should Be Equal As Integers    ${after.access_points}    1
    Peer Command                   miotRead 2 5
    Bridge Until Idle
    Peer Should Report             2                       1
    MCU Log Should Be Clean


*** Keywords ***
Finish Driver Bridge
    Close Peer
    Test Teardown

Prepare Driver Bridge
    Prepare Stock MCU
    Start Peer           ${HOST}             ${CURDIR}/.state/driver/peers/${TEST NAME}
    Peer Command         startDriver MIoT
    Peer Command         miotMap 2 1 1 bool 0 1 1
    Peer Command         miotMap 2 5 2 int 1 100 1
    Peer Command         miotMap 2 6 3 bool 0 1 1
    Peer Command         miotMap 2 7 4 int 30 150 1 30
    Bridge Until Idle

Bridge One Message
    ${message}=          Wait For Next Line On Uart    timeout=5
    Peer At Time         ${message.Timestamp}
    ${reply}=            Peer Receive            ${message.Line}
    Send Module Reply    ${reply}
    RETURN    ${reply}

Bridge Until Idle
    FOR    ${_}    IN RANGE    100
        ${reply}=    Bridge One Message
        IF    $reply == 'down none'    RETURN
    END
    Fail         Driver did not finish queued work

Set And Reconcile
    [Arguments]    ${siid}    ${piid}    ${value}
    Peer Command         miotSet ${siid} ${piid} ${value}
    Bridge Until Idle

Hold Reset Buttons Until Request
    Execute Command      gpioB SetInput 13 false
    Execute Command      gpioB SetInput 12 false
    FOR    ${_}    IN RANGE    100
        ${message}=          Wait For Next Line On Uart    timeout=10
        Peer At Time         ${message.Timestamp}
        ${reply}=            Peer Receive            ${message.Line}
        IF    $message.Line == 'restore'
            Execute Command      gpioB ReleaseInput 13
            Execute Command      gpioB ReleaseInput 12
            Send Module Reply    ${reply}
            RETURN    ${reply}
        END
        Send Module Reply    ${reply}
    END
    Fail                 Stock MCU did not request network reset while both buttons were held

Bridge Reset Handshake
    # A periodic angle read may overlap restore. Reject its trailing result;
    # otherwise the MCU starts its identification handshake immediately.
    ${message}=           Wait For Next Line On Uart    timeout=5
    IF    $message.Line == 'result 2 7 0 90'
        Peer At Time         ${message.Timestamp}
        ${reply}=            Peer Receive            ${message.Line}
        Should Be Equal      ${reply}                error
        Send Module Reply    ${reply}
        ${message}=          Wait For Next Line On Uart    timeout=5
    END
    Peer Should Report    4                       120
    Should Be Equal       ${message.Line}         model xiaomi.fan.p45
    Peer At Time          ${message.Timestamp}
    ${reply}=             Peer Receive            ${message.Line}
    Should Be Equal       ${reply}                ok
    Send Module Reply     ${reply}
    FOR    ${expected}    IN
    ...    mcu_version 0007
    ...    net
    ...    set_mcu_auto_ota on
        ${message}=          Wait For Next Line On Uart    timeout=5
        Should Be Equal      ${message.Line}         ${expected}
        Peer At Time         ${message.Timestamp}
        ${reply}=            Peer Receive            ${message.Line}
        Send Module Reply    ${reply}
    END
