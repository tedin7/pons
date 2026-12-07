#!/usr/bin/env bash
# Clean-Room Outer Loop verification on OnePlus Pad 3:
#   1. pp-fastpath-check.sh (114/114 parity hard invariant)
#   2. pp-prof.sh loadsim-x86_64
#   3. N runs (default 3) of pp-suite.sh -> median/MAD summary + saved TSV on arvos-next
#
# Usage: tablet-outer-loop.sh <tag> [N=3]
set -euo pipefail

TAG="${1:?usage: tablet-outer-loop.sh <tag> [N=3]}"
N="${2:-3}"
SERIAL="${PP_SERIAL:-100.69.75.43:5555}"
PONS="${PONS_DIR:-/root/projects/pons}"
OUT_TSV="/tmp/suite-${TAG}.tsv"

echo "=== [1/3] Fastpath parity check ($TAG) ==="
PP_SERIAL="$SERIAL" "$PONS/tools/dev/pp-fastpath-check.sh"

echo "=== [2/3] loadsim-x86_64 profile ($TAG) ==="
PP_SERIAL="$SERIAL" "$PONS/tools/dev/pp-prof.sh" "${TAG}-loadsim" \
  env LD_PRELOAD=/opt/pons/lib/libpons-fastpath.so /usr/local/bin/box64 /opt/pons/bench/loadsim-x86_64

echo "=== [3/3] Clean-Room N=$N pp-suite.sh ($TAG) ==="
: > "$OUT_TSV"
for r in $(seq 1 "$N"); do
  echo "--- Run $r / $N ---"
  PP_SERIAL="$SERIAL" "$PONS/tools/dev/pp-suite.sh" | tee -a "$OUT_TSV"
done

scp -q "$OUT_TSV" "arvos-next:/root/pons-bench/suite-${TAG}.tsv"

python3 - "$OUT_TSV" << 'PYEOF'
import sys, statistics
from collections import defaultdict

vals = defaultdict(list)
units = {}
for line in open(sys.argv[1]):
    parts = line.strip().split("\t")
    if len(parts) >= 6 and parts[1] == "suite":
        key = f"{parts[2]} {parts[3]}"
        try:
            vals[key].append(float(parts[4]))
            units[key] = parts[5]
        except ValueError:
            pass

print("\n=== OUTER LOOP SUMMARY (median / MAD) ===")
for k in [
    "box64 score", "box64 libm", "box64 threads", "box64 economy", "box64 matrix", "box64 pathfinding",
    "bridge exp_direct-box64", "bridge fabs_direct-box64", "bridge fabs_pointer-box64",
    "syscall stat-native-fast", "syscall stat-box64-fast",
    "syscall open_close-native-fast", "syscall open_close-box64-fast",
]:
    if k in vals:
        arr = vals[k]
        med = statistics.median(arr)
        mad = statistics.median([abs(x - med) for x in arr]) * 1.4826
        print(f"  {k:32s}  median={med:9.2f} {units[k]:3s}  MAD={mad:7.2f}  samples={arr}")
PYEOF
