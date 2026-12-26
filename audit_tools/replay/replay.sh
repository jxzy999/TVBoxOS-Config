#!/bin/bash
# Use an isolated API 23 emulator. No playback, no externally delivered code.
set -euo pipefail
cd "$(dirname "$0")"
work=${1:?absolute path to fresh scratch directory}
live=${2:?absolute path to livecheck}
src=${3:?absolute path to X3 app/src/main/java/com/github/tvbox/osc}
gson=${4:?absolute path to gson-2.10.1.jar}
out=${5:?absolute result path}
[[ "$ANDROID_SERIAL" == emulator-* && "$work" == /* ]]
[[ "$(adb shell getprop ro.build.version.sdk | tr -d '\r')" == 23 ]]
[[ -z "$(adb shell 'ip route; ip -6 route' | tr -d '\r')" ]]
umask 077
mkdir "$work" "$work/classes" "$work/assets"
parser="$src/util/live/TxtSubscribe.java"
defaults="$src/util/DefaultConfig.java"
# Compile just the parser's own helper verbatim, excluding unrelated app dependencies.
{
    echo 'package com.github.tvbox.osc.util; import com.google.gson.JsonObject; public class DefaultConfig {'
    sed -n '/^    public static String safeJsonString(JsonObject /,/^    }/p' "$defaults"
    echo '}'
} > "$work/DefaultConfig.java"
cp "$live"/L??-L???.body "$work/assets/"
tool="$ANDROID_HOME/build-tools/35.0.0"
sdk="$ANDROID_HOME/platforms/android-33/android.jar"
javac --release 8 -cp "$sdk:$gson" -d "$work/classes" Replay.java "$parser" "$work/DefaultConfig.java"
jar cf "$work/replay.jar" -C "$work/classes" .
"$tool/d8" --lib "$sdk" --min-api 23 --output "$work" "$work/replay.jar" "$gson"
"$tool/aapt" package -f -I "$sdk" -M AndroidManifest.xml -A "$work/assets" -F "$work/raw.apk"
(cd "$work"; "$tool/aapt" add raw.apk classes.dex)
"$tool/zipalign" -f 4 "$work/raw.apk" "$work/aligned.apk"
keytool -genkeypair -alias probe -storepass android -keypass android -keystore "$work/local.jks" -dname CN=Offline -keyalg RSA -validity 30
"$tool/apksigner" sign --ks "$work/local.jks" --ks-pass pass:android --out "$work/check.apk" "$work/aligned.apk"
adb install "$work/check.apk" | grep -F Success
python3 record.py "$live" "$parser" "$defaults" "$gson" "$out"
