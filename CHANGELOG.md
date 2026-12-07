# Changelog

## 1.1.3 — 2026-12-07

- Refresh the picture settings automatically after changing the picture mode,
  so brightness and the other per-mode values update without pressing
  **Refresh**.

## 1.1.2 — 2026-12-04

- Fix picture-mode codes: DisplayHDR is VCP `0x2D = 0x0103` (259) on OLED
  models such as the Odyssey G73SH, and quick modes now use the active PC/AV
  table instead of hard-coded PC values.

## 1.1.1 — 2026-12-03

- Package metadata: require glibc 2.35+ on deb/rpm; install Qt system
  libraries in CI before running tests.

## 1.1.0 — 2026-12-03

- Initial public release.
- Direct DDC/CI backend that works through DisplayPort MST docks where
  ddcutil's combined transaction fails.
- Picture, game, HDR, input, audio, white balance and raw VCP controls.
- Saved presets with save/apply/rename/delete.
- Cross-distro installers and release CI: `.deb`, `.rpm`, AppImage, portable
  tarball, Python wheel and sdist.
