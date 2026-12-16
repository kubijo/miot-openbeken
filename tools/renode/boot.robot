*** Settings ***
Resource      startup.resource

Test Setup    Prepare Application


*** Test Cases ***
Flash Artifact Reaches First UART Banner
    Create Terminal Tester
    ...                       sysbus.uart0
    ...                       timeout=2
    ...                       defaultPauseEmulation=true
    Wait For Line On Uart     Starting bl602 now....
    # Freeze at the banner: later scheduler / radio initialization is out of scope.
    Should Not Be In Log
    ...                       .*
    ...                       treatAsRegex=true
    ...                       timeout=0
    ...                       level=Warning
    Should Not Be In Log
    ...                       .*
    ...                       treatAsRegex=true
    ...                       timeout=0
    ...                       level=Error
