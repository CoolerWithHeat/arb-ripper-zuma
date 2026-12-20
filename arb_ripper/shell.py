"""Client for the live ROMJACK shell on Pixel 8 (18d1:4f00)."""

import struct
import time

import usb.core
import usb.util

VID, PID = 0x18D1, 0x4F00
MAGIC = 0x314B434A
EP_OUT = 0x02
EP_IN = 0x81
PACKET = 512


class Shell:
    def __init__(self):
        self.dev = None

    def attach(self, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            d = usb.core.find(idVendor=VID, idProduct=PID)
            if d is not None:
                self.dev = d
                break
            time.sleep(0.05)
        if self.dev is None:
            raise RuntimeError("ROMJACK device 18d1:4f00 not found")
        for intf in (0, 1):
            try:
                if self.dev.is_kernel_driver_active(intf):
                    self.dev.detach_kernel_driver(intf)
            except Exception:
                pass
        for _ in range(10):
            try:
                usb.util.claim_interface(self.dev, 1)
                return
            except Exception:
                try:
                    for intf in (0, 1):
                        if self.dev.is_kernel_driver_active(intf):
                            self.dev.detach_kernel_driver(intf)
                except Exception:
                    pass
                time.sleep(0.1)
        raise RuntimeError("could not claim interface 1")

    def close(self):
        if self.dev is not None:
            try:
                usb.util.dispose_resources(self.dev)
            except Exception:
                pass
            self.dev = None

    def _send(self, pkt):
        n = self.dev.write(EP_OUT, pkt, timeout=5000)
        if n != PACKET:
            raise RuntimeError(f"short bulk OUT: {n}")

    def _recv(self, timeout=5000):
        return bytes(self.dev.read(EP_IN, PACKET, timeout=timeout))

    def cmd(self, opcode, addr=0, length=0, x0=0, x1=0, x2=0):
        pkt = bytearray(PACKET)
        struct.pack_into("<IIQIIQQQ", pkt, 0, MAGIC, opcode, addr, length, 0, x0, x1, x2)
        self._send(bytes(pkt))

    def ping(self):
        self.cmd(1)
        r = self._recv()
        if not r.startswith(b"ROMJACK:pong"):
            raise RuntimeError(f"bad ping response: {r[:32]!r}")
        return True

    def read(self, addr, length):
        if length == 0:
            return b""
        self.cmd(2, addr, length)
        out = bytearray()
        pkts = (length + PACKET - 1) // PACKET
        for _ in range(pkts):
            out.extend(self._recv())
        return bytes(out[:length])

    def write(self, addr, data):
        self.cmd(3, addr, len(data))
        off = 0
        while off < len(data):
            chunk = data[off:off + PACKET]
            self._send(chunk + b"\x00" * (PACKET - len(chunk)))
            off += PACKET
        r = self._recv()
        if not r.startswith(b"ROMJACK:pong"):
            raise RuntimeError(f"bad write ack: {r[:32]!r}")
        return True

    def exec(self, addr, x0=0, x1=0, x2=0):
        self.cmd(4, addr, 0, x0, x1, x2)
        r = self._recv()
        return struct.unpack_from("<Q", r, 0)[0]
