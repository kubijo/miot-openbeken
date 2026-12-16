*** Settings ***
Resource      p45.resource

Test Setup    Prepare Stock MCU


*** Test Cases ***
Controller Replies Keep An Untimed Fan On And Disconnect Still Shuts It Down
    Complete MCU Handshake
    Set MCU Property           2                    1    true
    Serve MCU For              65
    MCU Readback Should Be     2 1 2 2 12 2 12 3    2 1 0 true 2 2 0 0 12 2 0 0 12 3 0 0
    ${requests}=               Execute Command      sysbus.controller Requests
    ${replies}=                Execute Command      sysbus.controller Replies
    Should Be True             int($requests, 0) > 0 and int($replies, 0) > 0
    Execute Command            sysbus.controller Enabled false
    Serve MCU For              20
    MCU Readback Should Be     2 1 12 2 12 3        2 1 0 false 12 2 0 0 12 3 0 0
    MCU Log Should Be Clean

MCU Rejects Corrupt Controller Checksums
    Complete MCU Handshake
    Execute Command            sysbus.controller CorruptReplies true
    Set MCU Property           2      1              true
    Serve MCU For              20
    MCU Readback Should Be     2 1    2 1 0 false
    Execute Command            sysbus.controller CorruptReplies false
    Set MCU Property           2      1              true
    Serve MCU For              20
    MCU Readback Should Be     2 1    2 1 0 true
    MCU Log Should Be Clean

MCU Still Shuts Down When The Synthetic Controller Reports A Fault
    Complete MCU Handshake
    Set MCU Property           2      1              true
    Execute Command            sysbus.controller ReportedFault 1
    Serve MCU For              3
    MCU Readback Should Be     2 1    2 1 0 false
    MCU Log Should Be Clean

MCU Counts Timer Minutes And Switches Power Off On Expiry
    Complete MCU Handshake
    Set MCU Property           2                     1    true
    Set MCU Property           12                    2    2
    MCU Readback Should Be     12 1 12 2 12 3        12 1 0 false 12 2 0 2 12 3 0 2
    Serve MCU For              65
    MCU Readback Should Be     2 1 12 2 12 3         2 1 0 true 12 2 0 1 12 3 0 1
    Serve MCU For              60
    MCU Readback Should Be     2 1 12 1 12 2 12 3    2 1 0 false 12 1 0 false 12 2 0 0 12 3 0 0
    MCU Log Should Be Clean

MCU Cancels And Reschedules Its Timer Without A Separate Enable Write
    Complete MCU Handshake
    Set MCU Property           2                1    true
    Set MCU Property           12               2    1
    Serve MCU For              35
    Set MCU Property           12               2    2
    Serve MCU For              35
    MCU Readback Should Be     2 1 12 2 12 3    2 1 0 true 12 2 0 2 12 3 0 2
    Set MCU Property           12               2    0
    Serve MCU For              95
    MCU Readback Should Be     2 1 12 2 12 3    2 1 0 true 12 2 0 0 12 3 0 0
    MCU Log Should Be Clean

MCU Applies Timer Bounds And Ignores Timer Writes While Off
    Complete MCU Handshake
    Set MCU Property           12           2                    1       reported=0
    MCU Readback Should Be     12 2 12 3    12 2 0 0 12 3 0 0
    Set MCU Property           2            1                    true
    Set MCU Property           12           2                    480
    Read MCU Property          12           2                    480
    Set MCU Property           12           2                    481     reported=480    code=-4005
    Read MCU Property          12           2                    480
    Set MCU Property           12           2                    0
    Read MCU Property          2            1                    true
    MCU Log Should Be Clean
