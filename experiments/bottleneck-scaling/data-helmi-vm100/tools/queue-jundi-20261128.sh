#!/usr/bin/env bash
# Replikasi bottleneck-scaling (Jundi) di VM 100: black_sale x {none, cpu, alloc, pbscaler, deepscaler2} x 3.
# Kode Jundi dipakai apa adanya; hanya env mesin ini yang di-override (caller env menang atas config).
# Per ronde ulangan urutan diacak (seed tetap); tiap run lewat run-batch.sh (cek load host + Traceback).
# Run yang gagal dicatat lalu antrean lanjut.
set -uo pipefail
export HOST_IP=192.168.18.60
export NAMESPACE=boutique
export CLOUD2023_RESEARCH=$HOME/cloud2023/kubernetes/research
export PATH=$PATH:$HOME/cloud2023/kubernetes/bin
BN=~/microservices-demo/experiments/bottleneck-scaling
cd "$BN"
LOG=~/queue-jundi-20261128.log
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
MODES="none cpu alloc pbscaler deepscaler2"

log "=== MULAI antrean black_sale, modes: $MODES"
for rep in 1 2 3; do
    order=$(printf '%s\n' $MODES | python3 -c "import random,sys; l=sys.stdin.read().split(); random.Random(int(sys.argv[1])).shuffle(l); print(' '.join(l))" "2026112$rep")
    log "=== RONDE r$rep: $order"
    for m in $order; do
        log "START $m r$rep"
        if scripts/run-batch.sh scenarios/black_sale.env 1 "$m:$rep" >>"$LOG" 2>&1; then
            log "DONE  $m r$rep"
        else
            log "FAIL  $m r$rep (rc $?), stop scaler lalu lanjut"
            scripts/set-autoscale-ext.sh stop >>"$LOG" 2>&1 || true
            ~/microservices-demo/experiments/autoscale-stability/scripts/cek-setelah-boot.sh >>"$LOG" 2>&1 || true
        fi
    done
done
log "=== Bersih-bersih: scaler stop, probe kembali ke upstream"
scripts/set-autoscale-ext.sh stop >>"$LOG" 2>&1 || true
scripts/set-probes.sh upstream >>"$LOG" 2>&1 || log "WARN set-probes upstream gagal"
log "=== SELESAI"
