#!/usr/bin/env bash
# Fast loopback ADB component deployment to OnePlus Pad 3 (150-770 MB/s).
# Handles local xz decompression (Android toybox tar lacks xz) and safe -C $ROOTFS extraction.
#
# Usage: tablet-deploy.sh [--check] [--wipe-wine] <tar.xz-or-arvos-next:/path ...>
# Example:
#   tablet-deploy.sh --check arvos-next:/root/pons-work/out/pons-tools-46.tar.xz \
#                            arvos-next:/root/pons-work/out/box64-2efc5e2-b64-04-pons.tar.xz
set -euo pipefail

SERIAL="${PP_SERIAL:-100.69.75.43:5555}"
RUN_CHECK=0
WIPE_WINE=0
ARGS=()

for a in "$@"; do
  case "$a" in
    --check) RUN_CHECK=1 ;;
    --wipe-wine) WIPE_WINE=1 ;;
    *) ARGS+=("$a") ;;
  esac
done

[ "${#ARGS[@]}" -gt 0 ] || { echo "usage: tablet-deploy.sh [--check] [--wipe-wine] <tar.xz ...>" >&2; exit 2; }

TMPD=$(mktemp -d /tmp/pons-deploy.XXXXXX)
trap 'rm -rf "$TMPD"' EXIT

if [ "$WIPE_WINE" = 1 ]; then
  adb -s "$SERIAL" shell 'run-as io.github.pons sh -c "rm -rf /data/user/0/io.github.pons/files/rootfs/opt/pons/wine /data/user/0/io.github.pons/files/rootfs/opt/pons/dxvk /data/user/0/io.github.pons/files/rootfs/opt/pons/share/PonsProton"'
fi

for spec in "${ARGS[@]}"; do
  base=$(basename "$spec")
  if [[ "$spec" == *:* ]] && [[ ! -f "$spec" ]]; then
    echo "Fetching $spec..."
    scp -q "$spec" "$TMPD/$base"
    local_xz="$TMPD/$base"
  else
    local_xz="$spec"
  fi

  tar_name="${base%.xz}"
  if [[ "$base" == *.tar.xz ]]; then
    xz -dc "$local_xz" > "$TMPD/$tar_name"
    local_tar="$TMPD/$tar_name"
  else
    local_tar="$local_xz"
  fi

  echo "Pushing $tar_name -> $SERIAL..."
  adb -s "$SERIAL" push "$local_tar" "/data/local/tmp/$tar_name"
  adb -s "$SERIAL" shell "run-as io.github.pons tar -xf '/data/local/tmp/$tar_name' -C /data/user/0/io.github.pons/files/rootfs"
  adb -s "$SERIAL" shell "rm -f '/data/local/tmp/$tar_name'"
  rm -f "$TMPD/$tar_name" "$TMPD/$base"
done

if [ "$RUN_CHECK" = 1 ]; then
  echo "=== Running pp-fastpath-check.sh ==="
  PP_SERIAL="$SERIAL" /root/projects/pons/tools/dev/pp-fastpath-check.sh
fi
echo "Deploy complete."
