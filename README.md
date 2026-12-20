# arb-ripper-zuma

**Boot-ROM → patched USB boot chain → fastboot → full factory restore for the
Pixel 8 (`shiba` / Tensor G3 / `zuma`).**

This is a working, end-to-end implementation of the USB-boot recovery chain
described in **Guanxing's “Tales from the Pixel bootrom (Part 3): Booting a
Pixel from USB”**:
https://hhj4ck.github.io/en/pixel-bootrom-part3.html
(see also Part 1/Part 2 and **CVE-2026-0124**).

It targets Pixel 8 devices on Google's **October 2025 build
`BP3A.251005.004.B1`** (`bootloader-shiba-ripcurrent-16.3-13642541.img`),
including devices affected by the **May 2025 anti-rollback bump** where older
USB recovery packs (ARB version 2) are rejected.

> **Tested end-to-end** on a Pixel 8 `shiba`: boot ROM exploit → ROMJACK shell →
> patched BL1/PBL/BL2/TZSW/ABL → fastboot with `unlocked: yes` → full factory
> flash → booting Android 16.

---

## Why the October 2025 build / May 2025 anti-rollback?

Google's **May 2025** Pixel update raised the bootloader anti-rollback version
on Pixel 6/Pixel 8 families. The October 2025 build used here is on
**anti-rollback version 3**, and its normal boot images carry mode flags `0x210`.
Older `tensor-usbdl` recovery packs are ARB version 2 / USB-mode images and fail
the ROM's header/anti-rollback checks.

The exploit bypasses the boot ROM entirely for BL1 (writes BL1 directly into RAM
and jumps to it), then patches the chain stage-by-stage in RAM as described in
the article. The official signed October 2025 bootloader/OS images are used as
the base because their code addresses match the article exactly.

- Factory build: `BP3A.251005.004.B1` (Android 16.0.0, Oct 2025)
- Factory ZIP:
  `shiba-bp3a.251005.004.b1-factory-205f2924.zip`
- Factory SHA-256:
  `205f292497fe94ffc4c7061c9d3d16dc80b341c3f82d7361bc242c895097f891`
- Bootloader SHA-256:
  `181acebcd330d009e9293b35e3fc962f3e25efb3af9b1ae349b3d7483cd5e9c0`

---

## What the tool does

`python3 arb_ripper.py all` runs everything:

1. **Prepare (`prepare`)**
   - Downloads the official Google factory ZIP above (or uses `--factory-zip`)
     and verifies its SHA-256.
   - Extracts the official bootloader FBPK, radio package, and Android images
     (`boot`, `init_boot`, `dtbo`, `vendor_boot`, `system`, `product`, etc.).
   - Extracts and byte-validates the stages from the FBPK bootloader.
   - Applies all required patches into `work/patched/` (see
     [`docs/PATCHES.md`](docs/PATCHES.md)).
   - Downloads pinned host tools: Android Platform-Tools (`fastboot`) and
     `lpmake` (x86_64, SHA-256 verified).
   - Builds `work/super.img` with the correct Pixel 8 dynamic-partition layout.
2. **Exploit (`exploit`)**
   - Waits for the phone in boot ROM mode (`18d1:4f00`), triggers the EP0 bug,
     starts the ROMJACK EL3 shell, and runs PING/READ/WRITE/EXEC self-tests.
   - Plays 3 beeps + desktop notification once PS_HOLD is set → **release the
     buttons immediately**.
   - Writes patched BL1, clears the boot flag, executes BL1, and serves
     patched stages over USB: BL1 → PBL → BL2 → ABL/TZSW/LDFW/BL31.
   - Patched ABL forces the lock-state query to report **unlocked**, so it lands
     in fastboot (`18d1:4ee0`) with `unlocked: yes`. If the battery is low, ABL
     can sit on the charging icon first; the script waits for the handoff.
3. **Flash (`flash`)**
   - Verifies product `shiba`, `unlocked: yes`, and one fastboot device.
   - Flashes stock bootloader package, radio package, active-slot boot images,
     then the host-built 6 GiB `super.img`.
   - Erases `metadata`, wipes `userdata` (`format:f2fs` fallback), and reboots.
   - The stock bootloader and OS are now on UFS; Android's first boot and setup
     take several minutes. Keep the phone on the cable.

### Applied stage patches

| Stage | Change |
| --- | --- |
| BL1 | body verification returns success; skip GSA1 download/notify |
| PBL | body verification returns success; SMC `0x820000FA` returns error immediately |
| BL2 | skip GSAF request |
| TZSW | HWBCC flag-14 (`USE_GSA_FOR_RKP`) reads 0 at all four call sites |
| BL31 | untouched |
| ABL | lock-state query at `0xFFFF0000F8859030` forced to `unlocked` |

Full addresses/offsets: [`docs/PATCHES.md`](docs/PATCHES.md).

---

## Supported device

- **Pixel 8 only** — codename `shiba`, SoC `zuma` (Tensor G3 / GS301), ROM chip
  ID `09865001`.
- **October 2025 build `BP3A.251005.004.B1`** specifically. Patches validate
  expected bytes and will refuse a different build.
- Not for Pixel 8 Pro (`husky`) or Pixel 8a (`akita`).

> ⚠️ **Your own device only.** This tool wipes `userdata` (all personal data).
> Bootloader research/flashing can brick or void warranty. Read the warnings
> and make sure you have a charged battery and reliable USB data cable.

---

## Requirements

- Linux x86_64 (tested)
- Python 3.10+
- Internet access
- `pyusb` installed: `pip install -r requirements.txt`
- ~20 GB free disk space (factory ZIP ~3.5 GB, extracted images ~6.5 GB,
  `super.img` ~6 GB, platform-tools)
- USB permissions for `18d1:4f00` and `18d1:4ee0`:

```bash
sudo cp udev/99-pixel8.rules /etc/udev/rules.d/99-pixel8.rules
sudo udevadm control --reload-rules
sudo udevadm trigger
```

- A Pixel 8 with boot ROM USB recovery working (hold **Power + Vol Down +
  Vol Up** while plugging in). Keep the phone connected; PC USB supplies
  ~500 mA, so low-battery devices may sit on ABL's charging icon for a while
  before fastboot appears. The script waits (up to 15 minutes at the BL3B
  handoff) — **do not unplug**.

The script downloads Platform-Tools and `lpmake` automatically into `work/`.
If you prefer your own binaries, pass `--fastboot PATH` and `--lpmake PATH`.

---

## Quick start

```bash
git clone https://github.com/CoolerWithHeat/arb-ripper-zuma.git
cd arb-ripper-zuma
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python3 arb_ripper.py all
```

If you already downloaded the official factory ZIP:

```bash
python3 arb_ripper.py prepare --factory-zip /path/to/shiba-bp3a.251005.004.b1-factory-205f2924.zip
python3 arb_ripper.py exploit
python3 arb_ripper.py flash
```

### Physical button timing (important)

When the script reaches the exploit step, it waits for `18d1:4f00`:

1. Unplug the USB cable.
2. Hold **Power + Vol Down + Vol Up** together.
3. Plug the cable back into the PC while holding all three.
4. Keep holding until you hear **3 beeps** and see the notification
   **“ROMJACK ready - RELEASE ALL BUTTONS NOW”**.
5. **Release all three buttons immediately.** (Holding ~10 s triggers the
   long-press reset; the script has already set `PS_HOLD` by the cue, so the
   phone stays alive.)

Then leave the phone connected. After stage serving, fastboot appears
(`18d1:4ee0`), flashing runs automatically, and the phone reboots into Android.
First boot/setup can take several minutes.

### Subcommands

```text
python3 arb_ripper.py prepare   # download/verify Oct-2025 build, patch stages, build super.img
python3 arb_ripper.py exploit   # boot ROM exploit + patched USB chain -> fastboot
python3 arb_ripper.py flash     # flash factory image, wipe data, reboot
python3 arb_ripper.py all       # prepare + exploit + flash (default)
```

Options: `--work DIR`, `--factory-zip PATH`, `--fastboot PATH`, `--lpmake PATH`,
`--serial SERIAL`, `--force-download`, `--rebuild-super`, `--no-reboot`.

---

## Troubleshooting

- **`error getting device locked state -1`** / `unlocked: error`: stock ABL is
  running without GSA. Run the `exploit` step so the patched ABL is loaded in
  RAM, then flash **without rebooting**.
- **Charging battery icon after BL3B**: ABL entered low-battery charger mode.
  Keep the phone connected; once charged enough it switches to fastboot
  automatically. Another option is to charge first, then run the chain again.
- **`erase userdata` fails with `failed to wipe device -1`**: the script
  automatically falls back to `fastboot format:f2fs userdata`.
- **`no permissions`** from fastboot: install `udev/99-pixel8.rules` and
  re-plug the phone.
- **Fastboot fetch warnings** (`Fetching super ... Fetching restricted
  partition: super is not allowed`): harmless; the article's optional fetch
  allowlist patch is not needed and not applied.
- **Device already booted into Android**: to recover again you must re-enter
  boot ROM mode with the button combo (the exploit/chain lives only in RAM).
- **DPM placeholder**: 4096 zero bytes is intentional; larger placeholder
  caused EP2 stalls.

---

## AI assistance note (DeepSeek + OpenCode)

> **Advised:** use **DeepSeek** for assistance getting through this process,
> together with **OpenCode**. This implementation was developed and verified
> end-to-end with DeepSeek V4.1 Flash assistance inside OpenCode; combining the
> published research, exact October 2025 build matching, strict patch checks,
> USB diagnostics and iterative device-side testing was key to making it work.
> When followed exactly on a compatible Pixel 8 running the October 2025 build,
> this workflow has been verified end-to-end — we estimate **~99% success**
> (assuming correct device/build, sufficient battery/charge, reliable cable,
> and no other program holding the USB device). This is an estimate, not a
> guarantee.

---

## Credits & license

- Research and original chain: **Guanxing (hhj4ck)**,
  *Tales from the Pixel bootrom (Part 3)*.
- Transport/FBPK/protocol code derived from MIT-licensed `pixel-eub`
  contributors: https://github.com/hurmichov/pixel-eub
- Host tools fetched at runtime: Google factory image & Android Platform-Tools,
  `lpmake` from `Rprop/aosp15_partition_tools`.
- This repository is MIT licensed — see [`LICENSE`](LICENSE) and
  [`NOTICE.md`](NOTICE.md).
