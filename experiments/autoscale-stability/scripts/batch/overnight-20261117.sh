#!/usr/bin/env bash
# Batch malam 17 Nov 2026: replikasi skenario Jundi (periodic_2000, HPA maks 10) lalu evaluasi DeepScaler.
#   Fase A: none, cpu, memory, fixed10 (acak)            -> baseline + data latih
#   Fase B: latih DeepScaler dari timeline fase A + run flashsale lama
#   Fase C: deepscaler r1, cpu r2, deepscaler r2, cpu r3, deepscaler r3
set -uo pipefail
cd ~/microservices-demo/experiments/autoscale-stability
export HPA_MAX=10
LOG=~/overnight-20261117.log
SC=scenarios/periodic_2000.env
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

run_one() {
    local mode=$1 rep=$2
    log "START $mode r$rep"
    if env REPLICATE="$rep" ./scripts/run-experiment.sh "$SC" "$mode" >>"$LOG" 2>&1; then
        log "DONE  $mode r$rep"
    else
        log "FAIL  $mode r$rep (exit $?), cek kesehatan cluster lalu lanjut"
        ./scripts/cek-setelah-boot.sh >>"$LOG" 2>&1 || true
    fi
}

log "=== Fase A: baseline"
for m in $(printf '%s\n' none cpu memory fixed10 | shuf); do run_one "$m" 1; done

log "=== Fase B: latih DeepScaler"
if ~/deepscaler-venv/bin/python tools/deepscaler/train.py --out tools/deepscaler/model.pt --epochs 300 \
    results/boutique-periodic_2000-*/timeline.csv results/boutique-flashsale-*-2026110*/timeline.csv \
    > tools/deepscaler/train-report.txt 2>&1; then
    log "TRAIN OK"
else
    log "TRAIN FAIL"; tail -20 tools/deepscaler/train-report.txt | tee -a "$LOG"; exit 1
fi

log "=== Fase C: DeepScaler vs HPA CPU"
run_one deepscaler 1
run_one cpu 2
run_one deepscaler 2
run_one cpu 3
run_one deepscaler 3
log "=== SELESAI"
