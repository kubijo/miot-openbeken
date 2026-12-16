*** Settings ***
Resource         ../renode/p45.resource
Library          bridge.Bridge    ${SESSION}

Test Teardown    Close Peer


*** Test Cases ***
Serve The Real Driver And Stock MCU
    Prepare Stock MCU
    Start Lab Peer             ${HOST}                 ${PORT}
    WHILE    True
        ${message}=            Wait For Next Line On Uart    timeout=5
        Peer At Time           ${message.Timestamp}
        ${pending}=            Lab Network Pending
        IF    ${pending}
            # Read-only enum in the hash-pinned image, before another net reply
            # could conceal an ignored announcement. See p45-network.robot.
            ${network}=            Execute Command    sysbus ReadByte 0x2000048F
            Lab Observe Network    ${network}
        END
        ${reply}=              Peer Receive            ${message.Line}
        Send Module Reply      ${reply}
        ${button}=             Lab Button Action
        IF    $button == 'press'
            Execute Command       gpioB SetInput 13 false
            Lab Button Applied    press
        ELSE IF    $button == 'release'
            Execute Command       gpioB ReleaseInput 13
            Lab Button Applied    release
        END
        ${stop}=               Lab Should Stop
        IF    ${stop}    BREAK
    END
    MCU Log Should Be Clean
