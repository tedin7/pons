#!/usr/bin/env bash
# Profile a real game or Wine+DXVK workload on the OnePlus Pad 3 with pp-prof.sh + thermals.
#
# Usage:
#   game-profile.sh <label> <command...>
# Examples:
#   game-profile.sh wine-dxdiag env WINEPREFIX=/root/.pons-wine-test DXVK_LOG_LEVEL=info /opt/pons/bin/pons-proton waitforexitandrun dxdiag.exe /t /tmp/dx.txt
#   game-profile.sh bannerlord-bench env DXVK_HUD=fps,frametimes,gpuload,pipelines /opt/pons/bin/pons-game bannerlord
set -euo pipefail

LABEL="${1:?usage: game-profile.sh <label> <command...>}"
shift
[ $# -gt 0 ] || { echo "missing command" >&2; exit 2; }

SERIAL="${PP_SERIAL:-100.69.75.43:5555}"
PONS="${PONS_DIR:-/root/projects/pons}"

echo "=== Pre-run thermals ($LABEL) ==="
adb -s "$SERIAL" shell 'dumpsys battery | grep -E "level:|temperature:" | tr "\n" " "; echo'

echo "=== Running pp-prof.sh $LABEL ==="
PP_SERIAL="$SERIAL" "$PONS/tools/dev/pp-prof.sh" "$LABEL" "$@"

echo "=== Post-run thermals ($LABEL) ==="
adb -s "$SERIAL" shell 'dumpsys battery | grep -E "level:|temperature:" | tr "\n" " "; echo'
