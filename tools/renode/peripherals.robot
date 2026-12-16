*** Settings ***
Test Setup    Prepare Peripherals


*** Test Cases ***
NOR Identity And XIP Remapping Use The Flash Artifact
    # Read JEDEC ID through the same command FIFO used by the mask ROM.
    Execute Command                    sysbus WriteDoubleWord 0x4000B00C 0x9F000000
    Execute Command                    sysbus WriteDoubleWord 0x4000B008 0x0100000A
    ${id}=                             Execute Command
    ...                                sysbus ReadDoubleWord 0x4000B700
    Should Be Equal As Integers        ${id}                0x1540EF
    # The whole image begins with the boot header; the app is at its XIP offset.
    Execute Command                    sysbus WriteDoubleWord 0x4000B434 0
    ${header}=                         Execute Command
    ...                                sysbus ReadDoubleWord 0x23000000
    Should Be Equal As Integers        ${header}            0x504E4642
    Execute Command                    sysbus WriteDoubleWord 0x4000B00C 0x03000000
    Execute Command                    sysbus WriteDoubleWord 0x4000B008 0x0100000E
    ${spi}=                            Execute Command
    ...                                sysbus ReadDoubleWord 0x4000B700
    Should Be Equal As Integers        ${spi}               ${header}
    Execute Command                    sysbus WriteDoubleWord 0x4000B434 0x11000
    ${app}=                            Execute Command
    ...                                sysbus ReadDoubleWord 0x23000000
    Should Not Be Equal As Integers    ${app}               ${header}
    Should Not Be In Log
    ...                                .*
    ...                                treatAsRegex=true
    ...                                timeout=0
    ...                                level=Warning
    Should Not Be In Log
    ...                                .*
    ...                                treatAsRegex=true
    ...                                timeout=0
    ...                                level=Error

Unsupported Hardware Remains Visible
    Execute Command       sysbus WriteDoubleWord 0x4000B00C 0xDE000000
    Execute Command       sysbus WriteDoubleWord 0x4000B008 2
    Wait For Log Entry    Unsupported BL602 SPI opcode 0xDE    timeout=0     level=Error
    Execute Command       sysbus ReadDoubleWord 0x4000B500
    Wait For Log Entry
    ...                   Unhandled read from offset 0x500
    ...                   timeout=0
    ...                   level=Warning
    Execute Command       sysbus WriteByte 0x028004FF 1
    Wait For Log Entry
    ...                   Unhandled write to offset 0x4FF
    ...                   timeout=0
    ...                   level=Warning
    Execute Command       sysbus WriteDoubleWord 0x4000A180 1
    Wait For Log Entry    Unsupported BL602 UART DMA    timeout=0    level=Error
    Execute Command       sysbus WriteDoubleWord 0x4000A100 0x1741
    Wait For Log Entry
    ...                   Unsupported BL602 UART flow control
    ...                   timeout=0
    ...                   level=Error
    Execute Command       sysbus ReadDoubleWord 0x40001500
    Wait For Log Entry
    ...                   radio: Unhandled read from offset 0x500
    ...                   timeout=0
    ...                   level=Warning

NOR Writes Require Enable And Erase Restores Bits
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x06000000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 2
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x201FF000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 2
    Execute Command                sysbus WriteByte 0x4000B700 0x0F
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x021FF000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 0x01000002
    Wait For Log Entry
    ...                            SPI write without write enable
    ...                            timeout=0
    ...                            level=Error
    ${erased}=                     Execute Command
    ...                            sysbus ReadByte 0x231EE000
    Should Be Equal As Integers    ${erased}          0xFF
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x06000000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 2
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x021FF000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 0x01000002
    ${programmed}=                 Execute Command
    ...                            sysbus ReadByte 0x231EE000
    Should Be Equal As Integers    ${programmed}      0x0F
    Execute Command                sysbus WriteByte 0x4000B700 0xF0
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x06000000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 2
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x021FF000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 0x01000002
    ${cleared}=                    Execute Command
    ...                            sysbus ReadByte 0x231EE000
    Should Be Equal As Integers    ${cleared}         0
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x06000000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 2
    Execute Command                sysbus WriteDoubleWord 0x4000B00C 0x201FF000
    Execute Command                sysbus WriteDoubleWord 0x4000B008 2
    ${erased_again}=               Execute Command
    ...                            sysbus ReadByte 0x231EE000
    Should Be Equal As Integers    ${erased_again}    0xFF

Interrupt Mask Preserves Pending Level And Controls Delivery
    Execute Command                logLevel -1 interruptController
    Execute Command                interruptController OnGPIO 7 true
    ${pending}=                    Execute Command      sysbus ReadByte 0x02800007
    Should Be Equal As Integers    ${pending}           1
    Should Not Be In Log           Presenting interrupt #7    timeout=0
    Execute Command                sysbus WriteByte 0x02800407 1
    Wait For Log Entry             Presenting interrupt #7    timeout=0
    Execute Command                sysbus WriteByte 0x02800407 0
    Wait For Log Entry             Clearing current interrupt state    timeout=0
    Execute Command                sysbus WriteByte 0x02800407 1
    Wait For Log Entry             Presenting interrupt #7    timeout=0
    Execute Command                interruptController OnGPIO 7 false
    ${cleared}=                    Execute Command      sysbus ReadByte 0x02800007
    Should Be Equal As Integers    ${cleared}           0
    Should Not Be In Log
    ...                            .*
    ...                            treatAsRegex=true
    ...                            timeout=0
    ...                            level=Warning
    Should Not Be In Log
    ...                            .*
    ...                            treatAsRegex=true
    ...                            timeout=0
    ...                            level=Error

Legacy CLIC Mode Is Preserved In Guest CSR Reads
    # csrrw t1, mtvec, t0; csrrs t2, mtvec, zero
    Execute Command                    sysbus WriteDoubleWord 0x42008000 0x30529373
    Execute Command                    sysbus WriteDoubleWord 0x42008004 0x305023F3
    Execute Command                    cpu SetRegister 5 0x42008102
    Execute Command                    cpu PC 0x42008000
    Execute Command                    cpu Step 2
    ${guest}=                          Execute Command
    ...                                cpu GetRegister 7
    ${internal}=                       Execute Command      cpu MTVEC
    Should Be Equal As Integers        ${guest}             0x42008102
    Should Be Equal As Integers        ${internal}          0x42008103
    Should Not Be In Log
    ...                                .*
    ...                                treatAsRegex=true
    ...                                timeout=0
    ...                                level=Warning
    Should Not Be In Log
    ...                                .*
    ...                                treatAsRegex=true
    ...                                timeout=0
    ...                                level=Error
    Execute Command                    cpu Reset
    # Renode's standalone CPU reset emits this debugger-mode notice.
    Wait For Log Entry
    ...                                The debug mode now has no effect
    ...                                timeout=0
    ...                                level=Warning
    ${reset_vector}=                   Execute Command      cpu MTVEC
    Execute Command                    cpu PC 0x42008004
    Execute Command                    cpu Step 1
    ${after_reset}=                    Execute Command
    ...                                cpu GetRegister 7
    Should Be Equal As Integers
    ...                                ${after_reset}
    ...                                ${reset_vector}
    Should Not Be Equal As Integers    ${after_reset}       0x42008102
    Should Not Be In Log
    ...                                .*
    ...                                treatAsRegex=true
    ...                                timeout=0
    ...                                level=Warning
    Should Not Be In Log
    ...                                .*
    ...                                treatAsRegex=true
    ...                                timeout=0
    ...                                level=Error

UART Transmits Only With TX Enabled
    Create Terminal Tester
    ...                       sysbus.uart0
    ...                       defaultPauseEmulation=true
    Execute Command           sysbus WriteDoubleWord 0x4000A088 0x58
    Wait For Log Entry
    ...                       TX disabled
    ...                       timeout=0
    ...                       level=Error
    Execute Command           sysbus WriteDoubleWord 0x4000A000 0x1701
    Execute Command           sysbus WriteByte 0x4000A088 0x59
    Wait For Line On Uart
    ...                       ^Y$
    ...                       treatAsRegex=true
    ...                       includeUnfinishedLine=true
    ...                       timeout=0

Both UARTs Keep Serial Data And Interrupts Separate
    Execute Command                cpu IsHalted true
    FOR    ${port}    IN RANGE    2
        ${base}=                       Evaluate
        ...                            0x4000A000 + 0x100 * $port
        ${irq}=                        Evaluate
        ...                            45 + $port
        ${other_irq}=                  Evaluate
        ...                            46 - $port
        ${terminal}=                   Create Terminal Tester
        ...                            sysbus.uart${port}
        # RX length is 256, so FIFO threshold alone controls this interrupt.
        Execute Command                sysbus WriteDoubleWord ${base + 4} 0x00FF0701
        Execute Command                sysbus WriteDoubleWord ${base + 0x84} 0x01000000
        Execute Command                sysbus WriteDoubleWord ${base + 0x24} 0xF7
        Write Char On Uart
        ...                            A
        ...                            testerId=${terminal}
        Deliver UART Input
        UART Pending Should Be         ${irq}                  0
        Write Char On Uart
        ...                            B
        ...                            testerId=${terminal}
        Deliver UART Input
        UART Pending Should Be         ${irq}                  1
        UART Pending Should Be         ${other_irq}            0
        ${status}=                     Execute Command
        ...                            sysbus ReadDoubleWord ${base + 0x20}
        Should Be True                 int($status, 0) & 8
        # Masking and disabling preserve FIFO contents and raw pending status.
        Execute Command                sysbus WriteDoubleWord ${base + 0x24} 0xFF
        UART Pending Should Be         ${irq}                  0
        Execute Command                sysbus WriteDoubleWord ${base + 0x24} 0xF7
        UART Pending Should Be         ${irq}                  1
        Execute Command                sysbus WriteByte ${base + 0x2C} 0
        UART Pending Should Be         ${irq}                  0
        Execute Command                sysbus WriteByte ${base + 0x2C} 0xFF
        UART Pending Should Be         ${irq}                  1
        ${first}=                      Execute Command
        ...                            sysbus ReadByte ${base + 0x8C}
        Should Be Equal As Integers    ${first}                0x41
        UART Pending Should Be         ${irq}                  0
        ${second}=                     Execute Command
        ...                            sysbus ReadDoubleWord ${base + 0x8C}
        Should Be Equal As Integers    ${second}               0x42
        # The reply is a separate CPU-to-terminal transmission, with no echo shortcut.
        Execute Command                sysbus WriteDoubleWord ${base} 0x1705
        Execute Command                sysbus WriteByte ${base + 0x88} 0x4B
        Wait For Line On Uart
        ...                            ^K$
        ...                            testerId=${terminal}
        ...                            treatAsRegex=true
        ...                            includeUnfinishedLine=true
        ...                            timeout=0
    END
    UART Log Should Be Clean

UART Fixed Length TX Requires Restart And Freerun Continues
    Create Terminal Tester      sysbus.uart1
    Execute Command             sysbus WriteDoubleWord 0x4000A124 0xFE
    Execute Command             sysbus WriteDoubleWord 0x4000A100 0x00011701
    Execute Command             sysbus WriteByte 0x4000A188 0x41
    UART Pending Should Be      46                   0
    Execute Command             sysbus WriteByte 0x4000A188 0x42
    UART Pending Should Be      46                   1
    Execute Command             sysbus WriteByte 0x4000A128 1
    UART Pending Should Be      46                   0
    Execute Command             sysbus WriteByte 0x4000A188 0x58
    Wait For Log Entry
    ...                         queued TX after fixed-length completion
    ...                         timeout=0
    ...                         level=Error
    Execute Command             sysbus WriteDoubleWord 0x4000A100 0x1700
    Execute Command             sysbus WriteDoubleWord 0x4000A100 0x1705
    Execute Command             sysbus WriteByte 0x4000A188 0x43
    Execute Command             sysbus WriteByte 0x4000A188 0x44
    Wait For Line On Uart
    ...                         ^ABCD$
    ...                         treatAsRegex=true
    ...                         includeUnfinishedLine=true
    ...                         timeout=0
    UART Pending Should Be      46                   0
    UART Log Should Be Clean

UART Receive Gate Length And FIFO Clear Control Interrupts
    Execute Command                cpu IsHalted true
    Create Terminal Tester         sysbus.uart1
    Write To Uart                  dropped
    Deliver UART Input
    ${empty}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x4000A184
    Should Be Equal As Integers    ${empty}             32
    Execute Command                sysbus WriteDoubleWord 0x4000A104 0x00010701
    Execute Command                sysbus WriteDoubleWord 0x4000A124 0xFD
    Write To Uart                  AB
    Deliver UART Input
    UART Pending Should Be         46                   1
    Execute Command                sysbus WriteByte 0x4000A128 2
    UART Pending Should Be         46                   0
    ${clear}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x4000A128
    Should Be Equal As Integers    ${clear}             0
    Execute Command                sysbus WriteDoubleWord 0x4000A180 8
    ${empty}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x4000A184
    Should Be Equal As Integers    ${empty}             32
    UART Log Should Be Clean

UART Receive Overflow Preserves Queued Bytes And Reset Restores Defaults
    Execute Command                cpu IsHalted true
    Create Terminal Tester         sysbus.uart1
    Execute Command                sysbus WriteDoubleWord 0x4000A104 0x00FF0701
    Execute Command                sysbus WriteDoubleWord 0x4000A124 0x7F
    Write To Uart                  ABCDEFGHIJKLMNOPQRSTUVWXYZ012345
    Write Char On Uart             X
    Deliver UART Input
    Wait For Log Entry
    ...                            RX FIFO overflow
    ...                            timeout=0
    ...                            level=Warning
    UART Pending Should Be         46                   1
    ${count}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x4000A184
    Should Be Equal As Integers    ${count}             0x2020
    ${first}=                      Execute Command
    ...                            sysbus ReadByte 0x4000A18C
    Should Be Equal As Integers    ${first}             0x41
    Execute Command                sysbus WriteDoubleWord 0x4000A180 8
    UART Pending Should Be         46                   0
    Write Char On Uart             C
    Deliver UART Input
    Execute Command                uart1 Reset
    UART Pending Should Be         46                   0
    ${count}=                      Execute Command
    ...                            sysbus ReadDoubleWord 0x4000A184
    Should Be Equal As Integers    ${count}             32
    ${enable}=                     Execute Command
    ...                            sysbus ReadDoubleWord 0x4000A12C
    Should Be Equal As Integers    ${enable}            0xFF
    UART Log Should Be Clean

UART Receive Idle Timeout Uses Virtual Time And Clears Explicitly
    Create Terminal Tester      sysbus.uart1
    Execute Command             sysbus WriteDoubleWord 0x4000A104 0x00FF0701
    # 40 MHz / 4000 = 10 kbaud; 100 bit times = 10 ms idle timeout.
    Execute Command             sysbus WriteDoubleWord 0x4000A108 0x0F9F0F9F
    Execute Command             sysbus WriteDoubleWord 0x4000A118 99
    Execute Command             sysbus WriteDoubleWord 0x4000A124 0xEF
    # Halt the CPU so advancing the machine clock cannot execute uninitialized SRAM.
    Execute Command             cpu IsHalted true
    Write Char On Uart          A
    Execute Command             emulation RunFor "0.005"
    UART Pending Should Be      46                   0
    # A second character restarts the idle period.
    Write Char On Uart          B
    Execute Command             emulation RunFor "0.005"
    UART Pending Should Be      46                   0
    Execute Command             emulation RunFor "0.006"
    UART Pending Should Be      46                   1
    Execute Command             sysbus WriteByte 0x4000A128 0x10
    UART Pending Should Be      46                   0
    UART Log Should Be Clean

ADC Scan Preserves Channel Tags And Clears Ready Interrupt
    Execute Command                cpu IsHalted true
    Execute Command                adc SetSample 1 0x1234
    Execute Command                adc SetSample 5 0xABCD
    Execute Command                sysbus WriteDoubleWord 0x400000A4 0x100
    Execute Command                sysbus WriteDoubleWord 0x4000F910 0x02200000
    Execute Command                sysbus WriteDoubleWord 0x4000F914 0
    Execute Command                sysbus WriteDoubleWord 0x4000F918 0xA1
    Execute Command                sysbus WriteDoubleWord 0x4000F920 0x2F7
    Execute Command                sysbus WriteDoubleWord 0x4000F90C 3
    Execute Command                emulation RunFor "0.000001"
    Register Should Be             0x40002000           0x20014
    Register Should Be             0x40002004           0x371234
    Register Should Be             0x40002004           0xB7ABCD
    Register Should Be             0x40002000           0x10
    ${pending}=                    Execute Command      sysbus ReadByte 0x02800029
    Should Be Equal As Integers    ${pending}           1
    Execute Command                sysbus WriteDoubleWord 0x40002000 0x100
    ${pending}=                    Execute Command      sysbus ReadByte 0x02800029
    Should Be Equal As Integers    ${pending}           0
    UART Log Should Be Clean

ADC DMA Follows A Linked Descriptor And Clears Completion
    Execute Command                cpu IsHalted true
    Execute Command                adc SetSample 1 0x1234
    Execute Command                sysbus WriteDoubleWord 0x400000A4 0x100
    # One continuous channel: 96 MHz / 20 cycles per synthetic conversion.
    Execute Command                sysbus WriteDoubleWord 0x4000F910 2
    Execute Command                sysbus WriteDoubleWord 0x4000F914 0
    Execute Command                sysbus WriteDoubleWord 0x40002000 0x7001
    # Two circular descriptors in SRAM, as used by the SDK's temperature sampler.
    Execute Command                sysbus WriteDoubleWord 0x4000C100 0x40002004
    Execute Command                sysbus WriteDoubleWord 0x4000C104 0x42009000
    Execute Command                sysbus WriteDoubleWord 0x4000C108 0x42009100
    Execute Command                sysbus WriteDoubleWord 0x4000C10C 0x88480001
    Execute Command                sysbus WriteDoubleWord 0x42009100 0x40002004
    Execute Command                sysbus WriteDoubleWord 0x42009104 0x42009004
    Execute Command                sysbus WriteDoubleWord 0x42009108 0x42009110
    Execute Command                sysbus WriteDoubleWord 0x4200910C 0x88480001
    Execute Command                sysbus WriteDoubleWord 0x42009110 0x40002004
    Execute Command                sysbus WriteDoubleWord 0x42009114 0x42009000
    Execute Command                sysbus WriteDoubleWord 0x42009118 0x42009100
    Execute Command                sysbus WriteDoubleWord 0x4200911C 0x88480001
    Execute Command                sysbus WriteDoubleWord 0x4000C030 1
    Execute Command                sysbus WriteDoubleWord 0x4000C110 0x102D
    Execute Command                sysbus WriteDoubleWord 0x4000F90C 0x1BB
    Execute Command                emulation RunFor "0.0000005"
    Register Should Be             0x42009000           0x371234
    Register Should Be             0x42009004           0x371234
    Register Should Be             0x4000C004           1
    Register Should Be             0x4000C01C           1
    ${pending}=                    Execute Command      sysbus ReadByte 0x0280001F
    Should Be Equal As Integers    ${pending}           1
    Execute Command                sysbus WriteDoubleWord 0x4000C008 1
    Execute Command                adc SetSample 1 0x5678
    Execute Command                emulation RunFor "0.0000005"
    Execute Command                sysbus WriteDoubleWord 0x4000F90C 0x1B9
    Register Should Be             0x42009000           0x375678
    Register Should Be             0x42009004           0x375678
    # Masking hides delivery, while the raw completion survives for unmasking.
    Execute Command                sysbus WriteDoubleWord 0x4000C110 0x902C
    Register Should Be             0x4000C01C           0
    Register Should Be             0x4000C004           0
    Register Should Be             0x4000C014           1
    ${pending}=                    Execute Command      sysbus ReadByte 0x0280001F
    Should Be Equal As Integers    ${pending}           0
    Execute Command                sysbus WriteDoubleWord 0x4000C110 0x102C
    Register Should Be             0x4000C004           1
    Execute Command                sysbus WriteDoubleWord 0x4000C008 1
    Register Should Be             0x4000C004           0
    ${pending}=                    Execute Command      sysbus ReadByte 0x0280001F
    Should Be Equal As Integers    ${pending}           0
    UART Log Should Be Clean

ADC Clock Gating And Software Reset Stop Conversion
    Execute Command             cpu IsHalted true
    Execute Command             sysbus WriteDoubleWord 0x400000A4 0x107
    Execute Command             sysbus WriteDoubleWord 0x4000F910 0x1C0012
    Execute Command             sysbus WriteDoubleWord 0x4000F914 0
    Execute Command             sysbus WriteDoubleWord 0x40002000 0x7000
    Execute Command             sysbus WriteDoubleWord 0x4000F90C 0x1BB
    Execute Command             emulation RunFor "0.0002"
    Register Should Be          0x40002000           0x7000
    Execute Command             emulation RunFor "0.0003"
    Register Should Be          0x40002000           0x17014
    Execute Command             sysbus WriteDoubleWord 0x400000A4 7
    Execute Command             emulation RunFor "0.005"
    Register Should Be          0x40002000           0x17014
    Execute Command             sysbus WriteDoubleWord 0x400000A4 0x107
    Execute Command             emulation RunFor "0.0005"
    Register Should Be          0x40002000           0x27014
    Execute Command             sysbus WriteDoubleWord 0x4000F90C 0x1BF
    Execute Command             emulation RunFor "0.001"
    Register Should Be          0x40002000           0x7000
    UART Log Should Be Clean

DMA Rejects ADC Writes Outside SRAM
    Execute Command       sysbus WriteDoubleWord 0x4000C100 0x40002004
    Execute Command       sysbus WriteDoubleWord 0x4000C104 0x23000000
    Execute Command       sysbus WriteDoubleWord 0x4000C10C 0x88480001
    Execute Command       sysbus WriteDoubleWord 0x4000C030 1
    Execute Command       sysbus WriteDoubleWord 0x4000C110 0x102D
    Wait For Log Entry    Unsupported BL602 DMA transfer    timeout=0    level=Error
    Register Should Be    0x4000C00C    1
    Register Should Be    0x4000C01C    0
    Execute Command       sysbus WriteDoubleWord 0x4000C010 1
    Register Should Be    0x4000C00C    0

RF Frequency Measurements Complete And Acknowledge On Virtual Time
    Execute Command             cpu IsHalted true
    Execute Command             sysbus WriteDoubleWord 0x400010A0 128
    Execute Command             sysbus WriteDoubleWord 0x400010A8 0xFFFF0855
    Register Should Be          0x400010A8           0x855
    Execute Command             sysbus WriteDoubleWord 0x400010AC 0x100010
    # A guest cannot write the completion bit or read an immediate result.
    Register Should Be          0x400010AC           16
    Execute Command             emulation RunFor "0.000001"
    Register Should Be          0x400010AC           16
    Execute Command             emulation RunFor "0.000010"
    Register Should Be          0x400010AC           0x100010
    Register Should Be          0x400010A8           0xA7800855
    Execute Command             sysbus WriteDoubleWord 0x400010AC 0
    Register Should Be          0x400010AC           0
    Execute Command             sysbus WriteDoubleWord 0x400010A0 160
    Execute Command             sysbus WriteDoubleWord 0x400010AC 16
    Execute Command             emulation RunFor "0.000011"
    Register Should Be          0x400010A8           0xA2800855
    Execute Command             sysbus WriteDoubleWord 0x400010AC 0
    Execute Command             sysbus WriteDoubleWord 0x400010AC 16
    Execute Command             radio Reset
    Execute Command             emulation RunFor "0.000011"
    Register Should Be          0x400010AC           0
    Register Should Be          0x400010A8           0
    UART Log Should Be Clean

RF IQ Measurements Preserve Signed Samples And Cancel On Stop
    Execute Command             cpu IsHalted true
    Execute Command             radio SetSamples -123 456
    Execute Command             sysbus WriteDoubleWord 0x40001618 0x30000000
    Register Should Be          0x40001618           0x20000000
    Execute Command             emulation RunFor "0.000011"
    Register Should Be          0x40001618           0x30000000
    Register Should Be          0x40001620           0x1FFFF85
    Register Should Be          0x40001624           456
    Execute Command             sysbus WriteDoubleWord 0x40001618 0
    Execute Command             radio SetSamples 789 -1
    Execute Command             sysbus WriteDoubleWord 0x40001618 0x20000000
    Execute Command             sysbus WriteDoubleWord 0x40001618 0
    Execute Command             emulation RunFor "0.000011"
    Register Should Be          0x40001618           0
    Register Should Be          0x40001620           0x1FFFF85
    Execute Command             sysbus WriteDoubleWord 0x40001618 0x20000000
    Execute Command             radio Reset
    Execute Command             emulation RunFor "0.000011"
    Register Should Be          0x40001618           0
    Register Should Be          0x40001620           0
    UART Log Should Be Clean

IPC Mailboxes Deliver Pending Notifications After Unmasking And Clear On Ack
    Execute Command             sysbus WriteDoubleWord 0x44800114 4
    Execute Command             sysbus WriteDoubleWord 0x44910014 0x20000000
    Execute Command             sysbus WriteDoubleWord 0x44910014 0x40000000
    # Enabling another source must preserve an already enabled source.
    Register Should Be          0x44910014    0x60000000
    Execute Command             sysbus WriteDoubleWord 0x44800000 2
    Register Should Be          0x44800104    2
    Register Should Be          0x4480011C    0
    UART Pending Should Be      70            0
    Execute Command             sysbus WriteDoubleWord 0x4480010C 2
    Register Should Be          0x4480011C    2
    Register Should Be          0x44910004    0x20000000
    Register Should Be          0x44910040    61
    UART Pending Should Be      70            1
    Execute Command             sysbus WriteDoubleWord 0x44800110 2
    Register Should Be          0x44800104    2
    UART Pending Should Be      70            0
    Execute Command             sysbus WriteDoubleWord 0x4480010C 2
    UART Pending Should Be      70            1
    Execute Command             sysbus WriteDoubleWord 0x44800108 2
    Register Should Be          0x4480011C    0
    UART Pending Should Be      70            0
    # Embedded-to-host notifications use the other mailbox and interrupt.
    Execute Command             sysbus WriteDoubleWord 0x44800100 0x20
    Register Should Be          0x44800004    0x20
    UART Pending Should Be      79            0
    Execute Command             sysbus WriteDoubleWord 0x4480000C 0x20
    UART Pending Should Be      79            1
    Register Should Be          0x4480001C    0x20
    Execute Command             sysbus WriteDoubleWord 0x44800008 0x20
    UART Pending Should Be      79            0
    Register Should Be          0x44800104    0
    UART Log Should Be Clean

MAC Software Reset Completes And Preserves Read Only Capabilities
    Execute Command             cpu IsHalted true
    Execute Command             sysbus WriteDoubleWord 0x44B000D8 0xFFFFFFFF
    Register Should Be          0x44B000D8           0x0CFFFFFF
    Execute Command             sysbus WriteDoubleWord 0x44B0004C 0x1234
    Execute Command             sysbus WriteDoubleWord 0x44B08050 1
    Register Should Be          0x44B08050           1
    Execute Command             emulation RunFor "0.000010"
    Register Should Be          0x44B08050           0
    Register Should Be          0x44B0004C           0
    Register Should Be          0x44B000D8           0x0C000000
    ${before}=                  Execute Command      sysbus ReadDoubleWord 0x44B00120
    Execute Command             emulation RunFor "0.001"
    ${after}=                   Execute Command      sysbus ReadDoubleWord 0x44B00120
    Should Be True              int($after, 0) - int($before, 0) == 1000
    UART Log Should Be Clean

MAC Idle Completion Interrupt Is Latched Masked And Acknowledged
    Execute Command             cpu IsHalted true
    Execute Command             sysbus WriteDoubleWord 0x44910014 0x00400000
    Execute Command             sysbus WriteDoubleWord 0x44B00038 0x30
    Register Should Be          0x44B00038           0x33
    Execute Command             sysbus WriteDoubleWord 0x44B00038 0
    Register Should Be          0x44B00038           3
    Execute Command             emulation RunFor "0.000010"
    Register Should Be          0x44B00038           0
    Register Should Be          0x44B0806C           4
    UART Pending Should Be      70                   0
    Execute Command             sysbus WriteDoubleWord 0x44B08074 4
    UART Pending Should Be      70                   1
    Register Should Be          0x44910040           54
    Execute Command             sysbus WriteDoubleWord 0x44B08070 4
    UART Pending Should Be      70                   0
    Register Should Be          0x44B0806C           0
    UART Log Should Be Clean

Watchdog Feeding Postpones Reset Expiry And Protected Writes Need Keys
    Execute Command                      cpu IsHalted true
    Execute Command                      sysbus WriteDoubleWord 0x4000A568 10
    Register Should Be                   0x4000A568           0xFFFF
    Execute Command                      sysbus WriteDoubleWord 0x4000A500 0x100
    Execute Command                      sysbus WriteDoubleWord 0x4000A5BC 0x1F000000
    Write Protected Watchdog Register    0x4000A568           10
    Write Protected Watchdog Register    0x4000A564           3
    Execute Command                      emulation RunFor "0.006"
    UART Log Should Be Clean
    Write Protected Watchdog Register    0x4000A598           1
    Execute Command                      emulation RunFor "0.006"
    UART Log Should Be Clean
    Execute Command                      emulation RunFor "0.005"
    Wait For Log Entry
    ...                                  Unsupported BL602 watchdog system reset request
    ...                                  timeout=0
    ...                                  level=Error
    Register Should Be                   0x4000A570           1

Watchdog Interrupt Clears And Disable Stops Counting
    Execute Command                      cpu IsHalted true
    Execute Command                      sysbus WriteDoubleWord 0x4000A500 0x100
    Execute Command                      sysbus WriteDoubleWord 0x4000A5BC 0x1F000000
    Write Protected Watchdog Register    0x4000A568           5
    Write Protected Watchdog Register    0x4000A564           1
    Execute Command                      emulation RunFor "0.006"
    UART Pending Should Be               54                   1
    Write Protected Watchdog Register    0x4000A580           1
    UART Pending Should Be               54                   0
    Execute Command                      emulation RunFor "0.002"
    UART Pending Should Be               54                   0
    Write Protected Watchdog Register    0x4000A598           1
    Execute Command                      emulation RunFor "0.006"
    UART Pending Should Be               54                   1
    Write Protected Watchdog Register    0x4000A564           0
    Write Protected Watchdog Register    0x4000A580           1
    UART Pending Should Be               54                   0
    ${before}=                           Execute Command      sysbus ReadDoubleWord 0x4000A56C
    Execute Command                      emulation RunFor "0.020"
    ${after}=                            Execute Command      sysbus ReadDoubleWord 0x4000A56C
    Should Be Equal As Integers          ${before}            ${after}
    UART Pending Should Be               54                   0
    UART Log Should Be Clean


*** Keywords ***
Write Protected Watchdog Register
    [Arguments]    ${address}    ${value}
    Execute Command    sysbus WriteDoubleWord 0x4000A59C 0xBABA
    Execute Command    sysbus WriteDoubleWord 0x4000A5A0 0xEB10
    Execute Command    sysbus WriteDoubleWord ${address} ${value}

Register Should Be
    [Arguments]    ${address}    ${expected}
    ${value}=                      Execute Command    sysbus ReadDoubleWord ${address}
    Should Be Equal As Integers    ${value}           ${expected}

Deliver UART Input
    # Terminal input is queued at a virtual-time synchronization point.
    Execute Command    emulation RunFor "0.000001"

UART Pending Should Be
    [Arguments]    ${irq}    ${expected}
    ${address}=                    Evaluate           0x02800000 + int($irq)
    ${pending}=                    Execute Command    sysbus ReadByte ${address}
    Should Be Equal As Integers    ${pending}         ${expected}

UART Log Should Be Clean
    Should Not Be In Log    .*    treatAsRegex=true    timeout=0    level=Warning
    Should Not Be In Log    .*    treatAsRegex=true    timeout=0    level=Error

Prepare Peripherals
    Create Log Tester    0
    Execute Command      include "${CURDIR}/../../platforms/bl602/renode/BL602.cs"
    Execute Command      mach create "bl602-peripherals"
    Execute Command
    ...                  machine LoadPlatformDescription "${CURDIR}/../../platforms/bl602/renode/bl602.repl"
    Execute Command      flashController LoadImage "${FLASH}"
