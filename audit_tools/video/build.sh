#!/bin/bash
set -eu
cd "$(dirname "$0")"
work=${1:?absolute path to scratch directory with assets/0.mp4 and assets/1.mp4}
tool="${ANDROID_HOME:?}/build-tools/35.0.0"
sdk="$ANDROID_HOME/platforms/android-33/android.jar"
mkdir -p "$work/classes"
javac --release 8 -cp "$sdk" -d "$work/classes" Probe.java
"$tool/d8" --lib "$sdk" --min-api 23 --output "$work" "$work"/classes/dev/x3/offlinevideo/*.class
"$tool/aapt" package -f -I "$sdk" -M AndroidManifest.xml -A "$work/assets" -0 mp4 -F "$work/raw.apk"
cd "$work"
"$tool/aapt" add raw.apk classes.dex
"$tool/zipalign" -f 4 raw.apk aligned.apk
key="${ANDROID_USER_HOME:-$HOME/.android}/x3-noaa-test.jks"
mkdir -p "$(dirname "$key")"
if ! test -f "$key"; then
    keytool -genkeypair -alias probe -storepass android -keypass android -keystore "$key" -dname CN=Offline -keyalg RSA -validity 30
fi
"$tool/apksigner" sign --ks "$key" --ks-pass pass:android --out probe.apk aligned.apk
