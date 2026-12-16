*** Settings ***
Resource      p45.resource

Test Setup    Prepare Stock MCU


*** Test Cases ***
Locate First Unsupported MCU Operation
    ${entry}=         Wait For Log Entry
    ...               non existing peripheral|Unhandled (read|write)|Unsupported HT32
    ...               treatAsRegex=true
    ...               pauseEmulation=true
    ${pc}=            Execute Command        cpu PC
    Log To Console    MCU probe stopped: ${entry}; PC=${pc}
