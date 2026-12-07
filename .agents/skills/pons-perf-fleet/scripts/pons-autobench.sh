#!/usr/bin/env bash
# Autonomous Game Debug, Visual Control & Full Benchmark Harness for Pons (OnePlus Pad 3).
# Lets an AI agent independently launch a game through the real Pons APK (AhbFrames + Audio),
# see the live screen, click/type/move/rotate 3D camera, and record structured FPS + frametime +
# 1% low + Adreno 830 GPU hardware counters + CPU/proot/audio/thermal telemetry.
#
# Subcommands:
#   pons-autobench.sh launch <program> [--title <name>] [--bench-log <file>] [--hud]
#   pons-autobench.sh stop
#   pons-autobench.sh see [out.png] [--crop-pons]
#   pons-autobench.sh act "<macro-lines>"  |  pons-autobench.sh act --file <macro-file>
#   pons-autobench.sh record <tag> <seconds> [--bench-log <file>] [--macro <macro-file>]
#
# Macro DSL (one action per line; '#' comments allowed):
#   move <x> <y>                 Move X11 cursor to absolute coordinates
#   click <x> <y>                Left-click at (x, y)
#   rclick <x> <y>               Right-click at (x, y)
#   rel <dx> <dy>                Relative mouse delta (3D camera / pointer-lock games)
#   orbit <steps> <dx> <ms>      Smooth 3D camera pan: <steps> times (rel <dx> 0 + sleep <ms>)
#   hold <key> <ms>              Hold key (w/a/s/d/space/shift/esc/enter/tab/f1..f12/up/down/left/right or hex keysym)
#   tap <key>                    Press & release key
#   type <text>                  Type ASCII characters
#   sleep <ms>                   Wait <ms> milliseconds
set -euo pipefail

SERIAL="${PP_SERIAL:-100.69.75.43:5555}"
PONS="${PONS_DIR:-/root/projects/pons}"
CMD="${1:?usage: pons-autobench.sh <launch|stop|see|act|record> ...}"
shift

compile_macro() {
  python3 - << 'PYEOF'
import sys

KEYMAP = {
    "enter": "ff0d", "return": "ff0d", "esc": "ff1b", "escape": "ff1b",
    "tab": "ff09", "space": "0020", "backspace": "ff08",
    "up": "ff52", "down": "ff54", "left": "ff51", "right": "ff53",
    "shift": "ffe1", "lshift": "ffe1", "ctrl": "ffe3", "lctrl": "ffe3", "alt": "ffe9",
    "f1": "ffbe", "f2": "ffbf", "f3": "ffc0", "f4": "ffc1", "f5": "ffc2",
    "f6": "ffc3", "f7": "ffc4", "f8": "ffc5", "f9": "ffc6", "f10": "ffc7",
    "f11": "ffc8", "f12": "ffc9",
}

def keysym(tok):
    lo = tok.lower()
    if lo in KEYMAP:
        return KEYMAP[lo]
    if len(tok) == 1:
        return f"{ord(tok):x}"
    return tok  # raw hex keysym

for raw in sys.stdin:
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    parts = line.split()
    op = parts[0].lower()
    if op == "move":
        print(f"M {int(parts[1])} {int(parts[2])}")
    elif op == "click":
        x, y = int(parts[1]), int(parts[2])
        print(f"M {x} {y}\nS 40\nB 1 1\nS 60\nB 1 0")
    elif op == "rclick":
        x, y = int(parts[1]), int(parts[2])
        print(f"M {x} {y}\nS 40\nB 3 1\nS 60\nB 3 0")
    elif op == "rel":
        print(f"R {int(parts[1])} {int(parts[2])}")
    elif op == "orbit":
        steps, dx, ms = int(parts[1]), int(parts[2]), int(parts[3])
        dy = int(parts[4]) if len(parts) > 4 else 0
        for _ in range(steps):
            print(f"R {dx} {dy}\nS {ms}")
    elif op == "hold":
        ks = keysym(parts[1])
        ms = int(parts[2])
        print(f"K {ks} 1\nS {ms}\nK {ks} 0")
    elif op == "tap":
        ks = keysym(parts[1])
        print(f"K {ks} 1\nS 90\nK {ks} 0")
    elif op == "type":
        text = line[len(parts[0]):].lstrip()
        if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
            text = text[1:-1]
        for ch in text:
            print(f"T {ord(ch):x}\nS 25")
    elif op == "sleep":
        print(f"S {int(parts[1])}")
    elif op in ("m", "r", "b", "k", "t", "s"):
        print(line)
    else:
        print(f"Unknown macro op: {line}", file=sys.stderr)
        sys.exit(2)
PYEOF
}

case "$CMD" in
  launch)
    PROG="${1:?usage: pons-autobench.sh launch <program> [--title <name>] [--bench-log <file>] [--hud]}"
    shift
    TITLE="AutoBench"
    BENCH_LOG="pons-bench-frames.jsonl"
    HUD=0
    while [ $# -gt 0 ]; do
      case "$1" in
        --title) TITLE="$2"; shift 2 ;;
        --bench-log) BENCH_LOG="$2"; shift 2 ;;
        --hud) HUD=1; shift ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
      esac
    done
    if [ "$HUD" = 1 ]; then
      PROG="env DXVK_HUD=fps,frametimes,gpuload,pipelines,compiler $PROG"
    fi
    echo "Launching via Pons Debug APK: program='$PROG' bench_log='$BENCH_LOG'"
    Q_PROG=$(printf "'%s'" "$(printf '%s' "$PROG" | sed "s/'/'\\\\''/g")")
    Q_TITLE=$(printf "'%s'" "$(printf '%s' "$TITLE" | sed "s/'/'\\\\''/g")")
    Q_LOG=$(printf "'%s'" "$(printf '%s' "$BENCH_LOG" | sed "s/'/'\\\\''/g")")
    adb -s "$SERIAL" shell "am start --activity-clear-top --activity-single-top -n io.github.pons/.MainActivity --es program $Q_PROG --es title $Q_TITLE --es bench_log $Q_LOG --ez auto_dismiss true"
    ;;

  stop)
    echo "Stopping Pons Linux session cleanly..."
    adb -s "$SERIAL" shell "am start --activity-clear-top --activity-single-top -n io.github.pons/.MainActivity --ez stop true"
    ;;

  see)
    OUT="${1:-/tmp/pons-autobench-screen.png}"
    adb -s "$SERIAL" exec-out screencap -p > "$OUT"
    ls -lh "$OUT"
    ;;

  act)
    MACRO_DATA=""
    if [ "${1:-}" = "--file" ]; then
      MACRO_DATA=$(cat "${2:?missing macro file}")
    else
      MACRO_DATA="${1:?usage: pons-autobench.sh act \"<macro>\" | --file <path>}"
    fi
    COMPILED=$(printf '%s\n' "$MACRO_DATA" | compile_macro)
    B64=$(printf '%s\n' "$COMPILED" | base64 -w0)
    # Inject directly into running Xvfb :0 via pons-input inside Pons!
    PP_SERIAL="$SERIAL" "$PONS/tools/dev/pp-run.sh" "
      export DISPLAY=:0
      printf '%s' '$B64' | base64 -d | /opt/pons/bin/pons-input
    "
    ;;

  record)
    TAG="${1:?usage: pons-autobench.sh record <tag> <seconds> [--bench-log <file>] [--macro <file>]}"
    SECS="${2:?missing duration seconds}"
    shift 2
    BENCH_LOG="pons-bench-frames.jsonl"
    MACRO_FILE=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --bench-log) BENCH_LOG="$2"; shift 2 ;;
        --macro) MACRO_FILE="$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
      esac
    done

    RUN_DIR="/tmp/pons-bench-${TAG}"
    mkdir -p "$RUN_DIR"
    echo "=== AutoBench Recording: tag=$TAG duration=${SECS}s ==="

    # Snapshot start screenshot & thermals & existing frame log line count
    adb -s "$SERIAL" exec-out screencap -p > "$RUN_DIR/screen_start.png" || true
    START_LINES=$(adb -s "$SERIAL" shell "run-as io.github.pons wc -l < /data/user/0/io.github.pons/cache/proot-tmp/$BENCH_LOG 2>/dev/null || echo 0" | tr -d '\r ')
    PRE_THERM=$(adb -s "$SERIAL" shell 'dumpsys battery | grep -E "level:|temperature:" | tr "\n" " "')

    # Start hardware Adreno 830 GPU counter sampling (pons-gpuperf) in background
    GPUPERF_OUT="$RUN_DIR/gpuperf.txt"
    PP_SERIAL="$SERIAL" "$PONS/tools/dev/pp-run.sh" "/opt/pons/bin/pons-gpuperf $SECS" > "$GPUPERF_OUT" 2>&1 &
    GPU_PID=$!

    # Start periodic CPU & thermal sampler in background
    SYS_OUT="$RUN_DIR/sys.txt"
    (
      for _ in $(seq 1 "$SECS"); do
        adb -s "$SERIAL" shell '
          T=$(cat /sys/class/thermal/thermal_zone*/temp 2>/dev/null | sort -nr | head -1)
          CPU=$(top -b -n 1 -o %CPU,PID,USER,COMM | grep u0_a529 | head -n 5 | tr "\n" ";")
          echo "max_temp_mc=$T | $CPU"
        ' >> "$SYS_OUT" 2>/dev/null || true
        sleep 1
      done
    ) &
    SYS_PID=$!

    # Run deterministic movement/camera macro if supplied (repeats until SECS elapses)
    MACRO_PID=""
    if [ -n "$MACRO_FILE" ]; then
      COMPILED=$(compile_macro < "$MACRO_FILE")
      B64=$(printf '%s\n' "$COMPILED" | base64 -w0)
      (
        END_T=$(( $(date +%s) + SECS ))
        while [ "$(date +%s)" -lt "$END_T" ]; do
          PP_SERIAL="$SERIAL" "$PONS/tools/dev/pp-run.sh" "
            export DISPLAY=:0
            printf '%s' '$B64' | base64 -d | /opt/pons/bin/pons-input
          " >/dev/null 2>&1 || break
        done
      ) &
      MACRO_PID=$!
    fi

    # Mid-run screenshot
    sleep $(( SECS / 2 ))
    adb -s "$SERIAL" exec-out screencap -p > "$RUN_DIR/screen_mid.png" || true

    wait "$GPU_PID" 2>/dev/null || true
    kill "$SYS_PID" 2>/dev/null || true
    [ -n "$MACRO_PID" ] && kill "$MACRO_PID" 2>/dev/null || true
    wait "$SYS_PID" 2>/dev/null || true

    # End screenshot, thermals, and slice of FrameTelemetry JSONL for this exact recording window
    adb -s "$SERIAL" exec-out screencap -p > "$RUN_DIR/screen_end.png" || true
    POST_THERM=$(adb -s "$SERIAL" shell 'dumpsys battery | grep -E "level:|temperature:" | tr "\n" " "')
    adb -s "$SERIAL" shell "run-as io.github.pons tail -n +$(( START_LINES + 1 )) /data/user/0/io.github.pons/cache/proot-tmp/$BENCH_LOG 2>/dev/null || true" > "$RUN_DIR/frames.jsonl"

    # Aggregate structured JSON report
    python3 - "$TAG" "$SECS" "$RUN_DIR" "$PRE_THERM" "$POST_THERM" << 'PYEOF'
import json, re, statistics, sys
from pathlib import Path

tag, secs, run_dir, pre_t, post_t = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5]
rows = []
for line in (run_dir / "frames.jsonl").read_text().splitlines():
    line = line.strip()
    if line.startswith("{"):
        try:
            rows.append(json.loads(line))
        except Exception:
            pass

gpu_text = (run_dir / "gpuperf.txt").read_text() if (run_dir / "gpuperf.txt").exists() else ""
gpu_avg = {}
m = re.search(r"AVG\s+clock\s+([\d.]+)\s+MHz\s+busy\s+([\d.]+)\s+Mcycles/s\s+([\d.]+)%", gpu_text)
if m:
    gpu_avg = {"clock_mhz": float(m.group(1)), "busy_mcycles_s": float(m.group(2)), "busy_pct": float(m.group(3))}

summary = {
    "tag": tag,
    "duration_s": secs,
    "windows_captured": len(rows),
    "pre_battery": pre_t.strip(),
    "post_battery": post_t.strip(),
    "gpu": gpu_avg,
    "screenshots": [str(run_dir / f) for f in ("screen_start.png", "screen_mid.png", "screen_end.png")],
}

if rows:
    fps_list = [r["fps"] for r in rows]
    low1_list = [r["fps_1pct_low"] for r in rows]
    p50_list = [r["ft_p50_ms"] for r in rows]
    p99_list = [r["ft_p99_ms"] for r in rows]
    summary.update({
        "present_mode": rows[-1].get("mode"),
        "resolution": f"{rows[-1].get('w')}x{rows[-1].get('h')}",
        "fps_median": round(statistics.median(fps_list), 2),
        "fps_mean": round(statistics.mean(fps_list), 2),
        "fps_1pct_low_median": round(statistics.median(low1_list), 2),
        "ft_p50_ms_median": round(statistics.median(p50_list), 2),
        "ft_p99_ms_median": round(statistics.median(p99_list), 2),
        "stutters_33ms_total": sum(r.get("stutter_33ms", 0) for r in rows),
        "stutters_50ms_total": sum(r.get("stutter_50ms", 0) for r in rows),
        "audio_underruns_delta": max(0, rows[-1].get("audio_underruns", 0) - rows[0].get("audio_underruns", 0)),
    })

out_json = run_dir / "summary.json"
out_json.write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary, indent=2))
PYEOF

    # Persist run archive to arvos-next:/root/pons-bench/runs/<tag>/
    ssh arvos-next "mkdir -p '/root/pons-bench/runs/$TAG'"
    scp -q "$RUN_DIR/summary.json" "$RUN_DIR/frames.jsonl" "$RUN_DIR/gpuperf.txt" "arvos-next:/root/pons-bench/runs/$TAG/" 2>/dev/null || true
    echo "Saved summary to $RUN_DIR/summary.json and arvos-next:/root/pons-bench/runs/$TAG/"
    ;;

  *)
    echo "unknown command: $CMD (expected launch|stop|see|act|record)" >&2
    exit 2
    ;;
esac
