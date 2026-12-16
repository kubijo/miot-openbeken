// SPDX-License-Identifier: MIT
using System;
using System.Collections.Generic;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.UART
{
    public static class PacedSerialLinkExtensions
    {
        public static void CreatePacedSerialLink(this Emulation emulation, string name)
        {
            emulation.ExternalsManager.AddExternal(new PacedSerialLink(), name);
        }
    }

    // Functional byte pacing, matching the existing stock MCU fixture. This is
    // not a model of wire voltage, parity errors, baud mismatch, or TX timing.
    public sealed class PacedSerialLink : IExternal, IHasOwnLife, IConnectable<IUART>
    {
        public void AttachTo(IUART uart)
        {
            if (ports.Count >= 2 || ports.Exists(port => port.Uart == uart))
                throw new RecoverableException("The serial fixture connects exactly two UARTs");
            var port = new Port(uart, ports.Count == 0 ? "BL602" : "MCU");
            port.Handler = value => Send(port, value);
            ports.Add(port);
            uart.CharReceived += port.Handler;
        }

        public void DetachFrom(IUART uart)
        {
            var port = ports.Find(candidate => candidate.Uart == uart);
            if (port == null)
                return;
            uart.CharReceived -= port.Handler;
            ports.Remove(port);
        }

        private void Send(Port sender, byte value)
        {
            lock (locker) SendLocked(sender, value);
        }

        private void SendLocked(Port sender, byte value)
        {
            if (!started)
                return;
            if (ports.Count != 2)
            {
                this.Log(LogLevel.Error, "Unsupported serial fixture with a missing peer");
                return;
            }
            var recipient = ports[0] == sender ? ports[1] : ports[0];
            if (recipient.Pending >= 4096)
            {
                this.Log(LogLevel.Error, "Unsupported serial fixture queue overflow");
                return;
            }
            recipient.Pending++;
            var now = TimeDomainsManager.Instance.VirtualTimeStamp;
            var start = now.TimeElapsed > recipient.NextByte ? now.TimeElapsed : recipient.NextByte;
            recipient.NextByte = start + TimeInterval.FromMilliseconds(1);
            var when = new TimeStamp(recipient.NextByte, now.Domain);
            recipient.Uart.GetMachine().HandleTimeDomainEvent(
                recipient.Uart.WriteChar, value, when,
                () =>
                {
                    lock (locker)
                    {
                        recipient.Pending--;
                        if (value == 13)
                        {
                            this.Log(LogLevel.Info, "{0} MIoT TX delivered: {1}", sender.Role,
                                     sender.Line);
                            sender.Line.Clear();
                        }
                        else if (sender.Line.Length < 1024)
                            sender.Line.Append((char)value);
                        else
                            this.Log(LogLevel.Error, "Unsupported serial fixture line overflow");
                    }
                });
        }

        public void Start() => Resume();
        public void Pause() => started = false;
        public void Resume() => started = true;
        public bool IsPaused => !started;

        private sealed class Port
        {
            public Port(IUART uart, string role)
            {
                Uart = uart;
                Role = role;
            }

            public readonly IUART Uart;
            public readonly string Role;
            public readonly StringBuilder Line = new StringBuilder();
            public TimeInterval NextByte;
            public int Pending;
            public Action<byte> Handler;
        }

        private bool started;
        private readonly List<Port> ports = new List<Port>();
        private readonly object locker = new object();
    }
}
