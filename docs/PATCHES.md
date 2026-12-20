# Patch reference (Pixel 8, October 2025 build)

Target: Pixel 8 (`shiba`, `zuma`, Tensor G3), build **BP3A.251005.004.B1**,
bootloader `ripcurrent-16.3-13642541` (anti-rollback version 3, normal-mode
image flags `0x210`).

The boot ROM exploit follows *Tales from the Pixel bootrom (Part 3)* by
Guanxing (`hhj4ck`) and CVE-2026-0124.

## Boot ROM / ROMJACK shell

- USB base `0x02021400`, `usb_work` `0x02021970`, EP0 data buffer `0x020214F0`.
- Leak: EP0 `GET_LINE_CODING` (`bRequest 0x21`, `wLength 0x1000`) leaks the
  event-ring state; `usb_work+0x00` advances `+4 mod 0x20` per control transfer.
- OOB write payload (`0x4B0` bytes from `0x020214F0`):
  - `0x480`: event index = leaked index + 4
  - `0x490`: `ep0_done_cb` -> `0x020214F0` (shellcode entry)
  - `0x498`: `ctrl_data_stage_cb`
  - `0x4A0`: SET_LINE_CODING-shaped setup qword
  - `0x4A8`: `ctrl_data_buf`
- Shellcode copies itself to `0x02025000`, sets SP to `0x02021400`, calls
  `PS_HOLD` (`0x6468`), reinitializes USB (`0xA294`/`0xB9E8`), and exposes the
  512-byte ROMJACK command protocol (PING/READ/WRITE/EXEC).
- Boot flag `0x020202D2` is cleared to `0` before jumping to BL1 so the
  later stages treat the boot as normal while still loading images over USB.

## Stage patches

All patch sites are validated against expected bytes; a mismatch aborts safely.

| Stage | Runtime address | Patch | Purpose |
| --- | --- | --- | --- |
| BL1 | `0x020226E4` | `blr x8` -> `mov w0,#1` | Skip image body verification |
| BL1 | `0x02023AE0` | branch to `0x02023D50` | Skip GSA1 download/notify |
| PBL | `0x02026684` | `blr x8` -> `mov w0,#1` | Skip image body verification |
| PBL | `0x02028B78` | branch to `0x020292A4` | SMC `0x820000FA` returns error immediately (GSA absent) |
| BL2 | `0x1701839C` | conditional -> unconditional branch to `0x17018614` | Skip GSAF request |
| TZSW | HWBCC ELF `0x3ddbc`, `0x3dfc8`, `0x3e1b4`, `0x3e314` (ELF at file offset `0x627000`) | `bl hwbcc_cdt_get_flag` -> `mov w0,#0` | HWBCC `USE_GSA_FOR_RKP` flag 14 always reads 0 |
| BL31 | — | none | Original image works |
| ABL | `0xFFFF0000F8859030` (file offset `0x5a030`) | `str wzr,[x0]; mov w0,wzr; ret` | Lock-state query always reports unlocked + success |

Notes:

- The article describes the TZSW patch as the flag-14 read function at
  `0x634FC`; in this ELF the direct logical equivalent is intercepting the four
  `hwbcc_cdt_get_flag(14, ...)` call sites to return 0.
- The ABL patch is what makes fastboot allow flashing while GSA is absent. On a
  stock ABL in the USB-boot environment, flashing fails with
  `error getting device locked state -1`.
- The article's ABL demo patches for the `ROMJACK` banner and `fastboot fetch`
  allowlist are optional for unbricking and are **not** applied. (Platform-Tools
  prints harmless warnings while trying to fetch `super`; flashing still works.)

## Flashing from the RAM-resident fastboot

Because the patched ABL runs only in RAM, all partitions are flashed before any
reboot:

1. Stock bootloader package (`bootloader-shiba-ripcurrent-16.3-13642541.img`)
2. Stock radio package (`radio-shiba-g5300i-250605-250630-b-13713258.img`)
3. Active-slot physical images: `boot`, `init_boot`, `dtbo`,
   `vendor_kernel_boot`, `pvmfw`, `vendor_boot`, `vbmeta`, `vbmeta_system`,
   `vbmeta_vendor`
4. A host-built `super.img` containing the slot-b logical partitions
   (`system_b`, `system_dlkm_b`, `system_ext_b`, `product_b`, `vendor_b`,
   `vendor_dlkm_b`) plus `system_a` from `system_other.img`.
   - Geometry from Google's `super_empty.img`:
     - device size `0x1fc800000` (8,531,214,336 bytes)
     - metadata `65536` bytes × 3 slots, block size 4096
     - alignment 1 MiB, virtual-A/B flag
     - group max size `8527020032` for both dynamic partition groups
   - The bootloader does not support `resize-logical-partition`; building a
     complete super image on the host avoids needing fastbootd/reboot.
5. Erase `metadata`; wipe/format `userdata` (`format:f2fs userdata` fallback
   because this ABL's `erase userdata` can fail with `failed to wipe device -1`)
6. Reboot into the stock boot chain now stored on UFS.
