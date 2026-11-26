#!/usr/bin/env bash
# Run a list of (mode, replicate) for one scenario, in a seeded random order, one after another.
#   scripts/run-batch.sh scenarios/<x>.env <seed> mode:rep [mode:rep ...]
# The order is printed first (and so logged). After every run, set-autoscale-ext.sh stop is run
# again, so a run that failed half-way cannot leave a scaler acting on the next one.
# Stops the batch if the host is not idle (load > 2 before a run) or a run fails.
set -uo pipefail
BN=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SCEN=$1; SEED=$2; shift 2
ORDER=$(printf '%s\n' "$@" | python3 -c "import random,sys; l=sys.stdin.read().split(); random.Random(int(sys.argv[1])).shuffle(l); print(' '.join(l))" "$SEED")
echo "$(date -u +%FT%TZ) batch scenario=$SCEN seed=$SEED order: $ORDER"
for item in $ORDER; do
    mode=${item%%:*}; rep=${item##*:}
    # our own previous run leaves some 1-min load: wait up to 5 min for it to fall below 3
    for i in $(seq 30); do
        load=$(cut -d' ' -f1 /proc/loadavg)
        python3 -c "import sys; sys.exit(0 if float(sys.argv[1]) < 3 else 1)" "$load" && break
        sleep 10
    done
    if ! python3 -c "import sys; sys.exit(0 if float(sys.argv[1]) < 3 else 1)" "$load"; then
        echo "$(date -u +%FT%TZ) STOP: host load $load before $item (not idle)"; exit 3
    fi
    echo "$(date -u +%FT%TZ) BATCH run $item (load $load)"
    REPLICATE=$rep "$BN/scripts/run-bottleneck.sh" "$SCEN" "$mode"
    rc=$?
    "$BN/scripts/set-autoscale-ext.sh" stop >/dev/null 2>&1 || true
    if [ $rc -ne 0 ]; then echo "$(date -u +%FT%TZ) BATCH FAILED $item rc=$rc"; exit $rc; fi
    # controller crash = invalid run (2026-11-23: a crashed controller still ends with rc 0).
    # Exception: mode microscaler (as released), whose BO-thread crashes are the measured behaviour.
    d=$(ls -td "$BN"/results/boutique-*-"$mode"-*-r"$rep" 2>/dev/null | head -1)
    if [ "$mode" != microscaler ] && [ -n "$d" ] && grep -q Traceback "$d/controller.log" 2>/dev/null; then
        echo "$(date -u +%FT%TZ) BATCH FAILED $item: Traceback in $d/controller.log"; exit 4
    fi
    echo "$(date -u +%FT%TZ) BATCH ok $item"
done
echo "$(date -u +%FT%TZ) BATCH DONE"
