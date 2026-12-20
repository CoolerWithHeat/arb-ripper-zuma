"""Stage patches from the Pixel 8 USB-boot chain (October 2025 build)."""

from __future__ import annotations

import shutil
import struct
from pathlib import Path

from . import EubError


def patch_u32(buf: bytearray, off: int, expect: bytes, repl: bytes, desc: str):
    cur = bytes(buf[off : off + 4])
    if cur != expect:
        raise EubError(
            f"Patch mismatch at {off:#x}: expected {expect.hex()}, got {cur.hex()} ({desc}). "
            "Make sure you are using the BP3A.251005.004.B1 bootloader."
        )
    buf[off : off + 4] = repl


def make_b(delta: int, pc: int = 0) -> bytes:
    if delta & 3:
        raise ValueError("unaligned branch")
    return struct.pack("<I", 0x14000000 | ((delta >> 2) & 0x03FFFFFF))


def patch_stages(stages_dir: Path, dst_dir: Path) -> Path:
    """Copy extracted stages and apply all RAM/USB-boot patches."""
    stages_dir = Path(stages_dir)
    dst_dir = Path(dst_dir)
    required = ("bl1.img", "pbl.img", "bl2.img", "abl.img", "bl31.img", "tzsw.img",
                "ldfw.img", "gcf.img", "gsa.img", "gsa_bl1.img")
    missing = [name for name in required if not (stages_dir / name).exists()]
    if missing:
        raise EubError(
            f"Missing stages in {stages_dir}: {', '.join(missing)}. Run 'prepare' first."
        )

    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    shutil.copytree(stages_dir, dst_dir)

    mov_w0_1 = bytes.fromhex("20008052")  # mov w0, #1

    # BL1 (body base 0x02022000, file header 0x1000)
    p = dst_dir / "bl1.img"
    b = bytearray(p.read_bytes())
    patch_u32(b, 0x1000 + (0x020226E4 - 0x02022000), bytes.fromhex("00013fd6"), mov_w0_1,
              "BL1 verify_image call -> mov w0,#1")
    # 0x02023AE0 -> jump to 0x02023D50 (skip GSA1 usb_download + notify)
    patch_u32(b, 0x1000 + (0x02023AE0 - 0x02022000), bytes.fromhex("e2688a52"),
              make_b(0x02023D50 - 0x02023AE0), "BL1 GSA1 skip -> b 0x02023D50")
    p.write_bytes(b)

    # PBL (body base 0x02026000, file header 0x1000)
    p = dst_dir / "pbl.img"
    b = bytearray(p.read_bytes())
    patch_u32(b, 0x1000 + (0x02026684 - 0x02026000), bytes.fromhex("00013fd6"), mov_w0_1,
              "PBL verify_image call -> mov w0,#1")
    # 0x02028B78 SMC 0x820000FA handler -> jump straight to error 0x020292A4
    patch_u32(b, 0x1000 + (0x02028B78 - 0x02026000), bytes.fromhex("a0a300d1"),
              make_b(0x020292A4 - 0x02028B78), "PBL SMC 0x820000FA -> b 0x020292A4")
    p.write_bytes(b)

    # BL2 (body base 0x17000000, file header 0x1000)
    p = dst_dir / "bl2.img"
    b = bytearray(p.read_bytes())
    # 0x1701839C: cbnz w0, #0x17018614 -> unconditional branch (skip GSAF request)
    patch_u32(b, 0x1000 + (0x1701839C - 0x17000000), bytes.fromhex("c0130035"),
              make_b(0x17018614 - 0x1701839C),
              "BL2 branch -> b 0x17018614 (skip GSAF request)")
    p.write_bytes(b)

    # TZSW: patch HWBCC ELF inside tzsw.img.
    # ELF starts at file offset 0x627000; vaddr == file offset.
    # All four hwbcc_cdt_get_flag(14, ...) call sites -> mov w0,#0.
    p = dst_dir / "tzsw.img"
    b = bytearray(p.read_bytes())
    hwbcc_base = 0x627000
    for hwbcc_off in (0x3DDBC, 0x3DFC8, 0x3E1B4, 0x3E314):
        tz_off = hwbcc_base + hwbcc_off
        expect = struct.pack("<I", 0x94000000 | (((0x6C348 - hwbcc_off) >> 2) & 0x03FFFFFF))
        patch_u32(b, tz_off, expect, bytes.fromhex("00008052"),
                  f"TZSW hwbcc {hwbcc_off:#x}: flag-14 getter -> mov w0,#0")
        print(f"    tzsw.img @ {tz_off:#x}: HWBCC flag-14 call -> mov w0,#0")
    p.write_bytes(b)

    # ABL (body base 0xFFFF0000F8800000, file header 0x1000)
    # Lock-state query at runtime 0xFFFF0000F8859030 writes state to [x0]
    # and returns status. Force state=0 (unlocked), status=0 (success).
    p = dst_dir / "abl.img"
    b = bytearray(p.read_bytes())
    abl_off = 0x1000 + (0xFFFF0000F8859030 - 0xFFFF0000F8800000)
    patch_u32(b, abl_off, bytes.fromhex("ff8300d1"), bytes.fromhex("1f0000b9"),
              "ABL lock-state query -> str wzr,[x0]")
    patch_u32(b, abl_off + 4, bytes.fromhex("fd7b01a9"), bytes.fromhex("e0031f2a"),
              "ABL lock-state query -> mov w0,wzr")
    patch_u32(b, abl_off + 8, bytes.fromhex("fd430091"), bytes.fromhex("c0035fd6"),
              "ABL lock-state query -> ret")
    p.write_bytes(b)
    print(f"    abl.img @ {abl_off:#x}: lock-state query -> unlocked (state=0, status=0)")

    print(f"[+] Patched stages written to {dst_dir}")
    print("    Patches applied: BL1 body-check + GSA1 skip; PBL body-check + SMC 0x820000FA;")
    print("    BL2 GSAF skip; TZSW HWBCC flag-14 (4 sites); ABL lock-state -> unlocked.")
    return dst_dir
