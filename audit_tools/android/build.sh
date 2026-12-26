#!/bin/bash
set -eu
cd "$(dirname "$0")"
work=${1:?absolute scratch path}
cfg=${2:?path to X3 ConfigDocument.java}
gson=${3:?absolute path to gson jar}
tool="$ANDROID_HOME/build-tools/35.0.0"
sdk="$ANDROID_HOME/platforms/android-33/android.jar"
mkdir -p "$work/classes"
javac --release 8 -cp "$sdk:$gson" -d "$work/classes" Check.java "$cfg"
jar cf "$work/check.jar" -C "$work/classes" .
"$tool/d8" --lib "$sdk" --min-api 23 --output "$work" "$work/check.jar" "$gson"
"$tool/aapt" package -f -I "$sdk" -M AndroidManifest.xml -A "$work/assets" -0 jar -F "$work/raw.apk"
cd "$work"
"$tool/aapt" add raw.apk classes.dex
"$tool/zipalign" -f 4 raw.apk aligned.apk
if ! test -f local.jks; then
    keytool -genkeypair -alias probe -storepass android -keypass android -keystore local.jks -dname CN=Offline -keyalg RSA -validity 30
fi
"$tool/apksigner" sign --ks local.jks --ks-pass pass:android --out probe.apk aligned.apk
