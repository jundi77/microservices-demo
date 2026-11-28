#!/usr/bin/env bash
# Batch malam 2 Nov 2026: ulangan flashsale (none, cpu, cpu-prescale), HPA memory, sensitivitas target CPU.
# Tiap ronde diacak; run yang gagal dicatat lalu batch lanjut.
set -uo pipefail
cd ~/microservices-demo/experiments/autoscale-stability

LOG=~/overnight-20261102.log
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

# label|mode|replicate|env tambahan
ROUND1=(
  "none|none|2|"
  "cpu|cpu|2|"
  "prescale|cpu|2|HPA_MIN=3 VARIANT=prescale"
  "memory|memory|1|"
  "t30|cpu|1|HPA_CPU_UTILIZATION=30 VARIANT=t30"
  "t80|cpu|1|HPA_CPU_UTILIZATION=80 VARIANT=t80"
)
ROUND2=(
  "none|none|3|"
  "cpu|cpu|3|"
  "prescale|cpu|3|HPA_MIN=3 VARIANT=prescale"
  "memory|memory|2|"
  "t30|cpu|2|HPA_CPU_UTILIZATION=30 VARIANT=t30"
  "t80|cpu|2|HPA_CPU_UTILIZATION=80 VARIANT=t80"
)
ROUND3=(
  "memory|memory|3|"
)

run_one() {
    local label mode rep extra
    IFS='|' read -r label mode rep extra <<<"$1"
    log "START $label mode=$mode r$rep $extra"
    if env REPLICATE="$rep" $extra ./scripts/run-experiment.sh scenarios/flashsale.env "$mode" >>"$LOG" 2>&1; then
        log "DONE  $label r$rep"
    else
        log "FAIL  $label r$rep (exit $?), cek kesehatan cluster lalu lanjut"
        ./scripts/cek-setelah-boot.sh >>"$LOG" 2>&1 || true
    fi
}

log "=== batch mulai ==="
for round in ROUND1 ROUND2 ROUND3; do
    declare -n items=$round
    mapfile -t order < <(printf '%s\n' "${items[@]}" | shuf)
    log "--- $round: ${#order[@]} run ---"
    for item in "${order[@]}"; do
        run_one "$item"
    done
    unset -n items
done

# lib.sh hanya di subshell: kalau di-source di atas, nilai config ter-export dan menimpa skenario
( . scripts/lib.sh; python3 tools/summarize.py --campaign results ) >>"$LOG" 2>&1 || log "summarize gagal"
log "=== batch selesai ==="
