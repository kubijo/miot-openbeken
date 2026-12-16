*** Settings ***
Resource      startup.resource

Test Setup    Prepare Application


*** Test Cases ***
Hardware Timer Advances FreeRTOS After Task Switching
    Wait For Log Entry
    ...                     Scheduler timer interrupt 6; tick 5
    ...                     pauseEmulation=true
    ...                     keep=true
    ${ticks}=               Execute Command        interruptController TickCount
    ${interrupts}=          Execute Command
    ...                     interruptController TimerInterrupts
    ${switches}=            Execute Command
    ...                     interruptController ContextSwitches
    ${tasks}=               Execute Command        interruptController TaskEntries
    Should Be True          int($ticks, 0) >= 5
    Should Be True          int($interrupts, 0) >= 6
    Should Be True          int($switches, 0) >= 1
    Should Be True          int($tasks, 0) >= 2
    Wait For Log Entry
    ...                     Scheduler task: prvTimerTask
    ...                     timeout=0
    ...                     keep=true
    Wait For Log Entry
    ...                     Scheduler task: aos_loop_proc
    ...                     timeout=0
    ...                     keep=true
    Should Not Be In Log
    ...                     .*
    ...                     treatAsRegex=true
    ...                     timeout=0
    ...                     level=Warning
    Should Not Be In Log
    ...                     .*
    ...                     treatAsRegex=true
    ...                     timeout=0
    ...                     level=Error

SDK Main Task Starts After Both UARTs Initialize
    Wait For Log Entry
    ...                     Scheduler task: app_main_entry
    ...                     pauseEmulation=true
    ...                     keep=true
    FOR    ${base}    IN    ${0x4000A000}    ${0x4000A100}
        ${tx}=            Execute Command    sysbus ReadDoubleWord ${base}
        ${rx}=            Execute Command    sysbus ReadDoubleWord ${base + 4}
        ${period}=        Execute Command    sysbus ReadDoubleWord ${base + 8}
        Should Be True    int($tx, 0) & 1
        Should Be True    int($rx, 0) & 1
        Should Be True    int($period, 0) != 0xFF00FF
    END
    Should Not Be In Log
    ...                     .*
    ...                     treatAsRegex=true
    ...                     timeout=0
    ...                     level=Warning
    Should Not Be In Log
    ...                     .*
    ...                     treatAsRegex=true
    ...                     timeout=0
    ...                     level=Error
