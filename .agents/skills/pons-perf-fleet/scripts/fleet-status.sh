#!/usr/bin/env bash
# Quick 2-second health check across Tablet (ADB), proxmox (build farm), and arvos-next (yardsticks/publishing).
set -euo pipefail

SERIAL="${PP_SERIAL:-100.69.75.43:5555}"

echo "=== [1/3] TABLET (OnePlus Pad 3, ADB=$SERIAL) ==="
adb devices -l
if adb -s "$SERIAL" get-state >/dev/null 2>&1; then
  adb -s "$SERIAL" shell '
    echo "Pons pkg: $(dumpsys package io.github.pons | grep -E "versionCode|versionName" | tr "\n" " ")"
    echo "Battery/Temp: $(dumpsys battery | grep -E "level:|temperature:" | tr "\n" " ")"
    echo "Free /data: $(df -h /data | tail -1)"
    run-as io.github.pons sh -c "
      echo -n \"Markers: \"
      for f in /data/user/0/io.github.pons/files/components/*; do
        [ -f \"\$f\" ] && printf \"%s=%s \" \"\$(basename \"\$f\")\" \"\$(cat \"\$f\")\"
      done
      echo
    "
  '
else
  echo "WARNING: ADB $SERIAL not reachable! Re-enable Wireless Debugging and run: adb connect <ip>:<port> && adb tcpip 5555 && adb connect $SERIAL"
fi

echo ""
echo "=== [2/3] PROXMOX (Build Farm: Box64 / Mesa / Gradle APK) ==="
ssh -o ConnectTimeout=5 proxmox '
  uptime
  echo "Box64 Ninja cache: $(ls -d /root/pons-work/box64-latest-cache/b/build.ninja 2>/dev/null || echo MISSING)"
  echo "Android SDK: $(ls /opt/android-sdk/platforms 2>/dev/null | tr "\n" " ") | Gradle: $(ls -d /opt/gradle-8.11.1/bin/gradle 2>/dev/null || echo MISSING)"
  echo "Signing keys: $(ls /root/pons-work/keys/pons-release.jks 2>/dev/null || echo MISSING)"
'

echo ""
echo "=== [3/3] ARVOS-NEXT (Yardsticks: QEMU / Box64Test / Fastpath / GitHub) ==="
ssh -o ConnectTimeout=5 arvos-next '
  uptime
  echo "Worktrees: fastpath=$(git -C /root/pons-wt-fastpath rev-parse --short HEAD 2>/dev/null || echo NONE) box64=$(git -C /root/pons-wt-box64 rev-parse --short HEAD 2>/dev/null || echo NONE)"
  echo "tedin7/box64: $(git -C /root/pons-work/tedin7-box64 branch --show-current 2>/dev/null || echo NONE) @ $(git -C /root/pons-work/tedin7-box64 rev-parse --short HEAD 2>/dev/null || echo NONE)"
  echo "Ledger entries: $(wc -l < /root/pons-bench/optimization_ledger.jsonl 2>/dev/null || echo 0)"
  echo "Docker images: $(docker images --format "{{.Repository}}" | grep "^pons-" | sort -u | tr "\n" " ")"
'
