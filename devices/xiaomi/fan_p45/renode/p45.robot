*** Settings ***
Resource      p45.resource

Test Setup    Prepare Stock MCU


*** Test Cases ***
Stock Firmware Polls For Module Commands
    Complete MCU Handshake
    Send Module Reply          down none
    Wait For Line On Uart      ^get_down$    treatAsRegex=true
    MCU Log Should Be Clean

Stock Firmware Answers Power Property Query
    Complete MCU Handshake
    Send Module Reply          down get_properties 2 1
    Wait For Line On Uart      ^result 2 1 0 false$    treatAsRegex=true
    Send Module Reply          ok
    Wait For Line On Uart      ^get_down$              treatAsRegex=true
    MCU Log Should Be Clean

Stock Firmware Answers Version Request
    Complete MCU Handshake
    Send Module Reply          down MIIO_mcu_version_req
    Wait For Line On Uart      ^mcu_version 0007$    treatAsRegex=true
    Send Module Reply          ok
    Wait For Line On Uart      ^get_down$            treatAsRegex=true
    MCU Log Should Be Clean

Stock Firmware Requests Network Reset After Holding Standby And Mode
    Complete MCU Handshake
    Set MCU Property           2                       1                    true
    Set MCU Property           2                       5                    37
    Set MCU Property           2                       7                    120
    Execute Command            gpioB SetInput 13 false
    Execute Command            gpioB SetInput 12 false
    Execute Command            emulation RunFor "2"
    Should Not Be On Uart      ^restore$               treatAsRegex=true    timeout=0
    Wait For Line On Uart      ^restore$               treatAsRegex=true    timeout=10
    Execute Command            gpioB ReleaseInput 13
    Execute Command            gpioB ReleaseInput 12
    Send Module Reply          ok
    Complete MCU Handshake     configure_ble=${False}
    Read MCU Property          2                       1                    true
    Read MCU Property          2                       5                    1
    Read MCU Property          2                       7                    90
    MCU Log Should Be Clean

Stock Firmware Switches Power And Reports Its State
    Complete MCU Handshake
    Read MCU Property          2    1    false
    Set MCU Property           2    1    true
    Read MCU Property          2    1    true
    Set MCU Property           2    1    false
    Read MCU Property          2    1    false
    MCU Log Should Be Clean

Stock Firmware Changes Speed And Reports Its State
    Complete MCU Handshake
    Set MCU Property           2    1    true
    FOR    ${speed}    IN    37    100    1
        Set MCU Property     2    5    ${speed}
        Read MCU Property    2    5    ${speed}
    END
    MCU Log Should Be Clean

Stock Firmware Changes Operating Modes And Natural Wind Profiles
    Complete MCU Handshake
    Set MCU Property           2    1    true
    FOR    ${mode}    IN    0    1    2
        Set MCU Property     2    3    ${mode}
        Read MCU Property    2    3    ${mode}
    END
    Set MCU Property           2    3    3             reported=2    code=-4005
    Read MCU Property          2    3    2
    Set MCU Property           2    3    1
    FOR    ${profile}    IN    1    2    3    4
        Set MCU Property     2    4    ${profile}
        Read MCU Property    2    4    ${profile}
        Read MCU Property    2    3    1
    END
    MCU Log Should Be Clean

Stock Firmware Ignores Mode Changes While Off
    Complete MCU Handshake
    Set MCU Property           2    3    1    reported=0
    Read MCU Property          2    3    0
    MCU Log Should Be Clean

Stock Firmware Changes Oscillation And Reports Its State
    Complete MCU Handshake
    Set MCU Property           2    1    true
    Set MCU Property           2    6    true
    Read MCU Property          2    6    true
    Set MCU Property           2    6    false
    Read MCU Property          2    6    false
    MCU Log Should Be Clean

Stock Firmware Acknowledges Speed And Oscillation Writes While Off Without Applying Them
    Complete MCU Handshake
    Read MCU Property          2    5    1
    Set MCU Property           2    5    37       reported=1
    Read MCU Property          2    5    1
    Set MCU Property           2    6    true     reported=false
    Read MCU Property          2    6    false
    Read MCU Property          2    1    false
    MCU Log Should Be Clean

Stock Firmware Reports Speed Errors But Still Changes Speed
    Complete MCU Handshake
    Set MCU Property           2    1    true
    FOR    ${invalid}    ${reported}    IN    0    1    101    1    300    44
        Set MCU Property     2    5    37
        Set MCU Property     2    5    ${invalid}     reported=${reported}    code=-4005
        Read MCU Property    2    5    ${reported}
    END
    MCU Log Should Be Clean

Stock Firmware Rejects Invalid Boolean Values And Recovers
    Complete MCU Handshake
    Set MCU Property           2    1    true
    Set MCU Property           2    1    2        reported=true     code=-4005
    Read MCU Property          2    1    true
    Set MCU Property           2    6    2        reported=false    code=-4005
    Read MCU Property          2    6    false
    Set MCU Property           2    6    true
    Read MCU Property          2    6    true
    MCU Log Should Be Clean

Stock Firmware Changes Oscillation Angle And Accepts Intermediate Values
    Complete MCU Handshake
    FOR    ${angle}    IN    30    60    90    120    150    45
        Set MCU Property     2    7    ${angle}
        Read MCU Property    2    7    ${angle}
    END
    MCU Log Should Be Clean

Stock Firmware Reports Angle Errors And Falls Back To Ninety Degrees
    Complete MCU Handshake
    FOR    ${invalid}    IN    29    151
        Set MCU Property     2    7    120
        Set MCU Property     2    7    ${invalid}    reported=90    code=-4005
        Read MCU Property    2    7    90
    END
    MCU Log Should Be Clean

Stock Firmware Reports Unknown Reads And Ignores Unknown Writes
    Complete MCU Handshake
    Send Module Reply          down get_properties 99 1 2 99
    Acknowledge MCU Message    result 99 1 -4003 2 99 -4003
    MCU Should Send            get_down
    Send Module Reply          down set_properties 99 1 7 2 99 7
    MCU Should Send            get_down
    Read MCU Property          2           1    false
    Set MCU Property           2           1    true
    Read MCU Property          2           1    true
    MCU Log Should Be Clean

Stock Firmware Applies Batched Writes Before Reporting Per Property Results
    Complete MCU Handshake
    Send Module Reply          down set_properties 2 1 true 2 5 37 2 6 true 99 1 7
    Acknowledge MCU Message    result 2 1 0 2 5 0 2 6 0 99 1 -4003
    Acknowledge MCU Message
    ...                        properties_changed 2 1 true 2 5 37 2 2 0 2 4 2 2 6 true 12 2 0 12 1 false 12 3 0
    MCU Should Send            get_down
    Send Module Reply          down get_properties 2 1 2 5 2 6
    Acknowledge MCU Message    result 2 1 0 true 2 5 0 37 2 6 0 true
    MCU Should Send            get_down
    MCU Log Should Be Clean

Stock Firmware Applies A Natural Wind Profile Batched After Its Mode
    Complete MCU Handshake
    Set MCU Property              2                     1    true
    Read MCU Property             2                     3    0
    Send Module Reply             down set_properties 2 3 1 2 4 3
    Acknowledge MCU Message       result 2 3 0 2 4 0
    MCU Should Report Property    2                     4    3
    MCU Should Resume Polling
    Read MCU Property             2                     3    1
    Read MCU Property             2                     4    3
    MCU Log Should Be Clean

Stock Firmware Ignores Unknown Commands And Recovers
    Complete MCU Handshake
    Send Module Reply          down unsupported_operation
    MCU Should Send            get_down
    Read MCU Property          2           1    false
    MCU Log Should Be Clean

Stock Firmware Ignores An Incomplete Property Tuple And Recovers
    Complete MCU Handshake
    Send Module Reply          down set_properties 2 5
    MCU Should Send            get_down
    Read MCU Property          2           5    1
    Set MCU Property           2           1    true
    Read MCU Property          2           1    true
    MCU Log Should Be Clean

Stock Firmware Reports An Explicit Unknown Command Marker And Recovers
    Complete MCU Handshake
    Send Module Reply          down unknown_command
    Acknowledge MCU Message    error "unknown_command" -5003
    MCU Should Send            get_down
    Read MCU Property          2                       1    false
    MCU Log Should Be Clean

Stock Firmware Coerces Malformed Boolean Tokens
    Complete MCU Handshake
    Set MCU Property           2    1    true
    Set MCU Property           2    1    garbage    reported=false
    Read MCU Property          2    1    false
    Set MCU Property           2    1    trueish    reported=true
    Read MCU Property          2    1    true
    MCU Log Should Be Clean
