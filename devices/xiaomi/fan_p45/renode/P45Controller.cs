// SPDX-License-Identifier: MIT
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Synthetic secondary-board protocol peer for the p45 MCU image. No motor,
    // speed sensor, electrical signaling, or controller firmware is simulated.
    public sealed class P45ControllerPeer : IPeripheral
    {
        public P45ControllerPeer(IMachine machine, HT32Uart uart)
        {
            this.machine = machine;
            this.uart = uart;
            uart.CharReceived += Receive;
            Reset();
        }

        private void Receive(byte value)
        {
            // Requests are PANE (normal) or PANS (settings), eight payload bytes,
            // then a big-endian additive checksum over the preceding 12 bytes.
            if (length < 3 && value != "PAN"[length])
            {
                length = value == (byte)'P' ? 1 : 0;
                request[0] = (byte)'P';
                return;
            }
            if (length == 3 && value != (byte)'E' && value != (byte)'S')
            {
                InvalidRequests++;
                length = 0;
                return;
            }
            request[length++] = value;
            if (length != request.Length)
                return;
            length = 0;
            var checksum = 0;
            for (var i = 0; i < 12; i++)
                checksum += request[i];
            if (checksum != ((request[12] << 8) | request[13]))
            {
                InvalidRequests++;
                this.Log(LogLevel.Error, "Invalid p45 secondary-board request checksum");
                return;
            }
            Requests++;
            if (!Enabled)
                return;
            // Only a control acknowledgment is modeled. In particular, do not
            // return CTRS: that reply would program controller settings in flash.
            var reply =
                new byte[] { 0x43, 0x54, 0x52, 0x4C, 0, 0, 0, 0, 0, 0, 0, ReportedFault, 0, 0 };
            checksum = 0;
            for (var i = 0; i < 12; i++)
                checksum += reply[i];
            reply[12] = (byte)(checksum >> 8);
            reply[13] = (byte)checksum;
            if (CorruptReplies)
                reply[13] ^= 1;
            var currentGeneration = generation;
            var now = TimeDomainsManager.Instance.VirtualTimeStamp;
            var next = now.TimeElapsed;
            foreach (var character in reply)
            {
                next += TimeInterval.FromMilliseconds(1);
                machine.HandleTimeDomainEvent(
                    (byte delivered) =>
                    {
                        if (Enabled && currentGeneration == generation)
                            uart.WriteChar(delivered);
                    },
                    character, new TimeStamp(next, now.Domain));
            }
            Replies++;
        }

        public bool Enabled
        {
            get => enabled;
            set {
                enabled = value;
                generation++;
                length = 0;
            }
        }

        public void Reset()
        {
            Enabled = true;
            ReportedFault = 0;
            CorruptReplies = false;
            Requests = Replies = InvalidRequests = 0;
        }

        public byte ReportedFault { get; set; }
        public bool CorruptReplies { get; set; }
        public uint Requests { get; private set; }
        public uint Replies { get; private set; }
        public uint InvalidRequests { get; private set; }
        private bool enabled;
        private uint generation;
        private int length;
        private readonly byte[] request = new byte[14];
        private readonly IMachine machine;
        private readonly HT32Uart uart;
    }
}
