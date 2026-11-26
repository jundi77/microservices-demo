#!/usr/bin/env bash
# The 2026-11-23 queue (user: "go" on the follow-ups). Same rules as run-queue.sh: phases in
# order, any failure stops the queue, run-batch.sh stops the scaler after every run.
# Resume from a phase: scripts/run-queue2.sh <phase-number>.
#   1  rebuild pbscaler image (wrapper only: mode pbscaler-fixcap; RF model unchanged) + smoke (gate)
#   2  pbscaler-fixcap, black_sale r1-r3                                   (3 runs)
#   3  DeepScaler teacher runs, train_mix: cpu r3-r5, keda-latency r2-r3   (5 runs; never evaluation data)
#   4  P3 v2: DeepScaler only, all 8 teacher runs -> models/v2 -> image :1dd4e33-m2 + smoke (gate)
#   5  deepscaler2: black_sale r1-r3 + knee_step/burst/periodic r1-r3      (12 runs)
#   6  knee replicates: 6 modes r2-r3 + pbscaler-fixcap r1-r3, per knee scenario (45 runs)
# v1 models and the deepscaler:1dd4e33 image stay as they were, so phase 6 deepscaler runs are
# true replicates of the 2026-11-22 r1 runs.
set -uo pipefail
BN=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FROM=${1:-1}
B="$BN/scripts/run-batch.sh"
log() { echo "$(date -u +%FT%TZ) QUEUE2 $*"; }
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

if ph 1; then log "phase 1 start (pbscaler image rebuild + fixcap smoke)"
  run "$BN/scripts/build-images.sh" pbscaler
  smoke pbscaler-fixcap "PBScalerFixCap: root filter"
fi
if ph 2; then log "phase 2 start (pbscaler-fixcap black_sale)"
  run "$B" scenarios/black_sale.env 202611231 pbscaler-fixcap:1 pbscaler-fixcap:2 pbscaler-fixcap:3
fi
if ph 3; then log "phase 3 start (DeepScaler teacher runs)"
  run "$B" scenarios/train_mix.env 202611232 cpu:3 cpu:4 cpu:5 keda-latency:2 keda-latency:3
fi
if ph 4; then log "phase 4 start (P3 v2: DeepScaler model v2 + image + smoke)"
  P3_ONLY=deepscaler P3_MODELS=models/v2 P3_BUILD=deepscaler2 run "$BN/scripts/p3-train.sh"
  smoke deepscaler2 "DeepScaler ns="
fi
if ph 5; then log "phase 5 start (deepscaler2 evaluation)"
  for s in black_sale knee_step knee_burst knee_periodic; do
    run "$B" "scenarios/$s.env" 202611235 deepscaler2:1 deepscaler2:2 deepscaler2:3
  done
fi
if ph 6; then log "phase 6 start (knee replicates)"
  for s in knee_step knee_burst knee_periodic; do
    items="pbscaler-fixcap:1 pbscaler-fixcap:2 pbscaler-fixcap:3"
    for m in none cpu keda-latency alloc pbscaler deepscaler; do items="$items $m:2 $m:3"; done
    run "$B" "scenarios/$s.env" 202611236 $items
  done
fi
log "ALL DONE"
