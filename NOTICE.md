# Attribution and credits

This project is an independent implementation of the USB-boot recovery chain
described in:

- **Guanxing (hhj4ck), "Tales from the Pixel bootrom (Part 3): Booting a Pixel
  from USB"** — https://hhj4ck.github.io/en/pixel-bootrom-part3.html
- Related parts: Part 1 (https://hhj4ck.github.io/en/pixel-bootrom-part1.html)
  and Part 2 (https://hhj4ck.github.io/en/pixel-bootrom-part2.html)
- CVE-2026-0124 (Pixel boot ROM EP0 bug)

The transport, FBPK/image parsing and stage-serving code in this repository is
derived from the MIT-licensed `pixel-eub` project
(https://github.com/hurmichov/pixel-eub) by its contributors.

Runtime downloads (not bundled in this repository):

- Official Google Pixel 8 factory image `BP3A.251005.004.B1` — Google
  (`https://dl.google.com/dl/android/aosp/`), verified by SHA-256.
- Android SDK Platform-Tools — Google
  (`https://dl.google.com/android/repository/platform-tools-latest-linux.zip`).
- Prebuilt `lpmake` from `Rprop/aosp15_partition_tools` (AOSP
  `system/extras/partition_tools`, android-15.0.0_r25) — used to build
  `super.img` on the host without requiring `fastbootd`.
