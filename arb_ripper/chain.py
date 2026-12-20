"""BL1 shell handoff, stage serving over raw USB, and fastboot detection."""

from __future__ import annotations

import struct
import time
from pathlib import Path

import usb.core
import usb.util

from . import EubError
from .images import Sources, load_directory
from . import protocol
from .shell import Shell

VID, PID = 0x18D1, 0x4F00
FASTBOOT_PID = 0x4EE0


class PatchedSources(Sources):
    def payload(self, stage: str) -> bytes:
        if stage == "DPM":
            # Repo default placeholder; 12 KB stalled EP2/EP0 on this hardware.
            return bytes(4096)
        return super().payload(stage)


class RawUsbLink:
    def __init__(self, dev):
        self.dev = dev

    def read(self, size):
        try:
            return bytes(self.dev.read(0x81, size, timeout=200))
        except usb.core.USBTimeoutError:
            return b""
        except usb.core.USBError as exc:
            err = getattr(exc, "errno", None)
            if err == 110:  # timeout while device is quiet (e.g. ABL charger mode)
                return b""
            raise OSError(err if err is not None else 5, str(exc)) from exc

    def write(self, data):
        data = bytes(data)
        off = 0
        while off < len(data):
            chunk = data[off : off + 4096]
            try:
                n = self.dev.write(0x02, chunk, timeout=5000)
            except usb.core.USBError as exc:
                err = getattr(exc, "errno", None)
                raise OSError(err if err is not None else 5, str(exc)) from exc
            if not n:
                break
            off += n
        return off

    def flush(self):
        pass

    def close(self):
        pass


def detach_all(dev):
    for intf in (0, 1):
        try:
            if dev.is_kernel_driver_active(intf):
                dev.detach_kernel_driver(intf)
        except Exception:
            pass


def claim_device(dev):
    for _ in range(40):
        detach_all(dev)
        try:
            usb.util.claim_interface(dev, 1)
            for ep in (0x02, 0x81):
                try:
                    dev.clear_halt(ep)
                except Exception:
                    pass
            return dev
        except usb.core.USBError as exc:
            if getattr(exc, "errno", None) == 19:
                raise RuntimeError("device disappeared during attach") from exc
            time.sleep(0.05)
    raise RuntimeError("could not claim interface 1")


def attach_existing():
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        raise RuntimeError("no 18d1:4f00 device")
    return claim_device(dev)


def attach_device(prev_loc=None, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        dev = usb.core.find(idVendor=VID, idProduct=PID)
        if dev is not None and (prev_loc is None or (dev.bus, dev.address) != prev_loc):
            try:
                detach_all(dev)
                sent = False
                for _ in range(20):
                    try:
                        detach_all(dev)
                        dev.ctrl_transfer(0x21, 0x22, 3, 0, None, timeout=1000)
                        sent = True
                        break
                    except usb.core.USBError as exc:
                        if getattr(exc, "errno", None) == 19:
                            raise RuntimeError("gone") from exc
                        time.sleep(0.05)
                if not sent:
                    raise RuntimeError("line state not sent")
                return claim_device(dev)
            except Exception:
                time.sleep(0.02)
        time.sleep(0.02)
    raise RuntimeError("device did not (re)appear")


def wait_for_fastboot_usb(timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        dev = usb.core.find(idVendor=VID, idProduct=FASTBOOT_PID)
        if dev is not None:
            return dev
        time.sleep(0.2)
    return None


def shell_phase(patched_dir: Path):
    """Attach to ROMJACK shell, write patched BL1, clear boot flag and EXEC BL1."""
    patched_dir = Path(patched_dir)
    sh = Shell()
    sh.attach()
    print("[*] Shell ping:", sh.ping(), flush=True)
    print("[*] Boot flag before:", sh.read(0x020202D2, 4).hex(), flush=True)
    bl1_body = (patched_dir / "bl1.img").read_bytes()[0x1000:]
    print(f"[*] Writing BL1 body {len(bl1_body):#x} bytes to 0x02022000...", flush=True)
    sh.write(0x02022000, bl1_body)
    print("[*] Verify word @0x020226E4:", sh.read(0x020226E4, 4).hex(), flush=True)
    print("[*] GSA branch @0x02023AE0:", sh.read(0x02023AE0, 4).hex(), flush=True)
    sh.write(0x020202D2, b"\x00\x00")
    print("[*] Boot flag after:", sh.read(0x020202D2, 2).hex(), flush=True)
    old_loc = (sh.dev.bus, sh.dev.address)

    pkt = bytearray(512)
    struct.pack_into("<IIQIIQQQ", pkt, 0, 0x314B434A, 4, 0x02022000, 0, 0, 0, 0, 0)
    print("[*] Sending EXEC(0x02022000) into patched BL1...", flush=True)
    sh._send(bytes(pkt))
    time.sleep(0.2)
    sh.close()
    return old_loc


def serve_stages(patched_dir: Path, initial_prev_loc, ack_timeout: int = 900) -> bool:
    """Serve patched stages until BL3B handoff; return True when fastboot appears."""
    sources = PatchedSources([load_directory(Path(patched_dir))], "zuma")
    sources.usb_check = False
    session = protocol.Session()
    prev_loc = initial_prev_loc
    dev = None

    for conn in range(20):
        if dev is None:
            if wait_for_fastboot_usb(1):
                print("[+] Fastboot device 18d1:4ee0 detected", flush=True)
                return True
            try:
                if conn == 0:
                    # BL1 reuses the existing bootrom USB link; no re-enumeration.
                    time.sleep(0.5)
                    dev = attach_existing()
                else:
                    dev = attach_device(prev_loc=prev_loc, timeout=30)
            except Exception as exc:
                if wait_for_fastboot_usb(30):
                    print("[+] Fastboot device 18d1:4ee0 detected", flush=True)
                    return True
                print(f"attach failed: {type(exc).__name__}: {exc}", flush=True)
                break
            loc = (dev.bus, dev.address)
            print(f"[+] Attached ROM USB {loc} (connection {conn + 1})", flush=True)
            prev_loc = loc

        link = RawUsbLink(dev)

        def present(dev=dev, loc=prev_loc):
            try:
                d = usb.core.find(idVendor=VID, idProduct=PID)
                return d is not None and (d.bus, d.address) == loc
            except Exception:
                return False

        try:
            protocol.serve(
                link,
                sources,
                session,
                "zuma",
                idle_timeout=8,
                settle=3,
                checksum="ffff",
                verbose=True,
                report=lambda m: print(m, flush=True),
                dpm_first="allow",
                ack_timeout=ack_timeout,
                present=present,
            )
            print("[*] Stage server returned (port quiet/closed)", flush=True)
            if wait_for_fastboot_usb(15):
                print("[+] Fastboot device 18d1:4ee0 detected", flush=True)
                return True
        except OSError as exc:
            print(f"[*] USB link disconnected: {exc}", flush=True)
            if wait_for_fastboot_usb(120):
                print("[+] Fastboot device 18d1:4ee0 detected", flush=True)
                return True
        except Exception as exc:
            print(f"serve error: {type(exc).__name__}: {exc}", flush=True)
            if wait_for_fastboot_usb(5):
                print("[+] Fastboot device 18d1:4ee0 detected", flush=True)
                return True
            break

        try:
            usb.util.dispose_resources(dev)
        except Exception:
            pass
        dev = None
        time.sleep(0.2)

    raise EubError(
        "Boot chain did not reach fastboot. If the phone shows the charging battery icon, "
        "keep it connected and charged (ABL entered low-battery charger mode), then retry "
        "from ROM mode. Make sure no other program is holding 18d1:4f00/18d1:4ee0."
    )
