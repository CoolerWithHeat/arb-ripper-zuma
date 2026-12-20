"""Download, verify and extract the exact official Pixel 8 October 2025 build."""

from __future__ import annotations

import hashlib
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import EubError
from .images import image_tag

FACTORY_BUILD = "BP3A.251005.004.B1"
FACTORY_URL = (
    "https://dl.google.com/dl/android/aosp/"
    "shiba-bp3a.251005.004.b1-factory-205f2924.zip"
)
FACTORY_ZIP_NAME = "shiba-bp3a.251005.004.b1-factory-205f2924.zip"
FACTORY_SHA256 = "205f292497fe94ffc4c7061c9d3d16dc80b341c3f82d7361bc242c895097f891"

BOOTLOADER_NAME = "bootloader-shiba-ripcurrent-16.3-13642541.img"
BOOTLOADER_SHA256 = (
    "181acebcd330d009e9293b35e3fc962f3e25efb3af9b1ae349b3d7483cd5e9c0"
)
RADIO_NAME = "radio-shiba-g5300i-250605-250630-b-13713258.img"
INNER_ZIP_NAME = "image-shiba-bp3a.251005.004.b1.zip"

REQUIRED_IMAGES = (
    "boot.img",
    "init_boot.img",
    "dtbo.img",
    "vendor_kernel_boot.img",
    "pvmfw.img",
    "vendor_boot.img",
    "vbmeta.img",
    "vbmeta_system.img",
    "vbmeta_vendor.img",
    "system.img",
    "system_dlkm.img",
    "system_ext.img",
    "product.img",
    "vendor.img",
    "vendor_dlkm.img",
    "system_other.img",
)

# Stage names in bootloader-shiba-ripcurrent-16.3-13642541.img (FBPK v2).
STAGE_TAGS = {
    "bl1": "APBL",
    "pbl": "EPBL",
    "bl2": "BL2",
    "abl": "ABL",
    "bl31": "BL31",
    "tzsw": "TZSW",
    "ldfw": "LDFW",
    "gcf": "GCF",
    "gsa": "GSAF",
    "gsa_bl1": "GSA1",
}

# Pinned x86_64 lpmake (AOSP android-15.0.0_r25, from Rprop/aosp15_partition_tools).
LPM_COMMIT = "5e92a5d504de33414318ced8bad5507440bb8c30"
LPM_URL = (
    f"https://raw.githubusercontent.com/Rprop/aosp15_partition_tools/"
    f"{LPM_COMMIT}/linux_glibc_x86_64/lpmake"
)
LPM_SHA256 = "49a41a330e3fee77fa907ad5a7518b631d623c8de8d52cc1aa3736ba96de42b3"

PLATFORM_TOOLS_URL = (
    "https://dl.google.com/android/repository/platform-tools-latest-linux.zip"
)
PLATFORM_TOOLS_ZIP_NAME = "platform-tools-latest-linux.zip"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while True:
            chunk = file.read(8 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _fmt_bytes(value: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"


def download(url: str, dest: Path, expected_sha256: str | None = None, label: str | None = None):
    """Download with resume support and a compact progress display."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if expected_sha256 is None or sha256_file(dest) == expected_sha256:
            print(f"[=] Using cached {dest.name}")
            return dest
        raise EubError(
            f"Existing file has the wrong SHA-256: {dest}\n"
            "Delete it and re-run, or use --force-download."
        )

    part = dest.with_name(dest.name + ".part")
    existing = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "arb-ripper-zuma/1.0"}
    if existing:
        headers["Range"] = f"bytes={existing}-"
        print(f"[*] Resuming {label or dest.name} from {_fmt_bytes(existing)}")

    request = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as exc:
        if existing and exc.code == 416:
            part.unlink(missing_ok=True)
            return download(url, dest, expected_sha256, label)
        raise EubError(f"Download failed ({exc.code}) for {url}: {exc}") from exc
    except Exception as exc:
        raise EubError(f"Download failed for {url}: {exc}") from exc

    status = getattr(response, "status", 200)
    if existing and status != 206:
        existing = 0
    mode = "ab" if existing and status == 206 else "wb"
    content_length = int(response.headers.get("Content-Length") or 0)
    total = existing + content_length if content_length else None
    print(f"[*] Downloading {label or dest.name} ({_fmt_bytes(total) if total else 'size unknown'})")

    done = existing
    started = time.time()
    last = started
    try:
        with part.open(mode) as file:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                file.write(chunk)
                done += len(chunk)
                now = time.time()
                if now - last >= 2.0:
                    speed = (done - existing) / max(now - started, 0.01)
                    if total:
                        pct = 100.0 * done / total
                        print(
                            f"\r    {pct:5.1f}%  {_fmt_bytes(done)} / {_fmt_bytes(total)}"
                            f"  {_fmt_bytes(speed)}/s",
                            end="",
                            flush=True,
                        )
                    else:
                        print(f"\r    {_fmt_bytes(done)}  {_fmt_bytes(speed)}/s", end="", flush=True)
                    last = now
    except Exception as exc:
        raise EubError(
            f"Transfer interrupted for {url}: {exc}\n"
            f"Partial file kept for resume: {part}"
        ) from exc
    finally:
        if total is not None and done > existing:
            print()
    part.replace(dest)
    print(f"[+] Saved {dest} ({_fmt_bytes(dest.stat().st_size)})")
    if expected_sha256:
        actual = sha256_file(dest)
        if actual != expected_sha256:
            dest.unlink(missing_ok=True)
            raise EubError(
                f"SHA-256 mismatch for {dest.name}:\n"
                f"  expected {expected_sha256}\n  actual   {actual}"
            )
        print(f"[+] SHA-256 verified: {actual}")
    return dest


def _extract_member(archive: zipfile.ZipFile, member: str, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    info = archive.getinfo(member)
    print(f"[*] Extracting {Path(member).name} ({_fmt_bytes(info.file_size)})")
    with archive.open(info) as src, dest.open("wb") as out:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)


def extract_bootloader_stages(bootloader_path: Path, stages_dir: Path) -> dict[str, Path]:
    data = bootloader_path.read_bytes()
    if len(data) < 112 or data[:4] != b"FBPK":
        raise EubError(f"{bootloader_path} is not an FBPK v2 bootloader image")
    version, header_size, entry_size = struct.unpack_from("<III", data, 4)
    if (version, header_size, entry_size) != (2, 112, 104):
        raise EubError("Only the FBPK v2 (112/104-byte header) format is supported")
    count, total = struct.unpack_from("<II", data, 104)
    if total != len(data) or header_size + count * entry_size > len(data):
        raise EubError("Truncated or inconsistent FBPK image")

    stages_dir.mkdir(parents=True, exist_ok=True)
    found: dict[str, Path] = {}
    for i in range(count):
        base = header_size + entry_size * i
        kind = struct.unpack_from("<I", data, base)[0]
        raw_name = data[base + 4 : base + 36].split(b"\0", 1)[0].decode("ascii", "replace")
        offset, size, _, _ = struct.unpack_from("<QQII", data, base + 80)
        if kind != 1 or raw_name not in STAGE_TAGS or raw_name in found:
            continue
        if offset + size > len(data):
            raise EubError(f"FBPK entry {raw_name} is out of bounds")
        payload = data[offset : offset + size]
        tag = image_tag(payload)
        expected_tag = STAGE_TAGS[raw_name]
        if tag != expected_tag:
            raise EubError(
                f"FBPK stage {raw_name}.img has tag {tag!r}, expected {expected_tag!r}"
            )
        path = stages_dir / f"{raw_name}.img"
        path.write_bytes(payload)
        found[raw_name] = path

    missing = [name for name in STAGE_TAGS if name not in found]
    if missing:
        raise EubError(f"FBPK bootloader is missing stages: {', '.join(missing)}")
    for name in STAGE_TAGS:
        path = found[name]
        print(f"    {path.name:12s} {path.stat().st_size:>9d} bytes  tag={image_tag(path.read_bytes())}")
    return found


def rename_long_paths(path: str) -> str:
    """Return the final path component of a ZIP member (POSIX or Windows)."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def extract_factory_assets(factory_zip: Path, work: Path) -> dict[str, Path]:
    factory_dir = work / "factory"
    images_dir = work / "images"
    stages_dir = work / "stages"
    factory_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(factory_zip) as zf:
        members = {rename_long_paths(n): n for n in zf.namelist()}
        for required in (BOOTLOADER_NAME, RADIO_NAME, INNER_ZIP_NAME):
            if required not in members:
                raise EubError(f"{required} not found inside {factory_zip.name}")
        bootloader = factory_dir / BOOTLOADER_NAME
        radio = factory_dir / RADIO_NAME
        inner_zip = factory_dir / INNER_ZIP_NAME
        _extract_member(zf, members[BOOTLOADER_NAME], bootloader)
        _extract_member(zf, members[RADIO_NAME], radio)
        _extract_member(zf, members[INNER_ZIP_NAME], inner_zip)

    actual_bootloader = sha256_file(bootloader)
    if actual_bootloader != BOOTLOADER_SHA256:
        raise EubError(
            f"Bootloader SHA-256 mismatch:\n  expected {BOOTLOADER_SHA256}\n"
            f"  actual   {actual_bootloader}"
        )
    print(f"[+] Bootloader SHA-256 verified: {actual_bootloader}")

    print("[*] Extracting Android OS images from inner factory ZIP")
    with zipfile.ZipFile(inner_zip) as zf:
        members = {rename_long_paths(n): n for n in zf.namelist()}
        for image in REQUIRED_IMAGES:
            if image not in members:
                raise EubError(f"{image} not found inside {inner_zip.name}")
            target = images_dir / image
            if target.exists() and target.stat().st_size == zf.getinfo(members[image]).file_size:
                continue
            _extract_member(zf, members[image], target)
    print(f"[+] Extracted {len(REQUIRED_IMAGES)} OS images to {images_dir}")

    print("[*] Extracting bootloader stages from FBPK")
    extract_bootloader_stages(bootloader, stages_dir)
    return {
        "factory_dir": factory_dir,
        "bootloader": bootloader,
        "radio": radio,
        "inner_zip": inner_zip,
        "images_dir": images_dir,
        "stages_dir": stages_dir,
    }


def ensure_lpmake(work: Path, override: str | Path | None = None) -> Path:
    if override:
        path = Path(override).expanduser().resolve()
        if not path.exists():
            raise EubError(f"lpmake not found: {path}")
        return path
    path = work / "bin" / "lpmake"
    if path.exists() and sha256_file(path) == LPM_SHA256:
        path.chmod(0o755)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    download(LPM_URL, path, LPM_SHA256, label="lpmake (x86_64)")
    path.chmod(0o755)
    return path


def ensure_platform_tools(work: Path, fastboot_override: str | Path | None = None) -> Path:
    if fastboot_override:
        path = Path(fastboot_override).expanduser().resolve()
        if not path.exists():
            raise EubError(f"fastboot not found: {path}")
        return path
    tools_dir = work / "platform-tools"
    fastboot = tools_dir / "fastboot"
    if fastboot.exists():
        fastboot.chmod(0o755)
        return fastboot

    zip_path = work / PLATFORM_TOOLS_ZIP_NAME
    if zip_path.exists():
        try:
            with zipfile.ZipFile(zip_path):
                pass
        except zipfile.BadZipFile:
            zip_path.unlink(missing_ok=True)
    if not zip_path.exists():
        download(PLATFORM_TOOLS_URL, zip_path, label="Android platform-tools")
    print("[*] Extracting Android platform-tools")
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(work)
    for name in ("fastboot", "adb", "make_f2fs", "make_f2fs_casefold", "mke2fs"):
        p = tools_dir / name
        if p.exists():
            p.chmod(0o755)
    if not fastboot.exists():
        raise EubError("platform-tools archive did not contain platform-tools/fastboot")
    return fastboot


def prepare_assets(
    work: Path,
    factory_zip: str | Path | None = None,
    *,
    lpmake_override: str | Path | None = None,
    fastboot_override: str | Path | None = None,
    force_download: bool = False,
) -> dict[str, Path | str]:
    """Download/verify the official Oct-2025 build, extract it, and prepare host tools."""
    work = Path(work).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    print(f"[*] Work directory: {work}")

    if factory_zip:
        factory_zip_path = Path(factory_zip).expanduser().resolve()
        if not factory_zip_path.exists():
            raise EubError(f"Factory ZIP not found: {factory_zip_path}")
        actual = sha256_file(factory_zip_path)
        if actual != FACTORY_SHA256:
            raise EubError(
                f"Factory ZIP SHA-256 mismatch:\n  expected {FACTORY_SHA256}\n"
                f"  actual   {actual}\n  file: {factory_zip_path}"
            )
        print(f"[+] Factory ZIP SHA-256 verified: {actual}")
    else:
        factory_zip_path = work / FACTORY_ZIP_NAME
        if force_download and factory_zip_path.exists():
            factory_zip_path.unlink()
        if factory_zip_path.exists():
            actual = sha256_file(factory_zip_path)
            if actual != FACTORY_SHA256:
                if force_download:
                    factory_zip_path.unlink()
                else:
                    raise EubError(
                        f"Cached factory ZIP has wrong SHA-256: {factory_zip_path}\n"
                        "Re-run with --force-download or delete the file."
                    )
            else:
                print(f"[+] Factory ZIP SHA-256 verified: {actual}")
        if not factory_zip_path.exists():
            download(FACTORY_URL, factory_zip_path, FACTORY_SHA256, label=f"{FACTORY_ZIP_NAME} ({FACTORY_BUILD})")

    assets = extract_factory_assets(factory_zip_path, work)
    lpmake = ensure_lpmake(work, lpmake_override)
    fastboot = ensure_platform_tools(work, fastboot_override)
    print(f"[+] lpmake:   {lpmake}")
    print(f"[+] fastboot: {fastboot}")
    assets["factory_zip"] = str(factory_zip_path)
    assets["lpmake"] = str(lpmake)
    assets["fastboot"] = str(fastboot)
    return assets
