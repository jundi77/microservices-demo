#!/usr/bin/env bash
# The 2026-11-22 queue (user: "go for all ... queue P3 too, along with other autoscaler").
# Phases run in order; any failure stops the queue (nothing is left acting: run-batch.sh stops
# the scaler after every run). Resume from a phase: scripts/run-queue.sh <phase-number>.
#   1  new modes, black_sale r1           (6 runs)
#   2  P3 training runs, train_mix        (6 runs; never evaluation data)
#   3  P3 train + rebuild images + cluster smoke of pbscaler / deepscaler (gate)
#   4  pbscaler, deepscaler, black_sale r1 (2 runs)
#   5  replicates r2 r3, black_sale       (22 runs)
#   6  knee_step / knee_burst / knee_periodic, 6 modes r1 (18 runs)
set -uo pipefail
BN=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FROM=${1:-1}
B="$BN/scripts/run-batch.sh"
log() { echo "$(date -u +%FT%TZ) QUEUE $*"; }
ph() { [ "$1" -ge "$FROM" ]; }
run() { "$@" || { log "FAILED: $* (rc=$?)"; exit 1; }; }

if ph 1; then log "phase 1 start"
  run "$B" scenarios/black_sale.env 202611221 microscaler-fixscore:1 alloc:1 fixed2:1 keda-slo:1 showar:1 random:1
fi
if ph 2; then log "phase 2 start (P3 training runs)"
  run "$B" scenarios/train_mix.env 202611222 random:1 random:2 random:3 cpu:1 cpu:2 keda-latency:1
fi
if ph 3; then log "phase 3 start (P3 train + images + smoke)"
  run "$BN/scripts/p3-train.sh"
  for m in pbscaler deepscaler; do
    run "$BN/scripts/run-bottleneck.sh" scenarios/smoke.env "$m"
    "$BN/scripts/set-autoscale-ext.sh" stop >/dev/null 2>&1 || true
    d=$(ls -d "$BN"/results/boutique-smoke-"$m"-* | tail -1)
    mkdir -p "$BN/results/_smoke"; mv "$d" "$BN/results/_smoke/"
    d="$BN/results/_smoke/$(basename "$d")"
    # crash = fail; no actions at 30-60 users is possible (no SLO violation) = warn only
    if grep -q "Traceback" "$d/controller.log" || ! grep -q "on ns=\|DeepScaler ns=" "$d/controller.log"; then
      log "GATE FAILED: $m smoke (see $d/controller.log)"; exit 1
    fi
    n=0; [ -s "$d/scale_actions.csv" ] && n=$(($(wc -l < "$d/scale_actions.csv") - 1))
    log "smoke ok: $m (no Traceback, $n action rows)"
  done
fi
if ph 4; then log "phase 4 start"
  run "$B" scenarios/black_sale.env 202611224 pbscaler:1 deepscaler:1
fi
if ph 5; then log "phase 5 start (replicates)"
  items=""
  for m in keda-latency microscaler microscaler-fixed microscaler-fixscore alloc fixed2 keda-slo showar random pbscaler deepscaler; do
    items="$items $m:2 $m:3"
  done
  run "$B" scenarios/black_sale.env 202611225 $items
fi
if ph 6; then log "phase 6 start (knee scenarios)"
  for s in knee_step knee_burst knee_periodic; do
    run "$B" "scenarios/$s.env" 202611226 none:1 cpu:1 keda-latency:1 alloc:1 pbscaler:1 deepscaler:1
  done
fi
log "ALL DONE"
