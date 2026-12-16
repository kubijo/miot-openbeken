*** Settings ***
Resource      startup.resource

Test Setup    Prepare Application


*** Variables ***
${UNSUPPORTED}    SEPARATOR=|
...               non existing peripheral
...               Unhandled (read|write)
...               Unsupported BL602
...               SPI .*without
...               SPI .*exceeds
...               Firmware assertion


*** Test Cases ***
Locate First Unsupported Hardware Operation
    Execute Command    uart0 CreateFileBackend @${CURDIR}/.state/probe-uart.log true
    # Diagnostic success means a limitation was located, not that startup passed.
    ${status}          ${entry}=               Run Keyword And Ignore Error
    ...                Wait For Log Entry
    ...                ${UNSUPPORTED}
    ...                treatAsRegex=true
    ...                pauseEmulation=true
    ${pc}=             Execute Command
    ...                cpu PC
    IF    '${status}' == 'PASS'
        Log To Console    Probe stopped: ${entry}; PC=${pc}
    ELSE
        Log To Console    Probe timed out without an unsupported access; PC=${pc}
        FOR    ${address}    IN    0x44800104    0x4480010C    0x44800114    0x4480011C    0x44910004    0x44910014
            ${value}=         Execute Command         sysbus ReadDoubleWord ${address}
            Log To Console    ${address}: ${value}
        END
    END
    Should Be Equal    ${status}               PASS
