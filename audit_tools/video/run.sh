#!/usr/bin/env bash
# Keep private build assets and local signing keys outside the repository.
set -euo pipefail
cd "$(dirname "$0")"
: "${ANDROID_HOME:?set ANDROID_HOME}" "${ANDROID_SERIAL:?set ANDROID_SERIAL}"
[[ "$ANDROID_SERIAL" =~ ^emulator-[0-9]+$ ]] || exit 1
[[ "$(adb -s "$ANDROID_SERIAL" shell getprop ro.kernel.qemu | tr -d '\r')" == 1 ]] || exit 1
work=$(mktemp -d "${TMPDIR:-/tmp}/x3-video.XXXXXXXX")
printf 'Scratch directory: %s\n' "$work"
python3 verify.py fetch "$work"
bash build.sh "$work"
adb -s "$ANDROID_SERIAL" install -r "$work/probe.apk"
python3 record.py "$work"
python3 verify.py evidence "$work"
