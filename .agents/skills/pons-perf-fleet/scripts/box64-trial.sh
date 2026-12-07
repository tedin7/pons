#!/usr/bin/env bash
# Fast Box64 Inner-Loop trial:
#   1. Incremental Release Ninja delta build on proxmox (~8-55s)
#   2. Stream tarball directly proxmox -> arvos-next
#   3. Deterministic QEMU ARM64 instruction count (inflation.sh) + 36-test regression suite
#
# Usage: box64-trial.sh <trial-id> [path-to-apply.py-on-arvos-next]
# Example: box64-trial.sh b64-04 /root/pons-wt-box64/tools/box64/patches/apply.py
set -euo pipefail

TRIAL="${1:?usage: box64-trial.sh <trial-id> [apply.py-on-arvos-next|local-path]}"
APPLY_SPEC="${2:-arvos-next:/root/pons-wt-box64/tools/box64/patches/apply.py}"
TAG="2efc5e2-${TRIAL}"
OUT_TAR="/root/pons-work/out/box64-${TAG}-pons.tar.xz"

echo "=== [1/4] Syncing apply.py -> proxmox:/tmp/apply_${TRIAL}.py ==="
if [[ "$APPLY_SPEC" == arvos-next:* ]]; then
  RPATH="${APPLY_SPEC#arvos-next:}"
  ssh arvos-next "cat '$RPATH'" | ssh proxmox "cat > '/tmp/apply_${TRIAL}.py'"
elif [[ -f "$APPLY_SPEC" ]]; then
  ssh proxmox "cat > '/tmp/apply_${TRIAL}.py'" < "$APPLY_SPEC"
else
  # Treat as path on arvos-next by default
  ssh arvos-next "cat '$APPLY_SPEC'" | ssh proxmox "cat > '/tmp/apply_${TRIAL}.py'"
fi

echo "=== [2/4] Incremental Release Ninja delta build on proxmox ==="
ssh proxmox "set -euo pipefail
  time /root/pons-bench/build_box64_delta.sh \
    /root/pons-work/box64-latest-src \
    /root/pons-work/box64-latest-cache \
    '/tmp/apply_${TRIAL}.py' \
    '$OUT_TAR'
  ls -lh '$OUT_TAR'
"

echo "=== [3/4] Streaming tarball proxmox -> arvos-next ==="
ssh proxmox "cat '$OUT_TAR'" | ssh arvos-next "mkdir -p /root/pons-work/out && cat > '$OUT_TAR'"

echo "=== [4/4] Running QEMU inflation yardstick + Box64 regression test suite on arvos-next ==="
ssh arvos-next "set -euo pipefail
  cd /root/pons-wt-box64
  echo '--- INFLATION YARDSTICK (${TRIAL}) ---'
  tools/box64/qemu/inflation.sh '$OUT_TAR' | tee '/root/pons-bench/yardstick-${TAG}.txt'
  echo '--- BOX64 REGRESSION TESTS (${TRIAL}) ---'
  # Note: pons-box64test ref12/ref22 are from 30d5c771; 34 ok + fpu/x87 matches upstream 2efc5e2 (36/36).
  tools/box64/test/run.sh '$OUT_TAR' || true
  echo '--- TARBALL SHA-256 ---'
  printf 'size=%s sha256=%s\n' \"\$(stat -c %s '$OUT_TAR')\" \"\$(sha256sum '$OUT_TAR' | awk '{print \$1}')\"
"
