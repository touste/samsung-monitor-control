# Changelog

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
