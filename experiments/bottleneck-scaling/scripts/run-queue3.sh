#!/usr/bin/env bash
# Queue 2, re-ordered by value (2026-11-23, user: "prioritize so that I know what we get past
# certain hours"). Same runs as run-queue2.sh phases 3-6, in tiers that each finish a question.
# Phase 0 waits for the run-queue2 phase-2 batch (pbscaler-fixcap black_sale) that is already running.
#   0  wait for the running batch (pid $1) to end; continue only if it ended with BATCH DONE
#   1  DeepScaler teacher runs, train_mix: cpu r3-r5, keda-latency r2-r3          (5)
#   2  P3 v2 (DeepScaler only) -> models/v2 -> image :1dd4e33-m2 + smoke (gate)
#   3  deepscaler2 black_sale r1-r3                                               (3)
#   4  knee_burst: cpu/alloc/deepscaler/pbscaler r2 + deepscaler2/pbscaler-fixcap r1   (6)
#   5  knee_step, knee_periodic: same set                                         (12)
#   6  the rest to n=3: per knee scenario none r2-3, keda-latency r2-3, cpu/alloc/deepscaler/
#      pbscaler r3, deepscaler2 r2-3, pbscaler-fixcap r2-3                        (36)
# Resume: scripts/run-queue3.sh <phase> (phase 0 needs the pid; skip it with 1).
set -uo pipefail
BN=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FROM=${2:-0}; WAITPID=${1:-}
[ "$WAITPID" = "-" ] && WAITPID=""
B="$BN/scripts/run-batch.sh"
QLOG="$BN/results/_queue2-20261123.log"
log() { echo "$(date -u +%FT%TZ) QUEUE3 $*"; }
ph() { [ "$1" -ge "$FROM" ]; }
run() { "$@" || { log "FAILED: $* (rc=$?)"; exit 1; }; }

smoke() {  # mode startup-regex
  local m=$1 re=$2 d n
  run "$BN/scripts/run-bottleneck.sh" scenarios/smoke.env "$m"
  "$BN/scripts/set-autoscale-ext.sh" stop >/dev/null 2>&1 || true
  d=$(ls -d "$BN"/results/boutique-smoke-"$m"-* | tail -1)
  mkdir -p "$BN/results/_smoke"; mv "$d" "$BN/results/_smoke/"
  d="$BN/results/_smoke/$(basename "$d")"
  if grep -q "Traceback" "$d/controller.log" || ! grep -q "$re" "$d/controller.log"; then
    log "GATE FAILED: $m smoke (see $d/controller.log)"; exit 1
  fi
  n=0; [ -s "$d/scale_actions.csv" ] && n=$(($(wc -l < "$d/scale_actions.csv") - 1))
  log "smoke ok: $m (no Traceback, $n action rows)"
}

if ph 0 && [ -n "$WAITPID" ]; then log "phase 0: waiting for batch pid $WAITPID"
  while kill -0 "$WAITPID" 2>/dev/null; do sleep 30; done
  last=$(grep -E "BATCH (DONE|FAILED)|STOP:" "$QLOG" | tail -1)
  case "$last" in *"BATCH DONE"*) log "phase 0: batch ended ok" ;; *) log "phase 0: batch did not finish ok: $last"; exit 1 ;; esac
fi
if ph 1; then log "phase 1 start (DeepScaler teacher runs)"
  run "$B" scenarios/train_mix.env 202611232 cpu:3 cpu:4 cpu:5 keda-latency:2 keda-latency:3
fi
if ph 2; then log "phase 2 start (P3 v2 + image + smoke)"
  P3_ONLY=deepscaler P3_MODELS=models/v2 P3_BUILD=deepscaler2 run "$BN/scripts/p3-train.sh"
  smoke deepscaler2 "DeepScaler ns="
fi
if ph 3; then log "phase 3 start (deepscaler2 black_sale)"
  run "$B" scenarios/black_sale.env 202611233 deepscaler2:1 deepscaler2:2 deepscaler2:3
fi
SET="cpu:2 alloc:2 deepscaler:2 pbscaler:2 deepscaler2:1 pbscaler-fixcap:1"
if ph 4; then log "phase 4 start (knee_burst headline set)"
  run "$B" scenarios/knee_burst.env 202611234 $SET
fi
if ph 5; then log "phase 5 start (knee_step, knee_periodic headline set)"
  for s in knee_step knee_periodic; do run "$B" "scenarios/$s.env" 202611235 $SET; done
fi
if ph 6; then log "phase 6 start (rest to n=3)"
  for s in knee_burst knee_step knee_periodic; do
    run "$B" "scenarios/$s.env" 202611236 none:2 none:3 keda-latency:2 keda-latency:3 cpu:3 alloc:3 \
        deepscaler:3 pbscaler:3 deepscaler2:2 deepscaler2:3 pbscaler-fixcap:2 pbscaler-fixcap:3
  done
fi
log "ALL DONE"
