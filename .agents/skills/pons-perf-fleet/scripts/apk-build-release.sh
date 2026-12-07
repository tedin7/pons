#!/usr/bin/env bash
# Fast end-to-end Pons APK build (+ optional GitHub components publish & tablet install).
# Uses Gradle 8.11.1 + Android SDK 35 + NDK 27.2 + release signing keystore on proxmox (~31s incremental).
#
# Usage: apk-build-release.sh [--publish] [--install] [--skip-tests]
set -euo pipefail

PONS="${PONS_DIR:-/root/projects/pons}"
SERIAL="${PP_SERIAL:-100.69.75.43:5555}"
PUBLISH=0
INSTALL=0
SKIP_TESTS=0

for a in "$@"; do
  case "$a" in
    --publish) PUBLISH=1 ;;
    --install) INSTALL=1 ;;
    --skip-tests) SKIP_TESTS=1 ;;
    *) echo "unknown arg: $a" >&2; exit 2 ;;
  esac
done

VER=$(sed -n 's/.*versionName = "\([^"]*\)".*/\1/p' "$PONS/app/build.gradle.kts" | head -n 1)
echo "=== Building Pons v${VER} APK on proxmox ==="

if [ "$PUBLISH" = 1 ]; then
  echo "=== Verifying & publishing components in arvos-next:/root/pons-work/release-out/ ==="
  tar -C "$PONS" -cf - app/src/main/java/io/github/pons/linux/Component.kt | ssh arvos-next 'mkdir -p /root/pons-work/pub && tar -C /root/pons-work/pub -xf -'
  ssh arvos-next 'set -euo pipefail
    cd /root/pons-work/pub
    UPLOAD=()
    for f in /root/pons-work/release-out/*.tar.xz; do
      [ -f "$f" ] || continue
      base=$(basename "$f")
      if grep -q "$base" app/src/main/java/io/github/pons/linux/Component.kt; then
        actual=$(sha256sum "$f" | awk "{print \$1}")
        grep -q "$actual" app/src/main/java/io/github/pons/linux/Component.kt || { echo "SHA MISMATCH for $base: $actual" >&2; exit 1; }
        echo "  SHA OK: $base ($actual)"
        UPLOAD+=("$f")
      fi
    done
    [ "${#UPLOAD[@]}" -gt 0 ] && gh release upload components -R tedin7/pons --clobber "${UPLOAD[@]}"
  '
fi

echo "=== Syncing $PONS -> proxmox:/root/pons ==="
tar -C "$PONS" --exclude=.git --exclude=build --exclude=app/build --exclude=.gradle --exclude=out -cf - . \
  | ssh proxmox 'mkdir -p /root/pons && tar -C /root/pons -xf -'

TASKS="assembleDebug assembleRelease"
[ "$SKIP_TESTS" = 0 ] && TASKS="testDebugUnitTest verifyPaparazziDebug $TASKS"

ssh proxmox "set -euo pipefail
  cat << 'EOF' > /root/pons/local.properties
sdk.dir=/opt/android-sdk
pons.signing.storeFile=/root/pons-work/keys/pons-release.jks
pons.signing.passwordFile=/root/pons-work/keys/storepass
EOF
  cd /root/pons
  export ANDROID_HOME=/opt/android-sdk
  /opt/gradle-8.11.1/bin/gradle --no-daemon $TASKS
"

mkdir -p "$PONS/out"
scp -q proxmox:/root/pons/app/build/outputs/apk/debug/app-debug.apk "$PONS/out/pons-${VER}-debug.apk"
scp -q proxmox:/root/pons/app/build/outputs/apk/release/app-release.apk "$PONS/out/pons-${VER}-release.apk"
ls -lh "$PONS/out/pons-${VER}-debug.apk" "$PONS/out/pons-${VER}-release.apk"

if [ "$INSTALL" = 1 ]; then
  echo "=== Installing Debug APK on $SERIAL ==="
  adb -s "$SERIAL" install -r "$PONS/out/pons-${VER}-debug.apk"
  adb -s "$SERIAL" shell 'dumpsys package io.github.pons | grep -E "versionCode|versionName"'
fi
