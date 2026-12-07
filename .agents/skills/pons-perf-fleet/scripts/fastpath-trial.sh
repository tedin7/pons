#!/usr/bin/env bash
# Fast pons-fastpath / pons-tools Inner-Loop trial on arvos-next (~12s):
#   1. Runs immutable evaluator (hard gate: x5_leaked_mask=0, parity_ok=1, svc_total==svc_x5_cleared)
#   2. Builds pons-tools-<ver>.tar.xz
#   3. Prints exact byte size and SHA-256 for Component.kt
#
# Usage: fastpath-trial.sh <tools-version> [local-sync-repo-dir]
set -euo pipefail

VER="${1:?usage: fastpath-trial.sh <tools-version> [local-repo-to-sync]}"
LOCAL_REPO="${2:-}"

if [[ -n "$LOCAL_REPO" ]]; then
  echo "=== Syncing tools/compat & tools/input from $LOCAL_REPO -> arvos-next:/root/pons-wt-fastpath ==="
  sh -n "$LOCAL_REPO"/tools/input/bin/pons-proton "$LOCAL_REPO"/tools/input/bin/pons-game "$LOCAL_REPO"/tools/input/bin/pons-steam
  tar -C "$LOCAL_REPO" -cf - tools/compat tools/input | ssh arvos-next 'tar -C /root/pons-wt-fastpath -xf -'
fi

ssh arvos-next "set -euo pipefail
  echo '=== [1/2] Running immutable fastpath evaluator ==='
  OUT=\$(/root/pons-bench/eval_fastpath_immutable.sh /root/pons-wt-fastpath)
  echo \"\$OUT\"
  echo \"\$OUT\" | grep -q '^x5_leaked_mask=0$' || { echo 'HARD GATE FAILED: x5 register leaked!' >&2; exit 1; }
  echo \"\$OUT\" | grep -q '^parity_ok=1$'      || { echo 'HARD GATE FAILED: parity check failed!' >&2; exit 1; }
  SVC_TOT=\$(echo \"\$OUT\" | sed -n 's/^svc_total=\([0-9]*\) .*/\1/p')
  SVC_CLR=\$(echo \"\$OUT\" | sed -n 's/.*svc_x5_cleared=\([0-9]*\).*/\1/p')
  [ -n \"\$SVC_TOT\" ] && [ \"\$SVC_TOT\" = \"\$SVC_CLR\" ] || { echo \"HARD GATE FAILED: svc_total=\$SVC_TOT != svc_x5_cleared=\$SVC_CLR\" >&2; exit 1; }

  echo '=== [2/2] Building pons-tools-${VER}.tar.xz ==='
  cd /root/pons-wt-fastpath
  tools/input/build.sh '${VER}'
  TAR='/root/pons-work/out/pons-tools-${VER}.tar.xz'
  printf 'BUILT: %s\nsize=%s\nsha256=%s\n' \"\$TAR\" \"\$(stat -c %s \"\$TAR\")\" \"\$(sha256sum \"\$TAR\" | awk '{print \$1}')\"
"
