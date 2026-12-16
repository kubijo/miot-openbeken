// SPDX-License-Identifier: MIT
using System;
using System.Collections.Generic;
using System.IO;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Peripherals.UART;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Only explicitly defined registers are supported; unknown accesses remain
    // warnings.
    public abstract class BL602Registers : IDoubleWordPeripheral, IKnownSize
    {
        protected BL602Registers(IMachine machine)
        {
            Machine = machine;
        }

        public virtual uint ReadDoubleWord(long offset)
        {
            if (Values.TryGetValue(offset, out var value))
            {
                return value;
            }
            this.LogUnhandledRead(offset);
            return 0;
        }

        public virtual void WriteDoubleWord(long offset, uint value)
        {
            if (Values.ContainsKey(offset))
            {
                Values[offset] = value;
                return;
            }
            this.LogUnhandledWrite(offset, value);
        }

        public virtual void Reset()
        {
            foreach (var entry in Defaults)
            {
                Values[entry.Key] = entry.Value;
            }
        }

        public virtual long Size => 0x1000;

        protected void Define(long offset, uint reset = 0)
        {
            Defaults.Add(offset, reset);
            Values.Add(offset, reset);
        }

        protected readonly IMachine Machine;
        protected readonly Dictionary<long, uint> Values = new Dictionary<long, uint>();
        private readonly Dictionary<long, uint> Defaults = new Dictionary<long, uint>();
    }

    // Renode memory is coherent; invalidation requests complete immediately.
    public sealed class BL602Cache : BL602Registers
    {
        public BL602Cache(IMachine machine) : base(machine)
        {
            // The bootloader enables XIP caching before application entry.
            Define(0x0, 1);
            Define(0x10);
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0)
            {
                return (Values[0] & ~8U) | ((Values[0] & 4) << 1);
            }
            return base.ReadDoubleWord(offset);
        }
    }

    // Synthetic, unprogrammed eFuse contents. Load operations finish synchronously.
    public sealed class BL602Efuse : BL602Registers
    {
        public BL602Efuse(IMachine machine) : base(machine)
        {
            for (var offset = 0; offset < 0x80; offset += 4)
            {
                Define(offset);
            }
            Define(0x800, 0x240003);
            Define(0x804);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x800)
            {
                if ((value & 0x18) == 0x18)
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 eFuse programming request");
                    return;
                }
                Values[offset] = (value & ~0x17U) | 3;
                return;
            }
            base.WriteDoubleWord(offset, value);
        }
    }

    // Only the PLL configuration used by RF startup is retained. This does not
    // implement power-down entry or change the fixture's fixed clock sources.
    public sealed class BL602PowerDown : BL602Registers
    {
        public BL602PowerDown(IMachine machine) : base(machine)
        {
            Define(0x400); // clkpll_top_ctrl: crystal frequency selection.
            Define(0x404); // clkpll_pu: radio PLL power selection.
            Define(0x418); // clkpll_sdm: fractional divider.
            Define(0x41C); // clkpll_output_en: RF clock gates/reset.
        }
    }

    // Functional RF calibration interface, inferred from the linked vendor RF
    // library. Samples are synthetic inputs, not a simulation of radio physics.
    // Configuration reset values below are fixture defaults, not silicon claims.
    public sealed class BL602Radio : BL602Registers
    {
        public BL602Radio(IMachine machine) : base(machine)
        {
            foreach (var offset in new long[] {
                         0x004, 0x00C, 0x014, 0x01C, 0x030, 0x048, 0x058, 0x064, 0x06C, 0x070,
                         0x07C, 0x080, 0x084, 0x08C, 0x090, 0x0A0, 0x0A4, 0x0A8, 0x0AC, 0x0B0,
                         0x0B4, 0x0B8, 0x0BC, 0x0C0, 0x0C4, 0x0F0, 0x104, 0x10C, 0x118, 0x11C,
                         0x120, 0x124, 0x128, 0x12C, 0x130, 0x138, 0x13C, 0x140, 0x144, 0x148,
                         0x14C, 0x150, 0x154, 0x158, 0x15C, 0x160, 0x164, 0x168, 0x16C, 0x170,
                         0x180, 0x184, 0x188, 0x18C, 0x190, 0x194, 0x198, 0x19C, 0x1A0, 0x1A4,
                         0x1A8, 0x1AC, 0x1C0, 0x1C4, 0x1C8, 0x1CC, 0x20C, 0x214, 0x218, 0x220,
                         0x228, 0x23C, 0x240, 0x244, 0x264, 0x268, 0x26C, 0x600, 0x60C, 0x618,
                         0x61C, 0x620, 0x624, 0x630, 0x634, 0x638, 0x63C, 0x640, 0x644, 0x648,
                         0x700,
                     })
            {
                Define(offset);
            }
            // Exercise RX offset and RC calibration rather than disabling them.
            Define(0x020, 0x500);
            calibrationTimer = new LimitTimer(
                machine.ClockSource, 1000000, this, "frequency measurement", limit: 8,
                direction: Direction.Ascending, workMode: WorkMode.OneShot, eventEnabled: true);
            calibrationTimer.LimitReached += () =>
            {
                var controlWord = Values[0x0A0] & 0xFF;
                Values[0x0A8] =
                    (Values[0x0A8] & 0xFFFF) |
                    ((uint)Math.Max(0, FrequencyIntercept - FrequencySlope * controlWord) << 16);
                Values[0x0AC] |= 1U << 20;
            };
            sampleTimer = new LimitTimer(machine.ClockSource, 1000000, this, "RF I/Q measurement",
                                         limit: 8, direction: Direction.Ascending,
                                         workMode: WorkMode.OneShot, eventEnabled: true);
            sampleTimer.LimitReached += () =>
            {
                Values[0x620] = (uint)InPhaseSample & 0x1FFFFFF;
                Values[0x624] = (uint)QuadratureSample & 0x1FFFFFF;
                Values[0x618] |= 1U << 28;
            };
        }

        public void SetSamples(int inPhase, int quadrature)
        {
            if (inPhase < -0x1000000 || inPhase > 0xFFFFFF || quadrature < -0x1000000 ||
                quadrature > 0xFFFFFF)
            {
                throw new ArgumentOutOfRangeException("sample",
                                                      "RF samples are signed 25-bit values");
            }
            InPhaseSample = inPhase;
            QuadratureSample = quadrature;
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0x0A4)
            {
                // Synthetic LO amplitude comparator with a midscale crossing.
                return (Values[offset] & ~(1U << 12)) |
                       (((Values[0x0A0] >> 16) & 31) >= 16 ? 1U << 12 : 0);
            }
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x620 || offset == 0x624)
            {
                this.LogUnhandledWrite(offset, value);
                return;
            }
            if (offset == 0x618)
            {
                var rising = (value & (1U << 29)) != 0 && (Values[offset] & (1U << 29)) == 0;
                Values[offset] = (value & ~(1U << 28)) | (Values[offset] & (1U << 28));
                if ((value & (1U << 29)) == 0)
                {
                    sampleTimer.Enabled = false;
                    Values[offset] &= ~(1U << 28);
                }
                else if (rising)
                {
                    Values[offset] &= ~(1U << 28);
                    sampleTimer.Value = 0;
                    sampleTimer.Enabled = true;
                }
                return;
            }
            if (offset == 0x0A8)
            {
                // Frequency divider is writable; measured count is read-only.
                Values[offset] = (Values[offset] & 0xFFFF0000) | (value & 0xFFFF);
                return;
            }
            if (offset == 0x0AC)
            {
                var rising = (value & 16) != 0 && (Values[offset] & 16) == 0;
                Values[offset] = (value & ~(1U << 20)) | (Values[offset] & (1U << 20));
                if ((value & 16) == 0)
                {
                    calibrationTimer.Enabled = false;
                    Values[offset] &= ~(1U << 20);
                }
                else if (rising)
                {
                    Values[offset] &= ~(1U << 20);
                    calibrationTimer.Value = 0;
                    calibrationTimer.Enabled = true;
                }
                return;
            }
            base.WriteDoubleWord(offset, value);
        }

        public override void Reset()
        {
            base.Reset();
            calibrationTimer.Reset();
            sampleTimer.Reset();
            InPhaseSample = QuadratureSample = 0;
        }

        // A monotonic fixture response spanning the SDK's 40 MHz count table.
        private const int FrequencyIntercept = 48000;
        private const int FrequencySlope = 40;
        private readonly LimitTimer calibrationTimer;
        private readonly LimitTimer sampleTimer;
        private int InPhaseSample;
        private int QuadratureSample;
    }

    // Watchdog subset of the TIMER block. General-purpose timers and alternate
    // watchdog clock sources stay unsupported. Reset expiry is reported because
    // this fixture does not model a subsequent boot-ROM handoff.
    public sealed class BL602Watchdog : BL602Registers
    {
        public BL602Watchdog(IMachine machine) : base(machine)
        {
            IRQ = new GPIO();
            Define(0);
            Define(0x64);
            Define(0x68, 0xFFFF);
            Define(0x70);
            Define(0xBC);
            timer = new LimitTimer(machine.ClockSource, 32000, this, "watchdog", limit: 0xFFFF,
                                   direction: Direction.Ascending, workMode: WorkMode.OneShot,
                                   eventEnabled: true);
            timer.LimitReached += Expire;
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0x6C)
                return (uint)timer.Value;
            if (offset == 0x80 || offset == 0x98 || offset == 0x9C || offset == 0xA0)
                return 0;
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x9C)
            {
                firstKey = (value & 0xFFFF) == 0xBABA;
                unlocked = false;
                return;
            }
            if (offset == 0xA0)
            {
                unlocked = firstKey && (value & 0xFFFF) == 0xEB10;
                firstKey = false;
                return;
            }
            if (offset == 0 || offset == 0xBC)
            {
                var mask = offset == 0 ? 0x300U : 0xFF000000U;
                if ((value & ~mask) != 0)
                {
                    this.Log(LogLevel.Error,
                             "Unsupported BL602 general-purpose timer configuration");
                    return;
                }
                Values[offset] = value;
                Configure();
                return;
            }
            if (offset == 0x64 || offset == 0x68 || offset == 0x70 || offset == 0x80 ||
                offset == 0x98)
            {
                if (!unlocked)
                    return;
                unlocked = false;
                if (offset == 0x98)
                {
                    if ((value & 1) != 0)
                        timer.Value = 0;
                }
                else if (offset == 0x80)
                {
                    if ((value & 1) != 0)
                        IRQ.Unset();
                    return;
                }
                else
                    Values[offset] = value & (offset == 0x64 ? 3U : offset == 0x68 ? 0xFFFFU : 1U);
                Configure();
                return;
            }
            this.LogUnhandledWrite(offset, value);
        }

        private void Configure()
        {
            timer.Enabled = false;
            if ((Values[0x64] & 1) == 0)
                return;
            if (((Values[0] >> 8) & 3) != 1 || Values[0x68] == 0)
            {
                this.Log(LogLevel.Error, "Unsupported BL602 watchdog clock or zero match value");
                return;
            }
            timer.Divider = (Values[0xBC] >> 24) + 1UL;
            if (timer.Value >= Values[0x68])
            {
                Expire();
                return;
            }
            timer.Limit = Values[0x68];
            timer.Enabled = true;
        }

        private void Expire()
        {
            timer.Enabled = false;
            if ((Values[0x64] & 2) == 0)
                IRQ.Set();
            else
            {
                Values[0x70] = 1;
                this.Log(LogLevel.Error, "Unsupported BL602 watchdog system reset request");
            }
        }

        public override void Reset()
        {
            base.Reset();
            timer.Reset();
            unlocked = firstKey = false;
            IRQ.Unset();
        }

        public override long Size => 0x100;
        public GPIO IRQ { get; }
        private readonly LimitTimer timer;
        private bool unlocked, firstKey;
    }

    // Wi-Fi subsystem configuration and interrupt masks. Event sources
    // are not synthesized here; unknown status and trigger accesses stay visible.
    public sealed class BL602WifiSystem : BL602Registers
    {
        public BL602WifiSystem(IMachine machine) : base(machine)
        {
            IRQ = new GPIO();
            Define(0x68);    // sysctrl clock configuration.
            Define(0x84);    // CPU idle indication to the Wi-Fi subsystem.
            Define(0xE0);    // sysctrl Wi-Fi clock gates.
            Define(0x10010); // Internal interrupt enable, low word.
            Define(0x10014); // Internal interrupt enable, high word.
            Define(0x20004); // Wi-Fi clock divider configuration.
        }

        public void SetInterrupt(int index, bool level)
        {
            if (index < 0 || index >= 64)
                throw new ArgumentOutOfRangeException("index");
            var bit = 1UL << index;
            pending = level ? pending | bit : pending & ~bit;
            UpdateInterrupt();
        }

        public override uint ReadDoubleWord(long offset)
        {
            var active = pending & ((ulong)Values[0x10014] << 32 | Values[0x10010]);
            if (offset == 0x10000)
                return (uint)active;
            if (offset == 0x10004)
                return (uint)(active >> 32);
            if (offset == 0x10040)
            {
                for (var index = 0; index < 64; ++index)
                    if ((active & (1UL << index)) != 0)
                        return (uint)index;
                return 0;
            }
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x10010 || offset == 0x10014)
            {
                Values[offset] |= value;
                UpdateInterrupt();
                return;
            }
            base.WriteDoubleWord(offset, value);
        }

        private void UpdateInterrupt() => IRQ.Set((pending & ((ulong)Values[0x10014] << 32 |
                                                              Values[0x10010])) != 0);

        public override void Reset()
        {
            base.Reset();
            pending = 0;
            UpdateInterrupt();
        }

        public override long Size => 0x30000;
        public GPIO IRQ { get; }
        private ulong pending;
    }

    // Bidirectional hardware IPC mailboxes. The SDK runs both peers on the same
    // CPU; this transports their actual shared-memory notifications, not replies.
    public sealed class BL602WifiIpc : BL602Registers
    {
        public BL602WifiIpc(IMachine machine, BL602WifiSystem interrupts) : base(machine)
        {
            this.interrupts = interrupts;
            HostIRQ = new GPIO();
            Define(0x114); // Two-bit interrupt routing per embedded-side source.
            Define(0x118);
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0x140)
                return 0x49504332; // IPC2 hardware identification.
            if (offset == 4)
                return hostPending;
            if (offset == 0x104)
                return embeddedPending;
            if (offset == 0x1C)
                return hostPending & hostMask;
            if (offset == 0x11C)
                return embeddedPending & embeddedMask;
            if (offset == 0xC || offset == 0x10)
                return hostMask;
            if (offset == 0x10C || offset == 0x110)
                return embeddedMask;
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            switch (offset)
            {
            case 0:
                embeddedPending |= value;
                break;
            case 0x100:
                hostPending |= value;
                break;
            case 8:
                hostPending &= ~value;
                break;
            case 0x108:
                embeddedPending &= ~value;
                break;
            case 0xC:
                hostMask |= value;
                break;
            case 0x10:
                hostMask &= ~value;
                break;
            case 0x10C:
                embeddedMask |= value;
                break;
            case 0x110:
                embeddedMask &= ~value;
                break;
            default:
                base.WriteDoubleWord(offset, value);
                break;
            }
            UpdateInterrupts();
        }

        private void UpdateInterrupts()
        {
            HostIRQ.Set((hostPending & hostMask) != 0);
            var lines = new bool[4];
            var active = embeddedPending & embeddedMask;
            for (var bit = 0; bit < 32; ++bit)
            {
                if ((active & (1U << bit)) == 0)
                    continue;
                var route = Values[bit < 16 ? 0x114 : 0x118] >> ((bit % 16) * 2) & 3;
                lines[route] = true;
            }
            for (var line = 0; line < 4; ++line)
                interrupts.SetInterrupt(60 + line, lines[line]);
        }

        public override void Reset()
        {
            base.Reset();
            hostPending = embeddedPending = hostMask = embeddedMask = 0;
            UpdateInterrupts();
        }

        public GPIO HostIRQ { get; }
        private readonly BL602WifiSystem interrupts;
        private uint hostPending, embeddedPending, hostMask, embeddedMask;
    }

    // No packets have completed on an idle DMA engine. Transfer commands remain
    // unsupported instead of manufacturing successful packet transmissions.
    public sealed class BL602WifiDma : BL602Registers
    {
        public BL602WifiDma(IMachine machine) : base(machine)
        {
            for (var offset = 0x80; offset <= 0x90; offset += 4)
                Define(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            this.Log(LogLevel.Error, "Unsupported BL602 Wi-Fi DMA write at 0x{0:X}", offset);
        }
    }

    // The MAC startup interface. It has no over-the-air packet peer. Only known
    // configuration registers are retained; active operations need explicit models.
    public sealed class BL602Mac : BL602Registers
    {
        public BL602Mac(IMachine machine, BL602WifiSystem interrupts) : base(machine)
        {
            this.interrupts = interrupts;
            foreach (var offset in new long[] {
                         0x004,  0x008,  0x00C,  0x04C,  0x054,  0x060,  0x064,  0x09C,
                         0x0A0,  0x0E8,  0x0EC,  0x0F0,  0x0F4,  0x0F8,  0x104,  0x114,
                         0x13C,  0x144,  0x150,  0x200,  0x204,  0x208,  0x20C,  0x210,
                         0x224,  0x310,  0x510,  0x8074, 0x8080, 0x038,  0x806C, 0x8070,
                         0x8084, 0x8088, 0x808C, 0x8180, 0x81B8, 0x81BC,
                     })
                Define(offset);
            Define(0x0E4, 40);        // Fixed fixture MAC clock in MHz.
            Define(0x0D8, 12U << 24); // Fixture station-key index limit; crypto is unsupported.
            Define(0x400);            // MAC clock control.
            Define(0x404);            // MAC clock frequency/dividers.
            Define(0x8050);           // Software reset request/completion.
            resetTimer = new LimitTimer(machine.ClockSource, 1000000, this, "MAC reset", limit: 2,
                                        direction: Direction.Ascending, workMode: WorkMode.OneShot,
                                        eventEnabled: true);
            resetTimer.LimitReached += ResetMac;
            stateTimer = new LimitTimer(machine.ClockSource, 1000000, this, "MAC idle transition",
                                        limit: 2, direction: Direction.Ascending,
                                        workMode: WorkMode.OneShot, eventEnabled: true);
            stateTimer.LimitReached += () =>
            {
                Values[0x038] = 0;
                Values[0x806C] |= 4; // IDLE transition complete.
                UpdateInterrupts();
            };
            microseconds = new LimitTimer(
                machine.ClockSource, 1000000, this, "MAC microsecond clock", limit: 1UL << 32,
                direction: Direction.Ascending, workMode: WorkMode.Periodic, enabled: true);
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0x120)
                return (uint)microseconds.Value;
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x038)
            {
                var requested = (value >> 4) & 15;
                if ((value & ~0xF0U) != 0 || (requested != 0 && requested != 3))
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 MAC state request");
                    return;
                }
                stateTimer.Enabled = false;
                if (requested == 3)
                    Values[offset] = 0x33;
                else if ((Values[offset] & 15) != 0)
                {
                    Values[offset] &= 15;
                    stateTimer.Value = 0;
                    stateTimer.Enabled = true;
                }
                return;
            }
            if (offset == 0x8070)
            {
                Values[0x806C] &= ~value;
                UpdateInterrupts();
                return;
            }
            if (offset == 0x8088)
            {
                Values[0x8084] &= ~value;
                return;
            }
            if (offset == 0x806C || offset == 0x8084)
            {
                this.LogUnhandledWrite(offset, value);
                return;
            }
            if (offset == 0x8074)
            {
                Values[offset] = value;
                UpdateInterrupts();
                return;
            }
            if (offset == 0x8180)
            {
                // Load RX header/payload descriptor pointers. No frame has
                // arrived, so an idle receive engine performs no memory writes.
                if ((value & ~0x0C000000U) != 0)
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 MAC RX command");
                    return;
                }
                foreach (var entry in new[] { 0x81B8, 0x81BC })
                {
                    if ((value & (entry == 0x81B8 ? 1U << 26 : 1U << 27)) == 0)
                        continue;
                    var pointer = Values[entry];
                    var size = entry == 0x81B8 ? 24U : 52U;
                    if ((pointer & 3) != 0 || pointer < 0x42008000 || pointer > 0x4204C000 - size)
                        this.Log(LogLevel.Error, "Unsupported BL602 MAC RX descriptor address");
                }
                return;
            }
            if (offset == 0x0D8)
            {
                Values[offset] = (Values[offset] & 0xFF000000) | (value & 0xFFFFFF);
                return;
            }
            if (offset == 0x8050)
            {
                if ((value & ~1U) != 0)
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 MAC reset mode");
                    return;
                }
                Values[offset] = value;
                resetTimer.Enabled = false;
                resetTimer.Value = 0;
                resetTimer.Enabled = value != 0;
                return;
            }
            base.WriteDoubleWord(offset, value);
        }

        public override void Reset()
        {
            ResetMac();
            resetTimer.Reset();
            microseconds.Reset();
        }

        private void ResetMac()
        {
            base.Reset();
            stateTimer.Reset();
            UpdateInterrupts();
        }

        private void UpdateInterrupts() => interrupts.SetInterrupt(54, (Values[0x806C] &
                                                                        Values[0x8074]) != 0);

        public override long Size => 0x10000;
        private readonly LimitTimer resetTimer;
        private readonly LimitTimer microseconds;
        private readonly LimitTimer stateTimer;
        private readonly BL602WifiSystem interrupts;
    }

    // RF startup configures digital filter coefficients here. Packet processing
    // and the MAC are separate interfaces and are not implemented by this model.
    public sealed class BL602Phy : BL602Registers
    {
        public BL602Phy(IMachine machine) : base(machine)
        {
            Define(0, 0x111); // One TX/RX chain and one spatial stream in the fixture.
            foreach (var offset in new long[] {
                         0x800,  0x818,  0x81C,  0x820,  0x824,  0x830,  0x834,  0x838,  0x83C,
                         0x858,  0x860,  0x874,  0x888,  0x88C,  0x898,  0x89C,  0x3024, 0xB004,
                         0xB340, 0xB344, 0xB348, 0xB364, 0xB368, 0xB36C, 0xB370, 0xB380, 0xB384,
                         0xB388, 0xB38C, 0xB390, 0xB394, 0xB398, 0xB3A0, 0xB3A4, 0xB3BC, 0xB3C0,
                         0xB3C4, 0xB414, 0xB500, 0xC020, 0xC040, 0xC044, 0xC080, 0xC084, 0xC088,
                         0xC814, 0xC82C, 0xC830, 0xC838, 0xC83C, 0xC840,
                     })
                Define(offset);
            Define(0xC218);
            Define(0x3030);
            Define(0x3034);
            Define(0x3038);
            Define(0x303C);
            Define(0x3040);
        }

        public override long Size => 0x10000;

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0x89C)
            {
                // Clear modem interrupt latches; this fixture has no RX frames.
                Values[offset] = 0;
                return;
            }
            if (offset == 0)
            {
                this.LogUnhandledWrite(offset, value);
                return;
            }
            base.WriteDoubleWord(offset, value);
        }
    }

    public sealed class BL602Hibernate : BL602Registers
    {
        public BL602Hibernate(IMachine machine) : base(machine)
        {
            Define(0x14); // Pad input / Schmitt configuration.
            Define(0x30); // UART clock source selection.
            // hbn_rsv2: boot-ROM flash pin selection and identification cache.
            Define(0x108);
            Define(0x808, 3);       // AON SoC/radio power controls; analog behavior is not modeled.
            Define(0x814);          // RF analog supply voltage selection.
            Define(0x880, 0x20137); // AON RF power controls; analog behavior is not modeled.
            Define(0x884);          // AON RF crystal load capacitance configuration.
            Define(0x90C, 0xF78);   // GPADC command.
            Define(0x910, 0xC0002); // GPADC configuration 1.
            Define(0x914, 0x19100); // GPADC configuration 2.
            for (var offset = 0x918; offset <= 0x924; offset += 4)
            {
                Define(offset, 0x1EF7BDEF); // Documented scan-channel reset fields.
            }
            Define(0x938); // GPADC offset calibration.
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            base.WriteDoubleWord(offset, value);
            if (offset >= 0x90C && offset <= 0x938)
            {
                AdcConfigurationChanged?.Invoke();
            }
        }

        internal uint AdcValue(long offset) => Values[offset];
        internal event Action AdcConfigurationChanged;
    }

    // Functional ADC scan/FIFO using explicit synthetic input samples. No analog
    // voltage, temperature calibration, or acquisition waveforms are simulated.
    public sealed class BL602Adc : BL602Registers
    {
        public BL602Adc(IMachine machine, BL602Hibernate aon, BL602Global glb) : base(machine)
        {
            this.aon = aon;
            this.glb = glb;
            Define(0);
            IRQ = new GPIO();
            timer = new LimitTimer(machine.ClockSource, 96000000, this, "adc-sample",
                                   workMode: WorkMode.Periodic, eventEnabled: true);
            timer.LimitReached += Convert;
            aon.AdcConfigurationChanged += Configure;
            glb.AdcClockChanged += Configure;
        }

        public void SetSample(int channel, uint sample)
        {
            if (channel < 0 || channel >= samples.Length || sample > ushort.MaxValue)
            {
                throw new ArgumentOutOfRangeException();
            }
            samples[channel] = sample;
        }

        private void Configure()
        {
            timer.Enabled = false;
            var command = aon.AdcValue(0x90C);
            if ((command & 4) != 0)
            {
                fifo.Clear();
                status = 0;
                scanIndex = 0;
                UpdateInterrupts();
                return;
            }
            if ((command & 3) != 3 || (glb.AdcClock & 0x100) == 0)
            {
                return;
            }
            var config = aon.AdcValue(0x910);
            var resolution = (config >> 2) & 7;
            if (resolution > 4 || ((config >> 21) & 15) >= 12)
            {
                this.Log(LogLevel.Error, "Unsupported BL602 ADC resolution or scan length");
                return;
            }
            var averages = new[] { 1UL, 16UL, 64UL, 128UL, 256UL };
            // SDK ADC timing: twenty ADC clocks per conversion, then averaging.
            timer.Frequency = (glb.AdcClock & 0x80) != 0 ? 40000000UL : 96000000UL;
            timer.Limit = ((glb.AdcClock & 63) + 1) * 20 * averages[resolution];
            timer.ResetValue();
            timer.Enabled = true;
        }

        private void Convert()
        {
            var command = aon.AdcValue(0x90C);
            var config = aon.AdcValue(0x910);
            var scan = (config & 0x2000000) != 0;
            var count = scan ? (int)((config >> 21) & 15) + 1 : 1;
            scanIndex %= count;
            var positive =
                scan ? (aon.AdcValue(0x918 + (scanIndex / 6) * 4) >> ((scanIndex % 6) * 5)) & 31
                     : (command >> 8) & 31;
            var negative =
                scan ? (aon.AdcValue(0x920 + (scanIndex / 6) * 4) >> ((scanIndex % 6) * 5)) & 31
                     : (command >> 3) & 31;
            if (positive >= samples.Length || negative != 23 || (aon.AdcValue(0x914) & 4) != 0)
            {
                timer.Enabled = false;
                this.Log(LogLevel.Error,
                         "Unsupported BL602 ADC channel or differential conversion");
                return;
            }
            if (fifo.Count == 32)
            {
                status |= 0x20;
            }
            else
            {
                fifo.Enqueue((positive << 21) | (negative << 16) | samples[positive]);
                if (fifo.Count >= Threshold)
                {
                    status |= 0x10;
                }
            }
            scanIndex = (scanIndex + 1) % count;
            if (scanIndex == 0 && (config & 2) == 0)
            {
                timer.Enabled = false;
            }
            UpdateInterrupts();
            if (DmaRequest)
            {
                DataAvailable?.Invoke();
            }
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0)
            {
                return Values[0] | status | ((uint)fifo.Count << 16) | (fifo.Count > 0 ? 4U : 0) |
                       (fifo.Count == 32 ? 8U : 0);
            }
            if (offset == 4)
            {
                if (fifo.Count == 0)
                {
                    status |= 0x40;
                    UpdateInterrupts();
                    return 0;
                }
                return fifo.Dequeue();
            }
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 0)
            {
                Values[0] = value & 0xC07001U;
                status &= ~((value >> 4) & 0x70U);
                if ((value & 2) != 0)
                {
                    fifo.Clear();
                }
                UpdateInterrupts();
                if (DmaRequest)
                {
                    DataAvailable?.Invoke();
                }
                return;
            }
            base.WriteDoubleWord(offset, value);
        }

        public override void Reset()
        {
            base.Reset();
            timer.Reset();
            fifo.Clear();
            Array.Clear(samples, 0, samples.Length);
            status = 0;
            scanIndex = 0;
            UpdateInterrupts();
        }

        private void UpdateInterrupts() => IRQ.Set((status & ~(Values[0] >> 8) & 0x70) != 0);
        private int Threshold => new[] { 1, 4, 8, 16 }[(Values[0] >> 22) & 3];
        internal bool DmaRequest => (Values[0] & 1) != 0 && fifo.Count >= Threshold;
        internal event Action DataAvailable;
        public GPIO IRQ { get; }
        private readonly BL602Hibernate aon;
        private readonly BL602Global glb;
        private readonly LimitTimer timer;
        private readonly Queue<uint> fifo = new Queue<uint>();
        private readonly uint[] samples = new uint[24];
        private uint status;
        private int scanIndex;
    }

    // Configuration storage for the early UART clock and pinmux setup.
    // Clocks are functional rather than cycle-accurate; external GPIO is not
    // modeled.
    public sealed class BL602Global : BL602Registers
    {
        public BL602Global(IMachine machine) : base(machine)
        {
            Define(0x0);
            Define(0x4);
            Define(0x8);
            Define(0x18); // Security-engine clock selection.
            Define(0x14);
            Define(0x20, 0xFF);  // Master clock gates; timing remains functional.
            Define(0x7C);        // Exchange-memory selection; application reserves no BLE memory.
            Define(0xA4, 0x102); // GPADC source clock controls.
            Define(0xC0);
            for (var offset = 0x100; offset <= 0x138; offset += 4)
            {
                Define(offset);
            }
            Define(0x190);
            Define(0xFFC); // SDK bus-clock gating during divider changes.
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            base.WriteDoubleWord(offset, value);
            if (offset == 0xA4)
            {
                AdcClockChanged?.Invoke();
            }
        }

        internal uint AdcClock => Values[0xA4];
        internal event Action AdcClockChanged;
    }

    // ADC peripheral-to-memory DMA, including the SDK's circular linked lists.
    // Other peripherals, memory copies, and bus timing remain unsupported.
    public sealed class BL602Dma : BL602Registers
    {
        public BL602Dma(IMachine machine, BL602Adc adc) : base(machine)
        {
            this.adc = adc;
            IRQ = new GPIO();
            Define(0x30);
            for (var channel = 0; channel < 4; channel++)
            {
                for (var offset = 0x100; offset <= 0x110; offset += 4)
                {
                    Define(offset + channel * 0x100);
                }
            }
            adc.DataAvailable += Transfer;
        }

        public override uint ReadDoubleWord(long offset)
        {
            switch (offset)
            {
            case 0:
                return Masked(completed, 0x8000) | Masked(errors, 0x4000);
            case 4:
                return Masked(completed, 0x8000);
            case 8:
            case 0x10:
                return 0;
            case 0xC:
                return Masked(errors, 0x4000);
            case 0x14:
                return completed;
            case 0x18:
                return errors;
            case 0x1C:
                uint enabled = 0;
                for (var channel = 0; channel < 4; channel++)
                {
                    enabled |= (Values[0x110 + channel * 0x100] & 1) << channel;
                }
                return enabled;
            }
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset == 8 || offset == 0x10)
            {
                if (offset == 8)
                    completed &= ~value;
                else
                    errors &= ~value;
                UpdateInterrupts();
                return;
            }
            base.WriteDoubleWord(offset, value);
            UpdateInterrupts();
            Transfer();
        }

        private uint Masked(uint pending, uint mask)
        {
            uint result = 0;
            for (var channel = 0; channel < 4; channel++)
            {
                if ((Values[0x110 + channel * 0x100] & mask) == 0)
                    result |= pending & (1U << channel);
            }
            return result;
        }

        private void UpdateInterrupts() => IRQ.Set((Masked(completed, 0x8000) |
                                                    Masked(errors, 0x4000)) != 0);

        private static bool IsRam(uint address, uint size = 4) =>
            (address & 3) == 0 && address >= 0x42008000 && address <= 0x4204C000 - size;

        private void Transfer()
        {
            if ((Values[0x30] & 1) == 0)
                return;
            var bus = Machine.GetSystemBus(this);
            for (var channel = 0; channel < 4; channel++)
            {
                var start = 0x100 + channel * 0x100;
                while ((Values[start + 0x10] & 1) != 0)
                {
                    var config = Values[start + 0x10];
                    if ((config & 0x40000) != 0)
                        break;
                    var control = Values[start + 0xC];
                    var destination = Values[start + 4];
                    var length = control & 0xFFF;
                    if ((config & 0x3FFF) != (1U | (22U << 1) | (2U << 11)) ||
                        Values[start] != 0x40002004 || (control & 0x3F000) != 0 ||
                        (control & 0x0CFC0000) != (2U << 18 | 2U << 21 | 1U << 27) ||
                        !IsRam(destination) || length == 0)
                    {
                        Fail(channel, "Unsupported BL602 DMA transfer");
                        break;
                    }
                    if (!adc.DmaRequest)
                        break;
                    bus.WriteDoubleWord(destination, adc.ReadDoubleWord(4));
                    Values[start + 4] = destination + 4;
                    Values[start + 0xC] = (control & ~0xFFFU) | (length - 1);
                    if (length != 1)
                        continue;
                    if ((control & 0x80000000) != 0)
                        completed |= 1U << channel;
                    var next = Values[start + 8];
                    if (next == 0)
                    {
                        Values[start + 0x10] &= ~1U;
                    }
                    else if (IsRam(next, 16))
                    {
                        for (var offset = 0; offset < 16; offset += 4)
                            Values[start + offset] = bus.ReadDoubleWord(next + (uint)offset);
                    }
                    else
                    {
                        Fail(channel, "Unsupported BL602 DMA descriptor address");
                        break;
                    }
                    UpdateInterrupts();
                }
            }
        }

        private void Fail(int channel, string message)
        {
            Values[0x110 + channel * 0x100] &= ~1U;
            errors |= 1U << channel;
            UpdateInterrupts();
            this.Log(LogLevel.Error, message);
        }

        public override void Reset()
        {
            base.Reset();
            completed = errors = 0;
            UpdateInterrupts();
        }

        public GPIO IRQ { get; }
        private readonly BL602Adc adc;
        private uint completed, errors;
    }

    // Initialization controls and deterministic test entropy only. Crypto
    // operations remain unsupported rather than returning fabricated results.
    public sealed class BL602Security : BL602Registers
    {
        public BL602Security(IMachine machine) : base(machine)
        {
            Define(0);
            Define(0x100);
            Define(0x148);
            Define(0x200, 0x800);
            for (var offset = 0x208; offset <= 0x224; offset += 4)
            {
                Define(offset);
            }
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if ((offset == 0 || offset == 0x100) && (value & 2) != 0)
            {
                this.Log(LogLevel.Error, "Unsupported BL602 cryptographic operation");
                return;
            }
            if (offset == 0x200)
            {
                if ((value & 2) != 0)
                {
                    if ((value & 4) == 0)
                    {
                        this.Log(LogLevel.Error, "Unsupported BL602 TRNG trigger while disabled");
                        return;
                    }
                    for (var destination = 0x208; destination <= 0x224; destination += 4)
                    {
                        entropy ^= entropy << 13;
                        entropy ^= entropy >> 17;
                        entropy ^= entropy << 5;
                        Values[destination] = entropy;
                    }
                }
                if ((value & 8) != 0)
                {
                    for (var destination = 0x208; destination <= 0x224; destination += 4)
                    {
                        Values[destination] = 0;
                    }
                }
                Values[offset] = value & ~0x70BU;
                return;
            }
            base.WriteDoubleWord(offset, value);
        }

        public override void Reset()
        {
            base.Reset();
            entropy = 0x6B8B4567;
        }
        private uint entropy = 0x6B8B4567;
    }

    // The E24 SDK uses the pre-standard CLIC layout and mtvec mode 2 for
    // non-vectored CLIC delivery. Renode uses interleaved registers and mode 3.
    // Adapt those encodings while retaining Renode's interrupt arbitration.
    public sealed class BL602InterruptController : CoreLocalInterruptController,
                                                   IBytePeripheral,
                                                   IDoubleWordPeripheral,
                                                   IKnownSize
    {
        public BL602InterruptController(IMachine machine, RiscV32 cpu)
            : base(machine, cpu, numberOfInterrupts: 128, machineLevelBits: 0, modeBits: 0,
                   interruptInputControlBits: 4)
        {
            this.machine = machine;
            this.cpu = cpu;
            cpu.RegisterCSR(0x305,
                            () => (cpu.MTVEC.RawValue & 3) == 3 ? (cpu.MTVEC.RawValue & ~3UL) | 2
                                                                : cpu.MTVEC.RawValue,
                            value =>
                            {
                                var mode = value & 3;
                                if (mode == 3)
                                {
                                    this.Log(LogLevel.Error,
                                             "Unsupported BL602 vectored CLIC mode");
                                    return;
                                }
                                cpu.MTVEC = mode == 2 ? (value & ~3UL) | 3 : value;
                            },
                            "bl602_mtvec");
        }

        public void ObserveScheduler()
        {
            cpu.AddHook(SymbolEntry("assert_err"),
                        (_, __) => this.Log(
                            LogLevel.Error, "Firmware assertion: expression 0x{0:X}; line {1}",
                            cpu.GetRegister(10).RawValue, cpu.GetRegister(12).RawValue));
            tickAddress = SymbolEntry("xTickCount");
            cpu.AddHook(SymbolEntry("xPortStartFirstTask"),
                        (_, __) => this.Log(LogLevel.Info, "Scheduler first-task dispatch"));
            cpu.AddHook(
                SymbolEntry("xTaskIncrementTick"),
                (_, __) =>
                {
                    TimerInterrupts++;
                    var cause = cpu.MCAUSE.RawValue & 0x807FFFFF;
                    if (cause != 0x80000007)
                    {
                        this.Log(LogLevel.Error, "Unsupported BL602 tick cause 0x{0:X}", cause);
                    }
                    this.Log(TimerInterrupts <= 6 ? LogLevel.Info : LogLevel.Debug,
                             "Scheduler timer interrupt {0}; tick {1}", TimerInterrupts, TickCount);
                });
            cpu.AddHook(SymbolEntry("vTaskSwitchContext"),
                        (_, __) =>
                        {
                            ContextSwitches++;
                            this.Log(ContextSwitches <= 10 ? LogLevel.Info : LogLevel.Debug,
                                     "Scheduler context switch {0}", ContextSwitches);
                        });
            foreach (var name in new[] { "aos_loop_proc", "app_main_entry", "prvIdleTask",
                                         "prvTimerTask" })
            {
                var taskName = name;
                cpu.AddHook(SymbolEntry(name), (_, __) =>
                                               {
                                                   TaskEntries++;
                                                   this.Log(LogLevel.Info,
                                                            "Scheduler task: {0}; SP 0x{1:X}",
                                                            taskName, cpu.SP.RawValue);
                                               });
            }
            foreach (var name in new[] { "rfc_init", "rf_pri_fcal", "rf_pri_lo_acal",
                                         "rf_pri_roscal", "rf_pri_rccal", "rf_pri_txcal",
                                         "mpif_clk_init", "bl_init", "Main_Init", "MIoT_Init" })
            {
                var entryName = name;
                cpu.AddHook(SymbolEntry(name),
                            (_, __) => this.Log(LogLevel.Info, "Firmware entry: {0}", entryName));
            }
            foreach (var name in new[] { "rfc_init", "Main_Init" })
            {
                var entryName = name;
                cpu.AddHook(SymbolEntry(name),
                            (_, __) =>
                            {
                                cpu.AddHook(cpu.GetRegister(1).RawValue,
                                            (___, ____) => this.Log(
                                                LogLevel.Info, "Firmware return: {0}", entryName));
                            });
            }
        }

        private ulong SymbolEntry(string name)
        {
            if (!machine.GetSystemBus(this).TryGetAllSymbolAddresses(name, out var addresses))
            {
                throw new ArgumentException("Missing scheduler symbol: " + name);
            }
            // Internal assembly labels can split a function's Renode symbol range.
            var entry = ulong.MaxValue;
            foreach (var address in addresses)
            {
                entry = Math.Min(entry, address);
            }
            return entry;
        }

        public uint TickCount => machine.GetSystemBus(this).ReadDoubleWord(tickAddress);
        public int ChannelValue(int index)
        {
            if (index < 0 || index >= 64)
                throw new ArgumentOutOfRangeException("index");
            return unchecked((int)machine.GetSystemBus(this).ReadDoubleWord(
                SymbolEntry("g_channelValues") + (ulong)index * 4));
        }
        public int TimerInterrupts { get; private set; }
        public int ContextSwitches { get; private set; }
        public int TaskEntries { get; private set; }

        public new byte ReadByte(long offset)
        {
            if (offset >= 0 && offset < 128)
            {
                return base.ReadByte(0x1000 + 4 * offset);
            }
            if (offset >= 0x400 && offset < 0x480)
            {
                return base.ReadByte(0x1001 + 4 * (offset - 0x400));
            }
            if (offset >= 0x800 && offset < 0x880)
            {
                return base.ReadByte(0x1003 + 4 * (offset - 0x800));
            }
            this.LogUnhandledRead(offset);
            return 0;
        }

        public new void WriteByte(long offset, byte value)
        {
            if (offset >= 0 && offset < 128)
            {
                base.WriteByte(0x1000 + 4 * offset, value);
                return;
            }
            if (offset >= 0x400 && offset < 0x480)
            {
                base.WriteByte(0x1001 + 4 * (offset - 0x400), value);
                return;
            }
            if (offset >= 0x800 && offset < 0x880)
            {
                base.WriteByte(0x1003 + 4 * (offset - 0x800), value);
                return;
            }
            this.LogUnhandledWrite(offset, value);
        }

        public new uint ReadDoubleWord(long offset)
        {
            return (uint)(ReadByte(offset) | ReadByte(offset + 1) << 8 |
                          ReadByte(offset + 2) << 16 | ReadByte(offset + 3) << 24);
        }

        public new void WriteDoubleWord(long offset, uint value)
        {
            for (var i = 0; i < 4; i++)
            {
                WriteByte(offset + i, (byte)(value >> (8 * i)));
            }
        }

        public long Size => 0x1000;
        private ulong tickAddress;
        private readonly IMachine machine;
        private readonly RiscV32 cpu;
    }

    // Byte-level UART with synchronous TX, a bounded RX FIFO, and level IRQs.
    // RX idle time uses the configured bit period; wire timing is not modeled.
    public sealed class BL602Uart : UARTBase, IDoubleWordPeripheral, IBytePeripheral, IKnownSize
    {
        public BL602Uart(IMachine machine, ulong inputClockFrequency = 40000000) : base(machine)
        {
            this.inputClockFrequency = inputClockFrequency;
            IRQ = new GPIO();
            receiveTimeout =
                new LimitTimer(machine.ClockSource, inputClockFrequency, this, "rx-idle",
                               workMode: WorkMode.OneShot, eventEnabled: true);
            receiveTimeout.LimitReached += () =>
            {
                lock (innerLock)
                {
                    if (IsReceiveEnabled && Count > 0)
                    {
                        latchedInterrupts |= 0x10;
                        UpdateInterrupts();
                    }
                }
            };
            Reset();
        }

        public uint ReadDoubleWord(long offset)
        {
            lock (innerLock)
            {
                return ReadRegister(offset);
            }
        }

        private uint ReadRegister(long offset)
        {
            switch (offset)
            {
            case 0x20:
                return InterruptStatus;
            case 0x28:
                return 0; // Write-one-to-clear strobes.
            case 0x30:
                return 0; // Synchronous TX is always idle.
            case 0x84:
                return values[0x84] | FifoCapacity | ((uint)Count << 8);
            case 0x8C:
                if (TryGetCharacter(out var value))
                {
                    UpdateInterrupts();
                    return value;
                }
                values[0x80] |= 0x80; // RX underflow.
                UpdateInterrupts();
                this.Log(LogLevel.Warning, "BL602 UART read from empty FIFO");
                return 0;
            }
            if (values.TryGetValue(offset, out var stored))
            {
                return stored;
            }
            this.LogUnhandledRead(offset);
            return 0;
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            lock (innerLock)
            {
                WriteRegister(offset, value);
            }
        }

        private void WriteRegister(long offset, uint value)
        {
            if (offset == 0x88)
            {
                if ((values[0] & 1) == 0)
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 UART write with TX disabled");
                    return;
                }
                if ((values[0] & 4) == 0 && transmitted >= (values[0] >> 16) + 1)
                {
                    this.Log(LogLevel.Error,
                             "Unsupported BL602 UART queued TX after fixed-length completion");
                    return;
                }
                TransmitCharacter((byte)value);
                if ((values[0] & 4) == 0 && ++transmitted >= (values[0] >> 16) + 1)
                {
                    latchedInterrupts |= 1;
                }
                UpdateInterrupts();
                return;
            }
            if (offset == 0x80)
            {
                if ((value & 3) != 0)
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 UART DMA");
                    return;
                }
                if ((value & 8) != 0)
                {
                    ClearBuffer();
                    values[offset] &= ~0xC0U;
                    received = 0;
                }
                // TX completes synchronously, so it cannot overrun its FIFO.
                UpdateInterrupts();
                return;
            }
            if (offset == 0x28)
            {
                latchedInterrupts &= ~(value & 0x33);
                UpdateInterrupts();
                return;
            }
            if ((offset == 0 && (value & 0xC2) != 0) || (offset == 4 && (value & 0xC8) != 0) ||
                (offset == 0xC && value != 0))
            {
                this.Log(LogLevel.Error,
                         "Unsupported BL602 UART flow control, infrared, auto-baud or bit order");
                return;
            }
            if (values.ContainsKey(offset))
            {
                var previous = values[offset];
                if (offset == 0x24 || offset == 0x2C || offset == 0x18)
                {
                    value &= 0xFF;
                }
                if (offset == 0x84)
                {
                    value &= 0x1F1F0000U;
                }
                values[offset] = value;
                if (offset == 0 && (previous & 1) == 0)
                {
                    transmitted = 0;
                }
                if (offset == 4 && (previous & 1) == 0)
                {
                    received = 0;
                }
                if (offset == 4 || offset == 8 || offset == 0x18)
                {
                    RestartTimeout();
                }
                UpdateInterrupts();
                return;
            }
            this.LogUnhandledWrite(offset, value);
        }

        public byte ReadByte(long offset)
        {
            return (byte)(ReadDoubleWord(offset & ~3L) >> ((int)(offset & 3) * 8));
        }
        public void WriteByte(long offset, byte value)
        {
            var aligned = offset & ~3L;
            var shift = (int)(offset & 3) * 8;
            lock (innerLock)
            {
                // Data and W1C registers must not be read for a byte write.
                var previous = aligned == 0x88 || aligned == 0x28 ? 0 : ReadRegister(aligned);
                WriteRegister(aligned, (previous & ~(0xFFU << shift)) | ((uint)value << shift));
            }
        }

        public override void WriteChar(byte value)
        {
            lock (innerLock)
            {
                if (IsReceiveEnabled && Count >= FifoCapacity)
                {
                    values[0x80] |= 0x40;
                    UpdateInterrupts();
                    this.Log(LogLevel.Warning,
                             "BL602 UART RX FIFO overflow; dropping incoming byte");
                    return;
                }
                base.WriteChar(value);
            }
        }

        public override void Reset()
        {
            values.Clear();
            values[0] = 0x1700;
            values[4] = 0x700;
            values[8] = 0xFF00FF;
            values[0xC] = 0;
            values[0x10] = 0x9F0070;
            values[0x14] = 0x6F;
            values[0x18] = 0xF;
            values[0x24] = 0xFF;
            values[0x2C] = 0xFF;
            values[0x80] = 0;
            values[0x84] = 0;
            latchedInterrupts = 0;
            received = transmitted = 0;
            receiveTimeout.Reset();
            base.Reset();
            UpdateInterrupts();
        }

        public GPIO IRQ { get; }
        public long Size => 0x100;
        public override uint BaudRate => (uint)(inputClockFrequency / ((values[8] & 0xFFFF) + 1));
        public override Bits StopBits => ((values[0] >> 12) & 3) == 3 ? Bits.Two : Bits.One;
        public override Parity ParityBit => (values[0] & 0x10) == 0   ? Parity.None
                                            : (values[0] & 0x20) == 0 ? Parity.Even
                                                                      : Parity.Odd;
        protected override void CharWritten()
        {
            if (++received >= (values[4] >> 16) + 1)
            {
                received = 0;
                latchedInterrupts |= 2;
            }
            RestartTimeout();
            UpdateInterrupts();
        }
        protected override void QueueEmptied()
        {
            receiveTimeout.Enabled = false;
            UpdateInterrupts();
        }
        protected override bool IsReceiveEnabled => (values[4] & 1) != 0;

        private void RestartTimeout()
        {
            receiveTimeout.Enabled = false;
            receiveTimeout.Limit = ((ulong)(values[8] >> 16) + 1) * ((values[0x18] & 0xFF) + 1);
            receiveTimeout.ResetValue();
            receiveTimeout.Enabled = IsReceiveEnabled && Count > 0;
        }

        private uint InterruptStatus =>
            latchedInterrupts |
            (((values[0] & 1) != 0 && FifoCapacity > ((values[0x84] >> 16) & 0x1F)) ? 4U : 0) |
            ((Count > ((values[0x84] >> 24) & 0x1F)) ? 8U : 0) |
            ((values[0x80] & 0xC0) != 0 ? 0x80U : 0);

        private void UpdateInterrupts()
        {
            IRQ.Set((InterruptStatus & values[0x2C] & ~values[0x24]) != 0);
        }
        private const uint FifoCapacity = 32;
        private uint latchedInterrupts;
        private uint received;
        private uint transmitted;
        private readonly ulong inputClockFrequency;
        private readonly LimitTimer receiveTimeout;
        private readonly Dictionary<long, uint> values = new Dictionary<long, uint>();
    }

    // Functional SPI NOR transactions, using BL602 sf_ctrl_reg.h definitions.
    // Program and erase modify only the in-memory image. Transfers complete
    // synchronously; encryption, protection bits and timing are not modeled.
    public sealed class BL602FlashController : BL602Registers, IBytePeripheral
    {
        public BL602FlashController(IMachine machine) : base(machine)
        {
            Define(0x0, 0x1AC00000);
            Define(0x4, 0xF3600000);
            Define(0x8);
            Define(0xC);
            Define(0x10);
            Define(0x14, 0x0D040000);
            Define(0x18, 0x03000000);
            Define(0x1C);
            Define(0x20);
            Define(0x24, 0x20000000);
            Define(0x28, 0x40);
            Define(0x434, 0x11000);
            image = new byte[FlashCapacity];
            Array.Fill(image, (byte)0xFF);
        }

        public void LoadImage(string path)
        {
            var data = File.ReadAllBytes(path);
            if (data.Length > image.Length)
            {
                throw new ArgumentException("Flash image exceeds modeled capacity", nameof(path));
            }
            Array.Fill(image, (byte)0xFF);
            Array.Copy(data, image, data.Length);
            PrepareBootHandoff();
            MapXip(Values[0x434]);
        }

        private void PrepareBootHandoff()
        {
            const int tableOffset = 0xE000;
            if (BitConverter.ToUInt32(image, tableOffset) != 0x54504642 ||
                BitConverter.ToUInt32(image, 8) != 0x47464346)
            {
                throw new ArgumentException("Expected SDK partition table and flash configuration");
            }
            var count = BitConverter.ToUInt16(image, tableOffset + 6);
            if (count == 0 || count > 16)
            {
                throw new ArgumentException("Invalid partition count");
            }
            var tableLength = 16 + 36 * count + 4;
            var handoff = new byte[Math.Max(600, 4 + tableLength + 92)];
            Array.Copy(image, tableOffset, handoff, 4, tableLength);
            Array.Copy(image, 8, handoff, 4 + tableLength, 92);
            Machine.GetSystemBus(this).WriteBytes(handoff, 0x42049C00);
        }

        public override uint ReadDoubleWord(long offset)
        {
            if (offset == 0x4)
            {
                return (Values[offset] & ~(1U << 26)) | ((Values[offset] & (1U << 27)) >> 1);
            }
            if (offset >= BufferOffset && offset <= BufferOffset + buffer.Length - 4)
            {
                return BitConverter.ToUInt32(buffer, (int)(offset - BufferOffset));
            }
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if (offset >= BufferOffset && offset <= BufferOffset + buffer.Length - 4)
            {
                Array.Copy(BitConverter.GetBytes(value), 0, buffer, offset - BufferOffset, 4);
                return;
            }
            if (offset == 0x8)
            {
                Values[offset] = value & ~3U;
                if ((value & 2) != 0)
                {
                    ExecuteCommand(value);
                }
                return;
            }
            if (offset == 0x434)
            {
                Values[offset] = value & 0xFFFFFF;
                MapXip(Values[offset]);
                return;
            }
            if (offset == 0x28 && (value & 1) != 0)
            {
                this.Log(LogLevel.Error, "Unsupported BL602 flash encryption enable");
                return;
            }
            base.WriteDoubleWord(offset, value);
        }

        public byte ReadByte(long offset)
        {
            if (offset >= BufferOffset && offset < BufferOffset + buffer.Length)
            {
                return buffer[offset - BufferOffset];
            }
            return (byte)(ReadDoubleWord(offset & ~3L) >> ((int)(offset & 3) * 8));
        }

        public void WriteByte(long offset, byte value)
        {
            if (offset >= BufferOffset && offset < BufferOffset + buffer.Length)
            {
                buffer[offset - BufferOffset] = value;
                return;
            }
            var shift = (int)(offset & 3) * 8;
            var aligned = offset & ~3L;
            WriteDoubleWord(aligned,
                            (ReadDoubleWord(aligned) & ~(0xFFU << shift)) | ((uint)value << shift));
        }

        public override void Reset()
        {
            base.Reset();
            Array.Clear(buffer, 0, buffer.Length);
            status1 = 0;
            status2 = 2; // Bootloader has enabled quad I/O before entering the application.
        }

        private void MapXip(uint offset)
        {
            var window = new byte[XipWindowSize];
            Array.Fill(window, (byte)0xFF);
            if (offset < image.Length)
            {
                Array.Copy(image, offset, window, 0, image.Length - offset);
            }
            Machine.GetSystemBus(this).WriteBytes(window, 0x23000000);
        }

        private void ExecuteCommand(uint control)
        {
            var command = Values[0xC];
            var opcode = (byte)(command >> 24);
            var address = command & 0xFFFFFF;
            var count = (control & (1U << 24)) == 0 ? 0 : (int)((control >> 2) & 0x3FF) + 1;
            if (count > buffer.Length)
            {
                this.Log(LogLevel.Error, "Unsupported BL602 SPI transfer length: {0}", count);
                return;
            }
            this.Log(LogLevel.Debug, "SPI command 0x{0:X2}, address 0x{1:X6}, bytes {2}", opcode,
                     address, count);
            switch (opcode)
            {
            case 0x9F: // Winbond W25Q16 JEDEC identifier, matching the selected SDK
                       // image.
                buffer[0] = 0xEF;
                buffer[1] = 0x40;
                buffer[2] = 0x15;
                break;
            case 0x05:
                buffer[0] = status1;
                break;
            case 0x35:
                buffer[0] = status2;
                break;
            case 0x06:
                status1 |= 2;
                break;
            case 0x04:
                status1 &= 0xFD;
                break;
            case 0x01:
                if ((status1 & 2) == 0)
                {
                    this.Log(LogLevel.Error, "SPI status write without write enable");
                    break;
                }
                status1 = (byte)(buffer[0] & 0xFC);
                if (count > 1)
                {
                    status2 = buffer[1];
                }
                break;
            case 0x03:
            case 0x0B:
            case 0x3B:
            case 0x6B:
            case 0xBB:
            case 0xEB:
                if (address + count > image.Length)
                {
                    this.Log(LogLevel.Error, "SPI read exceeds modeled flash capacity");
                    break;
                }
                Array.Copy(image, address, buffer, 0, count);
                break;
            case 0x02:
            case 0x32:
                if (!RequireWriteEnable())
                {
                    break;
                }
                if (count == 0 || (address & 0xFF) + count > 256 || address + count > image.Length)
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 NOR page program range");
                    break;
                }
                for (var i = 0; i < count; i++)
                {
                    image[address + i] &= buffer[i];
                }
                status1 &= 0xFD;
                MapXip(Values[0x434]);
                break;
            case 0x20:
            case 0x52:
            case 0xD8:
                if (!RequireWriteEnable())
                {
                    break;
                }
                var eraseSize = opcode == 0x20 ? 0x1000 : opcode == 0x52 ? 0x8000 : 0x10000;
                var eraseStart = (int)address & ~(eraseSize - 1);
                if (eraseStart + eraseSize > image.Length)
                {
                    this.Log(LogLevel.Error, "Unsupported BL602 NOR erase range");
                    break;
                }
                Array.Fill(image, (byte)0xFF, eraseStart, eraseSize);
                status1 &= 0xFD;
                MapXip(Values[0x434]);
                break;
            case 0x66:
            case 0x99: // Software reset: no pending transfers to cancel.
            case 0xFF: // Exit continuous read.
            case 0xAB: // Release power down.
            case 0x77: // Burst wrap does not affect the functional XIP window.
                break;
            default:
                this.Log(LogLevel.Error, "Unsupported BL602 SPI opcode 0x{0:X2}", opcode);
                break;
            }
        }

        private bool RequireWriteEnable()
        {
            if ((status1 & 2) != 0)
            {
                return true;
            }
            this.Log(LogLevel.Error, "SPI write without write enable");
            return false;
        }

        private byte status1;
        private byte status2 = 2;
        private readonly byte[] image;
        private readonly byte[] buffer = new byte[256];
        private const long BufferOffset = 0x700;
        private const int FlashCapacity = 0x200000;
        private const int XipWindowSize = 0x400000;
    }
}
