#!/usr/bin/env python3
"""arb-ripper-zuma: unbrick/restore a Pixel 8 (shiba/zuma) from boot ROM over USB.

Implements the USB boot chain from "Tales from the Pixel bootrom (Part 3)" for
the official October 2025 build BP3A.251005.004.B1 (anti-rollback version 3).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from arb_ripper import EubError, __version__
from arb_ripper import chain, exploit, fetch, flash, patches

SHELLCODE = ROOT / "assets" / "romjack_shellcode.bin"


def do_prepare(work: Path, args) -> dict:
    assets = fetch.prepare_assets(
        work,
        factory_zip=args.factory_zip,
        lpmake_override=args.lpmake,
        fastboot_override=args.fastboot,
        force_download=args.force_download,
    )
    patched_dir = work / "patched"
    patches.patch_stages(Path(assets["stages_dir"]), patched_dir)
    asset_shellcode = SHELLCODE
    if not asset_shellcode.exists() or asset_shellcode.stat().st_size != 0x400:
        raise EubError(f"Missing/invalid bundled shellcode: {asset_shellcode}")
    print(f"[=] Shellcode ready: {asset_shellcode} (SHA-256 not required, 0x400 bytes)")
    flash.build_super(work, assets["lpmake"], rebuild=args.rebuild_super)
    assets["patched_dir"] = str(patched_dir)
    return assets


def do_exploit(work: Path, args) -> str:
    patched_dir = work / "patched"
    required = ("bl1.img", "pbl.img", "bl2.img", "abl.img", "bl31.img", "tzsw.img",
                "ldfw.img", "gcf.img", "gsa.img", "gsa_bl1.img")
    if not patched_dir.exists() or any(not (patched_dir / n).exists() for n in required):
        raise EubError(f"Patched stages not found in {patched_dir}. Run 'prepare' first.")

    old_loc = exploit.trigger(SHELLCODE)
    old_loc = chain.shell_phase(patched_dir)
    print("[*] Serving patched stages over USB (BL1 -> PBL -> BL2 -> ABL/TZSW/LDFW/BL31)...", flush=True)
    chain.serve_stages(patched_dir, old_loc)

    fb = fetch.ensure_platform_tools(work, args.fastboot)
    serial = flash.detect_fastboot(fb)
    product = flash.getvar(fb, serial, "product")
    unlocked = flash.getvar(fb, serial, "unlocked")
    voltage = flash.getvar(fb, serial, "battery-voltage")
    print(f"[+] Fastboot ready: product={product} unlocked={unlocked} battery={voltage}", flush=True)
    if product != "shiba":
        raise EubError(f"Fastboot product is {product!r}, expected 'shiba' (Pixel 8).")
    if unlocked != "yes":
        raise EubError(
            f"Fastboot unlocked={unlocked!r}; patched ABL did not take effect. "
            "Do not reboot; tell the logs above."
        )
    return serial


def do_flash(work: Path, args) -> None:
    lpmake = fetch.ensure_lpmake(work, args.lpmake)
    fb = fetch.ensure_platform_tools(work, args.fastboot)
    flash.flash_all(
        work,
        fb,
        lpmake,
        serial=args.serial,
        rebuild_super=args.rebuild_super,
        reboot=not args.no_reboot,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="arb-ripper-zuma",
        description=(
            "Pixel 8 (shiba/zuma) boot-ROM USB recovery for Google's October 2025 "
            "build BP3A.251005.004.B1 (anti-rollback v3)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Run 'python3 arb_ripper.py all' for the complete end-to-end flow.\n"
            "Steps: prepare (download/verify Oct-2025 factory, patch stages, build super.img)\n"
            "       exploit (boot patched chain over USB to fastboot)\n"
            "       flash   (flash stock factory image + wipe data + reboot)\n"
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="all",
        choices=("all", "prepare", "exploit", "flash"),
        help="step to run (default: all)",
    )
    parser.add_argument("--work", default=str(ROOT / "work"), help="working/cache directory")
    parser.add_argument("--factory-zip", help="path to an already downloaded official factory ZIP")
    parser.add_argument("--lpmake", help="path to an x86_64 lpmake binary")
    parser.add_argument("--fastboot", help="path to a fastboot executable")
    parser.add_argument("--serial", help="fastboot serial (only needed with multiple devices)")
    parser.add_argument("--force-download", action="store_true", help="re-download factory ZIP")
    parser.add_argument("--rebuild-super", action="store_true", help="rebuild super.img even if cached")
    parser.add_argument("--no-reboot", action="store_true", help="do not reboot after flashing")
    parser.add_argument("--version", action="version", version=f"arb-ripper-zuma {__version__}")
    args = parser.parse_args(argv)

    work = Path(args.work).expanduser().resolve()

    print("=" * 72)
    print(f" arb-ripper-zuma {__version__}  |  Pixel 8 shiba (zuma / Tensor G3)")
    print(f" Target: Android 16 {fetch.FACTORY_BUILD} (bootloader ARB 3, Oct 2025)")
    print(" Implementation of Guanxing's 'Tales from the Pixel bootrom (Part 3)'")
    print("=" * 72)

    try:
        if args.command == "prepare":
            do_prepare(work, args)
        elif args.command == "exploit":
            do_exploit(work, args)
        elif args.command == "flash":
            do_flash(work, args)
        else:
            print("\n=== STEP 1/3: PREPARE ===")
            do_prepare(work, args)
            print("\n=== STEP 2/3: ROM EXPLOIT + PATCHED USB BOOT CHAIN ===")
            do_exploit(work, args)
            print("\n=== STEP 3/3: FLASH FACTORY IMAGE ===")
            do_flash(work, args)
            print("\n[+] ALL DONE. Android should finish first boot shortly.")
    except EubError as exc:
        print(f"\n[!] ERROR: {exc}", file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        print("\n[!] Interrupted.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
