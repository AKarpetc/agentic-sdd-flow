---
name: ios-screenshots
description: >
  Take App Store screenshots of an iOS app — raw captures in demo mode on the right simulators (iPhone 6.9"
  1320×2868, 6.5" 1284×2778, iPad 13" 2064×2752), status bar 9:41, then captioned marketing panels without alpha,
  ready for upload. Use for "store screenshots", "update the App Store screenshots", «сделай скриншоты для стора».
  Settings from the ios-build skill (screenshots_script, store_screenshots, demo_args).
argument-hint: "<project-dir> [--iphone-only] [--ipad-only] [locale ...]"
model: sonnet
context: fork
agent: general-purpose
allowed-tools: Bash, Read, Glob, Grep
---

Execute immediately; do not ask for clarification.

## 1. Use the project's own pipeline first

When the project config names `screenshots_script` (raw captures) and `store_screenshots` (panels), read their
header comments and run them; placeholders `{udid}`, `{raw}`, `{out}` are filled from the resolved settings
(`ios_config.py`, skill `ios-build`).

## 2. No pipeline yet: capture with the pack's scripts

1. Demo mode in the app: a launch argument that seeds data and opens a screen (`-demo -screen <name>`), no network,
   no real purchases, compiled only in Debug. Without it, propose adding one before capturing.
2. A simulator per size: iPhone 6.9" (1320×2868, e.g. a Pro Max); iPhone 6.5" (1284×2778) if the listing needs it;
   iPad 13" (2064×2752) for iPad apps. Create each once with `xcrun simctl create`.
3. Per simulator and screen:
   ```bash
   bash <asf-swift root>/skills/ios-screenshots/scripts/capture.sh <udid> <bundle_id> raw/<device>/<screen>.png \
     [--dark] -- -demo -screen <screen> -AppleLocale en_US -AppleLanguages "(en)"
   ```
   A screen that needs taps: capture it in a UI test with `XCTAttachment(screenshot:)` and export the attachments
   (skill `ios-e2e` prints their folder).
4. Panels: a caption above a framed screen, drawn by a small script in the project (Pillow or Core Graphics),
   saved as RGB PNG without alpha.
5. Commit the scripts in the project and add `screenshots_script` and `store_screenshots` to its config.

## 3. Check before upload

- `bash <asf-swift root>/skills/ios-screenshots/scripts/check.sh out/*.png` — every file at an accepted size with no
  alpha channel.
- Status bar 9:41, full battery, no debug overlays, no real personal data, text in the listing's language.
- Every claim on a panel matches what the build does.
- Read two or three panels as images and look at them.

Uploading to App Store Connect, signing and release metadata are project extensions, not part of this skill.

## Output

```
## Screenshots: <app> <version>
| Device | Screen | Raw | Panel | Size | Alpha |
|---|---|---|---|---|---|
| iPhone 6.9" | home | ✓ | ✓ | 1320×2868 | no |
Folder: <out>
```
