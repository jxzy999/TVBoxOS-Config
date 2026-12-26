#!/bin/bash
set -eu
cd "$(dirname "$0")"
root=${1:?absolute private scratch path}
aar=${2:?absolute wrapper-android-2.1.0.aar path}
wrapper=${3:?absolute wrapper-java-2.1.0.jar path}
work="$root/scriptcheck"
tool="$ANDROID_HOME/build-tools/35.0.0"
sdk="$ANDROID_HOME/platforms/android-33/android.jar"
python3 -I stage.py "$root"
manifest=AndroidManifest.xml
sources=(Check.java)
if [[ "${4:-}" == --offline-modules ]]; then
    (cd ../.. && python3 -m audit_tools.scriptcheck.modules "$root")
    cp ModuleManifest.xml "$work/AndroidManifest.xml"
    manifest="$work/AndroidManifest.xml"
    sources+=(Offline.java)
fi
mkdir -p "$work/classes" "$work/lib/armeabi-v7a"
unzip -p "$aar" classes.jar > "$work/loader.jar"
unzip -p "$aar" jni/armeabi-v7a/libquickjs-android-wrapper.so > "$work/lib/armeabi-v7a/libquickjs-android-wrapper.so"
javac --release 8 -cp "$sdk:$wrapper:$work/loader.jar" -d "$work/classes" "${sources[@]}"
jar cf "$work/check.jar" -C "$work/classes" .
"$tool/d8" --lib "$sdk" --min-api 23 --output "$work" "$work/check.jar" "$wrapper" "$work/loader.jar"
"$tool/aapt" package -f -I "$sdk" -M "$manifest" -A "$work/assets" -F "$work/raw.apk"
cd "$work"
"$tool/aapt" add raw.apk classes.dex lib/armeabi-v7a/libquickjs-android-wrapper.so
"$tool/zipalign" -f 4 raw.apk aligned.apk
if ! test -f local.jks; then
    keytool -genkeypair -alias probe -storepass android -keypass android -keystore local.jks -dname CN=Offline -keyalg RSA -validity 30
fi
"$tool/apksigner" sign --ks local.jks --ks-pass pass:android --out probe.apk aligned.apk
"$tool/aapt" dump permissions probe.apk
