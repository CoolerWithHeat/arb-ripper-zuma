"""Build super.img and flash the complete Pixel 8 factory build over fastboot."""

from __future__ import annotations

import math
import subprocess
import time
from pathlib import Path

from . import EubError
from .fetch import (
    BOOTLOADER_NAME,
    RADIO_NAME,
    REQUIRED_IMAGES,
)

DEVICE_SIZE = 8531214336
GROUP_MAX_SIZE = 8527020032
METADATA_SIZE = 65536
METADATA_SLOTS = 3
BLOCK_SIZE = 4096
ALIGNMENT = 1048576

SLOT_B_PARTITIONS = (
    "system",
    "system_dlkm",
    "system_ext",
    "product",
    "vendor",
    "vendor_dlkm",
)

PHYSICAL_FLASHES = (
    ("bootloader", "factory", BOOTLOADER_NAME),
    ("radio", "factory", RADIO_NAME),
    ("boot", "images", "boot.img"),
    ("init_boot", "images", "init_boot.img"),
    ("dtbo", "images", "dtbo.img"),
    ("vendor_kernel_boot", "images", "vendor_kernel_boot.img"),
    ("pvmfw", "images", "pvmfw.img"),
    ("vendor_boot", "images", "vendor_boot.img"),
    ("vbmeta", "images", "vbmeta.img"),
    ("vbmeta_system", "images", "vbmeta_system.img"),
    ("vbmeta_vendor", "images", "vbmeta_vendor.img"),
)


def _filter_noise(line: str) -> str | None:
    line = line.strip()
    if not line:
        return None
    if line.startswith("Fetching super ") or line.startswith("Failed to fetch first"):
        return None
    return line


def run_fastboot(fb: Path | str, serial: str | None, args: list[str], *, quiet: bool = False):
    cmd = [str(fb)]
    if serial:
        cmd += ["-s", serial]
    cmd += [str(a) for a in args]
    if not quiet:
        print(f"[>] fastboot {' '.join(args)}", flush=True)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        errors="replace",
    )
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Fetching super ") or line.startswith("Failed to fetch first"):
            continue
        print(f"    {line}", flush=True)
    rc = proc.wait()
    if rc != 0:
        raise EubError(f"fastboot {' '.join(args)} failed with exit code {rc}")
    return rc


def fastboot_output(fb: Path | str, args: list[str], timeout: int = 20) -> str:
    try:
        result = subprocess.run(
            [str(fb)] + [str(a) for a in args],
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise EubError(f"fastboot {' '.join(args)} timed out") from exc
    return (result.stdout or "") + (result.stderr or "")


def getvar(fb: Path | str, serial: str | None, name: str) -> str:
    cmd = []
    if serial:
        cmd += ["-s", serial]
    cmd += ["getvar", name]
    out = fastboot_output(fb, cmd).replace("\r", "\n")
    for line in out.splitlines():
        line = line.strip()
        if line.startswith(f"{name}:"):
            return line.split(":", 1)[1].strip()
    return ""


def detect_fastboot(fb: Path | str) -> str:
    out = fastboot_output(fb, ["devices"], timeout=15).replace("\r", "\n")
    if "no permissions" in out.lower():
        raise EubError(
            "fastboot has no USB permissions. Install udev/99-pixel8.rules:\n"
            "  sudo cp udev/99-pixel8.rules /etc/udev/rules.d/\n"
            "  sudo udevadm control --reload-rules && sudo udevadm trigger"
        )
    lines = [line.strip() for line in out.splitlines() if line.strip() and "\t" in line]
    if not lines:
        other = fastboot_output(fb, ["devices"], timeout=15).strip()
        if "no permissions" in out.lower():
            raise EubError(
                "fastboot has no USB permissions. Install udev/99-pixel8.rules and re-plug the phone."
            )
        raise EubError(
            "No fastboot device found. Run the 'exploit' step first and wait for 18d1:4ee0."
            + (f" fastboot said: {other}" if other else "")
        )
    if len(lines) > 1:
        raise EubError(
            "Multiple fastboot devices found. Disconnect others or pass --serial.\n" + "\n".join(lines)
        )
    serial = lines[0].split()[0]
    print(f"[+] Fastboot device: {serial}", flush=True)
    return serial


def build_super(work: Path, lpmake: Path | str, *, rebuild: bool = False) -> Path:
    work = Path(work)
    images_dir = work / "images"
    output = work / "super.img"
    if output.exists() and not rebuild and output.stat().st_size > 5 * 1024**3:
        print(f"[=] Reusing existing {output} ({output.stat().st_size} bytes)")
        return output
    missing = [img for img in REQUIRED_IMAGES if not (images_dir / img).exists()]
    if missing:
        raise EubError(f"Missing OS images in {images_dir}: {', '.join(missing)}. Run 'prepare'.")

    def rounded_size(path: Path) -> int:
        size = path.stat().st_size
        return math.ceil(size / BLOCK_SIZE) * BLOCK_SIZE

    partitions = []
    for name in SLOT_B_PARTITIONS:
        partitions.append((f"{name}_b", images_dir / f"{name}.img", "google_dynamic_partitions_b"))
    partitions.append(("system_a", images_dir / "system_other.img", "google_dynamic_partitions_a"))

    temp_output = work / "super.img.part"
    temp_output.unlink(missing_ok=True)
    cmd = [
        str(lpmake),
        f"--device-size={DEVICE_SIZE}",
        f"--metadata-size={METADATA_SIZE}",
        f"--metadata-slots={METADATA_SLOTS}",
        f"--block-size={BLOCK_SIZE}",
        f"--alignment={ALIGNMENT}",
        "--virtual-ab",
        "--sparse",
        f"--group=google_dynamic_partitions_a:{GROUP_MAX_SIZE}",
        f"--group=google_dynamic_partitions_b:{GROUP_MAX_SIZE}",
    ]
    for part_name, image_path, group in partitions:
        cmd.append(f"--partition={part_name}:readonly:{rounded_size(image_path)}:{group}")
    for part_name, image_path, _group in partitions:
        cmd.append(f"--image={part_name}={image_path}")
    cmd += [f"--output={temp_output}"]

    print(f"[*] Building super.img with lpmake (7 logical partitions, slot b + system_a)...", flush=True)
    started = time.time()
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    if result.returncode != 0:
        tail = "\n".join(result.stdout.splitlines()[-20:])
        raise EubError(f"lpmake failed (exit {result.returncode}):\n{tail}")
    temp_output.replace(output)
    print(
        f"[+] Built {output} ({output.stat().st_size / 1024**3:.2f} GiB) in {time.time() - started:.1f}s",
        flush=True,
    )
    return output


def wipe_userdata_and_metadata(fb: Path, serial: str):
    print("[*] Erasing metadata partition...", flush=True)
    try:
        run_fastboot(fb, serial, ["erase", "metadata"])
    except EubError as exc:
        print(f"[!] metadata erase returned an error ({exc}); continuing.", flush=True)

    print("[*] Wiping userdata...", flush=True)
    try:
        run_fastboot(fb, serial, ["erase", "userdata"])
    except EubError:
        print("[!] erase userdata failed; using fastboot format:f2fs userdata instead...", flush=True)
        run_fastboot(fb, serial, ["format:f2fs", "userdata"])
    try:
        run_fastboot(fb, serial, ["erase", "metadata"])
    except EubError:
        pass


def flash_all(
    work: Path,
    fastboot: Path | str,
    lpmake: Path | str,
    *,
    serial: str | None = None,
    rebuild_super: bool = False,
    reboot: bool = True,
):
    work = Path(work)
    fb = Path(fastboot)
    for label, subdir, filename in PHYSICAL_FLASHES:
        path = work / subdir / filename
        if not path.exists():
            raise EubError(f"Missing {label} image {path}. Run 'prepare' first.")

    super_img = build_super(work, lpmake, rebuild=rebuild_super)

    found_serial = detect_fastboot(fb)
    if serial and serial != found_serial:
        raise EubError(f"Requested serial {serial} does not match connected device {found_serial}")
    serial = found_serial

    product = getvar(fb, serial, "product")
    unlocked = getvar(fb, serial, "unlocked")
    voltage = getvar(fb, serial, "battery-voltage")
    slot = getvar(fb, serial, "current-slot")
    print(f"[+] product={product}  unlocked={unlocked}  slot={slot}  battery={voltage}", flush=True)
    if product != "shiba":
        raise EubError(f"Connected device product is {product!r}, expected 'shiba' (Pixel 8). Aborting.")
    if unlocked != "yes":
        raise EubError(
            f"ABL reports unlocked={unlocked!r}. Flashing requires the patched ABL (lock-state query "
            "forced to unlocked). Run the 'exploit' step and do not reboot before flashing."
        )

    for partition, subdir, filename in PHYSICAL_FLASHES:
        image_path = work / subdir / filename
        print(f"[*] Flashing {partition} ({image_path.stat().st_size} bytes)", flush=True)
        run_fastboot(fb, serial, ["flash", partition, str(image_path)])

    print(f"[*] Flashing super ({super_img.stat().st_size} bytes sparse image, ~6 GiB payload)", flush=True)
    run_fastboot(fb, serial, ["flash", "super", str(super_img)])

    wipe_userdata_and_metadata(fb, serial)

    if reboot:
        print("[*] Rebooting into Android (first boot may take several minutes)...", flush=True)
        run_fastboot(fb, serial, ["reboot"])
    print(
        "[+] Flash complete. Keep the phone connected and let Android finish first boot/setup.",
        flush=True,
    )
