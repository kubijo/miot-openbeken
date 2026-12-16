// SPDX-License-Identifier: MIT
using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Peripherals.UART;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class HT32Registers : IDoubleWordPeripheral, IKnownSize
    {
        public HT32Registers(IMachine machine)
        {
        }

        public virtual uint ReadDoubleWord(long offset)
        {
            if (values.TryGetValue(offset, out var value))
                return value;
            this.LogUnhandledRead(offset);
            return 0;
        }

        public virtual void WriteDoubleWord(long offset, uint value)
        {
            if (values.ContainsKey(offset))
                values[offset] = value;
            else
                this.LogUnhandledWrite(offset, value);
        }

        public virtual void Reset()
        {
            foreach (var entry in defaults)
                values[entry.Key] = entry.Value;
        }

        public long Size => 0x1000;

        protected void Define(long offset, uint value = 0)
        {
            defaults.Add(offset, value);
            values.Add(offset, value);
        }

        protected readonly Dictionary<long, uint> values = new Dictionary<long, uint>();
        private readonly Dictionary<long, uint> defaults = new Dictionary<long, uint>();
    }

    // Oscillator startup and source switching complete synchronously.
    public sealed class HT32Clock : HT32Registers
    {
        public HT32Clock(IMachine machine, HT32BasicTimer bftm, HT32Uart uart0, HT32Uart uart1,
                         NVIC nvic)
            : base(machine)
        {
            this.bftm = bftm;
            this.uart0 = uart0;
            this.uart1 = uart1;
            this.nvic = nvic;
            Define(0, 2);
            Define(4, 0x803);
            Define(8, 8);
            Define(0xC);
            Define(0x20, 1);
            Define(0x24, 0x65);
            Define(0x28, 0x10000);
            Define(0x2C);
            Define(0x30);
            Define(0x34, 0x1000003);
            Define(0x38);
            Define(0x3C);
            Define(0x40);
            Define(0x44);
            Define(0x48);
            Define(0x100, 1);
            Define(0x104);
            Define(0x108);
            Define(0x10C);
            Define(0x300);
            Define(0x304);
            UpdateClocks();
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 8)
                return ((values[4] >> 8) & 0xC) | 0x20;
            if (offset == 0x34)
                return (values[4] & 7) | 0x1000000;
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 4 && ((value & 7) == 2 || (value & 6) == 6))
            {
                this.Log(LogLevel.Error, "Unsupported HT32 system clock source 0x{0:X}", value);
                return;
            }
            if (offset == 0x40 && value != 0)
                this.Log(LogLevel.Error, "Unsupported HT32 oscillator trimming");
            base.WriteDoubleWord(offset, value);
            if (offset == 0x20 || offset == 0x38)
                UpdateClocks();
        }

        public override void Reset()
        {
            base.Reset();
            UpdateClocks();
        }

        private void UpdateClocks()
        {
            var ahb = 20000000U >> Math.Min((int)(values[0x20] & 7), 5);
            var prescalers = values[0x38];
            bftm.Frequency = ahb >> (int)((prescalers >> 12) & 3);
            uart0.Frequency = ahb >> (int)((prescalers >> 28) & 3);
            uart1.Frequency = ahb >> (int)((prescalers >> 30) & 3);
            nvic.Frequency = ahb;
        }

        private readonly HT32BasicTimer bftm;
        private readonly HT32Uart uart0;
        private readonly HT32Uart uart1;
        private readonly NVIC nvic;
    }

    // Factory identity is synthetic; active erase/program remains unsupported.
    public sealed class HT32Flash : HT32Registers
    {
        public HT32Flash(IMachine machine) : base(machine)
        {
            Define(0);
            Define(4);
            Define(0xC);
            Define(0x10, 0xE);
            Define(0x14);
            Define(0x18);
            for (var offset = 0x20; offset <= 0x2C; offset += 4)
                Define(offset, 0xFFFFFFFF);
            Define(0x30);
            Define(0x100);
            Define(0x180);
            Define(0x184, 32);
            Define(0x188, 0x400);
            Define(0x18C, 0x50230);
            Define(0x200);
            for (var offset = 0x310; offset <= 0x31C; offset += 4)
                Define(offset, 0xFFFFFFFF);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x10)
            {
                this.Log(LogLevel.Error, "Unsupported HT32 flash operation 0x{0:X}", value);
                return;
            }
            base.WriteDoubleWord(offset, value);
        }
    }

    public sealed class HT32Afio : HT32Registers
    {
        public HT32Afio(IMachine machine) : base(machine)
        {
            Define(0);
            Define(4);
            for (var offset = 0x20; offset <= 0x34; offset += 4)
                Define(offset);
        }
    }

    // Configuration-only PWM: no motor or physical output is connected.
    public sealed class HT32PwmConfiguration : HT32Registers
    {
        public HT32PwmConfiguration(IMachine machine) : base(machine)
        {
            Define(0);
            Define(4);
            Define(8);
            Define(0x10);
            for (var offset = 0x20; offset <= 0x2C; offset += 4)
                Define(offset);
            for (var offset = 0x40; offset <= 0x54; offset += 4)
                Define(offset);
            for (var offset = 0x74; offset <= 0x84; offset += 4)
                Define(offset);
            Define(0x88, 0xFFFF);
            for (var offset = 0x90; offset <= 0xAC; offset += 4)
                Define(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x74 && value != 0)
                this.Log(LogLevel.Error, "Unsupported HT32 PWM interrupt or DMA request");
            base.WriteDoubleWord(offset, value);
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0x80 && (values[0x10] & 1) != 0)
                this.Log(LogLevel.Error, "Unsupported HT32 active PWM counter read");
            return base.ReadDoubleWord(offset);
        }
    }

    // GPIO register behavior with explicit external digital inputs. No electrical
    // contention, analog levels, or connected appliance hardware is simulated.
    public sealed class HT32Gpio : HT32Registers
    {
        public HT32Gpio(IMachine machine) : base(machine)
        {
            for (var offset = 0; offset <= 0x2C; offset += 4)
                Define(offset);
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0x1C)
                return (values[0x20] & values[0]) |
                       (((inputLevels & inputMask) | (values[8] & ~inputMask)) & ~values[0]);
            if (offset == 0x24 || offset == 0x28)
                return 0;
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x24)
            {
                values[0x20] = (values[0x20] | (value & 0xFFFF)) & ~(value >> 16);
                return;
            }
            if (offset == 0x28)
            {
                values[0x20] &= ~value;
                return;
            }
            base.WriteDoubleWord(offset, value);
        }

        public void SetInput(int pin, bool level)
        {
            if (pin < 0 || pin >= 16)
                throw new ArgumentOutOfRangeException("pin");
            var bit = 1U << pin;
            inputMask |= bit;
            inputLevels = level ? inputLevels | bit : inputLevels & ~bit;
        }

        public void ReleaseInput(int pin)
        {
            if (pin < 0 || pin >= 16)
                throw new ArgumentOutOfRangeException("pin");
            inputMask &= ~(1U << pin);
        }

        public override void Reset()
        {
            base.Reset();
            inputMask = inputLevels = 0;
        }

        private uint inputMask, inputLevels;
    }

    public sealed class HT32BasicTimer : IDoubleWordPeripheral, IKnownSize
    {
        public HT32BasicTimer(IMachine machine, ulong frequency = 20000000)
        {
            IRQ = new GPIO();
            timer = new LimitTimer(machine.ClockSource, frequency, this, "bftm",
                                   limit: uint.MaxValue, direction: Direction.Ascending,
                                   workMode: WorkMode.Periodic, eventEnabled: true);
            timer.LimitReached += () =>
            {
                pending = true;
                if ((control & 2) != 0)
                    control &= ~4U;
                UpdateInterrupt();
            };
        }

        public uint ReadDoubleWord(long offset)
        {
            switch (offset)
            {
            case 0:
                return control;
            case 4:
                return pending ? 1U : 0U;
            case 8:
                return (uint)timer.Value;
            case 0xC:
                return (uint)timer.Limit;
            default:
                this.LogUnhandledRead(offset);
                return 0;
            }
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            switch (offset)
            {
            case 0:
                control = value & 7;
                timer.Mode = (control & 2) != 0 ? WorkMode.OneShot : WorkMode.Periodic;
                timer.Enabled = (control & 4) != 0;
                break;
            case 4:
                pending &= (value & 1) != 0;
                break;
            case 8:
                timer.Value = value;
                break;
            case 0xC:
                if (value == 0)
                    this.Log(LogLevel.Error, "Unsupported HT32 zero timer compare");
                else
                    timer.Limit = value;
                break;
            default:
                this.LogUnhandledWrite(offset, value);
                break;
            }
            UpdateInterrupt();
        }

        public void Reset()
        {
            var frequency = timer.Frequency;
            timer.Reset();
            timer.Frequency = frequency;
            control = 0;
            pending = false;
            UpdateInterrupt();
        }

        private void UpdateInterrupt() => IRQ.Set(pending && (control & 1) != 0);
        public GPIO IRQ { get; }
        public ulong Frequency
        {
            get => timer.Frequency;
            set => timer.Frequency = value;
        }
        public long Size => 0x1000;
        private readonly LimitTimer timer;
        private uint control;
        private bool pending;
    }

    public sealed class HT32Uart : UARTBase, IDoubleWordPeripheral, IKnownSize
    {
        public HT32Uart(IMachine machine, uint frequency = 20000000) : base(machine)
        {
            this.machine = machine;
            this.frequency = frequency;
            IRQ = new GPIO();
            Reset();
        }

        public uint ReadDoubleWord(long offset)
        {
            switch (offset)
            {
            case 0:
                if (!TryGetCharacter(out var character))
                    return 0;
                UpdateInterrupt();
                return character;
            case 4:
                return control;
            case 0xC:
                return enable;
            case 0x10:
                return 0x180U | errors | (Count > 0 ? 0x20U : 0U);
            case 0x24:
                return divisor;
            default:
                this.LogUnhandledRead(offset);
                return 0;
            }
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            switch (offset)
            {
            case 0:
                if ((control & 0x10) != 0)
                    TransmitCharacter((byte)(value & CharacterMask));
                else
                    this.Log(LogLevel.Error, "Unsupported HT32 UART write with TX disabled");
                break;
            case 4:
                control = value;
                if ((value & 0x6804) != 0 || (value & 0x300) > 0x100)
                    this.Log(LogLevel.Error, "Unsupported HT32 UART format 0x{0:X}", value);
                break;
            case 0xC:
                enable = value;
                break;
            case 0x10:
                errors &= ~(value & 0x1E);
                break;
            case 0x24:
                divisor = value & 0xFFFF;
                break;
            default:
                this.LogUnhandledWrite(offset, value);
                break;
            }
            UpdateInterrupt();
        }

        public override void Reset()
        {
            base.Reset();
            inputGeneration++;
            pendingInput = 0;
            nextInput = TimeInterval.Empty;
            control = 0;
            enable = 0;
            divisor = 16;
            errors = 0;
            IRQ.Unset();
        }

        public override void WriteChar(byte value)
        {
            lock (innerLock)
            {
                if ((control & 0x20) == 0)
                    return;
                if (Count != 0)
                {
                    errors |= 2;
                    UpdateInterrupt();
                    return;
                }
                base.WriteChar((byte)(value & CharacterMask));
            }
        }

        // Queue a module line through the normal single-byte RX boundary. One
        // monitor call avoids two host RPCs per character in long MCU tests.
        public void QueueLine(string text)
        {
            if (text.Length > 512 || pendingInput + text.Length + 1 > 1024)
                throw new RecoverableException("MCU input line or pending queue is too long");
            foreach (var character in text)
                if (character < 32 || character > 126)
                    throw new RecoverableException("MCU input line must be printable ASCII");
            var currentGeneration = inputGeneration;
            // Monitor/RPC threads have no thread-local virtual timestamp.
            var now = new TimeStamp(machine.LocalTimeSource.ElapsedVirtualTime,
                                    machine.LocalTimeSource.Domain);
            if (nextInput < now.TimeElapsed)
                nextInput = now.TimeElapsed;
            foreach (var character in text + "\r")
            {
                nextInput += TimeInterval.FromMilliseconds(1);
                pendingInput++;
                machine.HandleTimeDomainEvent(
                    (byte delivered) =>
                    {
                        if (currentGeneration != inputGeneration)
                            return;
                        pendingInput--;
                        WriteChar(delivered);
                    },
                    (byte)character, new TimeStamp(nextInput, now.Domain));
            }
        }

        protected override void CharWritten() => UpdateInterrupt();
        protected override void QueueEmptied() => UpdateInterrupt();
        private void UpdateInterrupt() => IRQ.Set(((enable & 1) != 0 && Count > 0) ||
                                                  (enable & 6) != 0 ||
                                                  ((errors << 2) & enable) != 0);
        public GPIO IRQ { get; }
        public uint Frequency
        {
            get => frequency;
            set => frequency = value;
        }
        public override uint BaudRate => divisor == 0 ? 0 : frequency / divisor;
        public override Bits StopBits => (control & 0x400) != 0 ? Bits.Two : Bits.One;
        public override Parity ParityBit => Parity.None;
        public long Size => 0x1000;
        private uint CharacterMask => (control & 0x300) == 0 ? 0x7FU : 0xFFU;
        private uint frequency;
        private uint control;
        private uint enable;
        private uint divisor;
        private uint errors;
        private readonly IMachine machine;
        private uint inputGeneration;
        private int pendingInput;
        private TimeInterval nextInput;
    }

    // Windowed counter and reload; a requested system reset is a visible boundary.
    public sealed class HT32Watchdog : HT32Registers
    {
        public HT32Watchdog(IMachine machine) : base(machine)
        {
            Define(0);
            Define(4, 0xFFF);
            Define(8, 0x5FFF);
            Define(0xC);
            Define(0x10);
            Define(0x18);
            timer = new LimitTimer(machine.ClockSource, 32000, this, "watchdog", limit: 0x1000,
                                   workMode: WorkMode.OneShot, eventEnabled: true);
            timer.LimitReached += () =>
            {
                values[0xC] |= 1;
                if ((values[4] & 0x2000) != 0)
                    this.Log(LogLevel.Error, "Unsupported HT32 watchdog system reset");
            };
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0)
                return 0;
            if (offset == 0x10)
                return writeProtected ? 1U : 0U;
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x10)
            {
                writeProtected = (value & 0xFFFF) != 0x35CA;
                return;
            }
            if (offset == 0)
            {
                if ((value & 0xFFFF0001) == 0x5FA00001)
                {
                    if (timer.Enabled && timer.Value > (values[8] & 0xFFF) + 1)
                    {
                        values[0xC] |= 2;
                        if ((values[4] & 0x2000) != 0)
                            this.Log(LogLevel.Error,
                                     "Unsupported HT32 watchdog early reload reset");
                    }
                    else
                    {
                        timer.Value = timer.Limit;
                        timer.Enabled = (values[4] & 0x10000) != 0;
                    }
                }
                return;
            }
            if (offset == 0xC)
            {
                values[offset] &= ~(value & 3);
                return;
            }
            if (!values.ContainsKey(offset))
            {
                this.LogUnhandledWrite(offset, value);
                return;
            }
            if (writeProtected)
                return;
            var previous = values[4];
            base.WriteDoubleWord(offset, value);
            if (offset == 4 || offset == 8)
            {
                timer.Divider = 1UL << (int)((values[8] >> 12) & 7);
                timer.Limit = (values[4] & 0xFFF) + 1;
                if ((previous & 0x10000) == 0)
                    timer.Value = timer.Limit;
                timer.Enabled = (values[4] & 0x10000) != 0;
            }
            if (offset == 0x18 && value != 0)
                this.Log(LogLevel.Error, "Unsupported HT32 watchdog external clock");
        }

        public override void Reset()
        {
            base.Reset();
            timer.Reset();
            writeProtected = false;
        }

        private readonly LimitTimer timer;
        private bool writeProtected;
    }
}
