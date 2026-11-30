#!/usr/bin/env bash
# One bottleneck-scaling run. Separate copy of autoscale-stability/scripts/run-experiment.sh
# (that harness is left untouched; its tools/ and locust/shape.py are reused read-only).
#   scripts/run-bottleneck.sh scenarios/<x>.env <mode>
#   mode: none | fixedN | cpu | memory | keda-latency | keda-slo | alloc | pbscaler | pbscaler-fixcap | showar | microscaler | microscaler-fixed | microscaler-fixscore | random | deepscaler | deepscaler2 | patternscaler
#
# Differences from run-experiment.sh:
#   * env precedence: caller > scenario > config/bottleneck.env > autoscale-stability experiment.env
#   * autoscaler via scripts/set-autoscale-ext.sh (same pod budget/quota for every mode)
#   * results in bottleneck-scaling/results/<id>/
#   * effective.env = the variables actually used (experiment.env in old results was the
#     config file, not what was applied); experiment.env here is a copy of effective.env
#   * saves ScaledObjects, controller action log (scale_actions.csv) and controller logs
#   * metrics from queries/bottleneck-metrics.env (adds redis-cart and controller containers)
#   * scaler removed after the run (set-autoscale-ext.sh stop): nothing keeps acting between runs
set -euo pipefail

if [ "$#" -ne 2 ]; then
    echo "Usage: $0 scenarios/<scenario>.env <mode>" >&2
    exit 2
fi
SCENARIO=$1
MODE=$2
BN=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
AS=$(CDPATH= cd -- "$BN/../autoscale-stability" && pwd)
case "$SCENARIO" in /*) ;; *) SCENARIO="$BN/$SCENARIO" ;; esac
[ -f "$SCENARIO" ] || { echo "No scenario: $SCENARIO" >&2; exit 1; }

# ROOT must exist before scenario files are expanded (they reference ${ROOT}); lib.sh sets the
# same value and then loads experiment.env last (first-wins).
ROOT="$AS"
load_env_first_wins() {
    local line key
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in ''|\#*) continue ;; esac
        key=${line%%=*}
        if [ -z "${!key+x}" ]; then eval "export $line"; fi
    done < "$1"
    return 0
}
CALLER_KEYS=$(compgen -e)
load_env_first_wins "$SCENARIO"
load_env_first_wins "$BN/config/bottleneck.env"
. "$AS/scripts/lib.sh"
export MODE
export PATH="$PATH:$AS/.venv/bin"

"$AS/scripts/check-environment.sh"

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
export EXPERIMENT_ID="boutique-${PROFILE}-${MODE}-${STAMP}-r${REPLICATE}"
OUT="$BN/results/$EXPERIMENT_ID"
mkdir -p "$OUT"
LOG="$OUT/run.log"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }

# effective settings: every key named in the three env files, with the value now in effect
{
    echo "# effective values for $EXPERIMENT_ID (precedence: caller > scenario > bottleneck.env > experiment.env)"
    for f in "$SCENARIO" "$BN/config/bottleneck.env" "$AS/config/experiment.env"; do
        grep -oE '^[A-Za-z_][A-Za-z0-9_]*=' "$f" | tr -d '='
    done | awk '!seen[$0]++' | while read -r k; do
        src=experiment.env
        grep -q "^$k=" "$BN/config/bottleneck.env" && src=bottleneck.env
        grep -q "^$k=" "$SCENARIO" && src=scenario
        printf '%s\n' "$CALLER_KEYS" | grep -qx "$k" && src=caller
        printf '%s="%s"  # %s\n' "$k" "${!k-}" "$src"
    done
} > "$OUT/effective.env"
cp "$OUT/effective.env" "$OUT/experiment.env"
cp "$SCENARIO" "$OUT/scenario.env"
cp "$BN/config/bottleneck.env" "$OUT/bottleneck.env"

log "experiment_id=$EXPERIMENT_ID profile=$PROFILE mode=$MODE stages=\"$STAGES\" target=$TARGET_URL"
log "targets=$(echo $SCALE_TARGETS | wc -w) services, replicas [$MIN_REPLICAS,$MAX_REPLICAS], budget $GLOBAL_MAX_PODS pods"

kubectl -n "$NAMESPACE" scale deployment loadgenerator --replicas=0 >>"$LOG" 2>&1 || true

# probe policy (PLAN "Probe policy"): idempotent, a no-op rollout when already tolerant.
# Done before the quota is applied, so a rollout surge cannot hit the budget.
log "Probes: tolerant (liveness ${PROBE_LIVENESS_TIMEOUT_S}s x${PROBE_LIVENESS_FAILURES}, readiness ${PROBE_READINESS_TIMEOUT_S}s x${PROBE_READINESS_FAILURES})"
"$BN/scripts/set-probes.sh" tolerant >>"$LOG" 2>&1
"$BN/scripts/set-probes.sh" show > "$OUT/probes.txt" 2>&1 || true

log "Autoscaler: $MODE"
"$BN/scripts/set-autoscale-ext.sh" "$MODE" >>"$LOG" 2>&1
log "Settle ${SETTLE_SECONDS}s"
sleep "$SETTLE_SECONDS"
kubectl -n "$NAMESPACE" get deployment,hpa,resourcequota -o wide > "$OUT/k8s-before.txt" 2>&1 || true

log "Warm-up ${WARMUP_SECONDS}s, ${WARMUP_USERS} users (not recorded)"
locust -f "$LOCUSTFILE" --headless --host "$TARGET_URL" \
    -u "$WARMUP_USERS" -r "$SPAWN_RATE" -t "${WARMUP_SECONDS}s" --only-summary \
    > "$OUT/warmup.log" 2>&1 || true

export MEASUREMENT_START_EPOCH=$(date +%s)
log "Measurement start: $MEASUREMENT_START_EPOCH"
python3 "$AS/tools/host_monitor.py" "$OUT/host-monitor.csv" 5 > "$OUT/host-monitor.log" 2>&1 &
MONITOR_PID=$!
set +e
locust -f "$LOCUSTFILE,$AS/locust/shape.py" --headless --host "$TARGET_URL" \
    --csv "$OUT/locust" --csv-full-history --html "$OUT/locust-report.html" --only-summary \
    > "$OUT/locust.log" 2>&1
export LOCUST_RC=$?
set -e
kill "$MONITOR_PID" 2>/dev/null || true
wait "$MONITOR_PID" 2>/dev/null || true
export MEASUREMENT_END_EPOCH=$(date +%s)
log "Measurement end: $MEASUREMENT_END_EPOCH (locust rc=$LOCUST_RC)"

cat > "$OUT/measurement-window.env" <<EOF
EXPERIMENT_ID=$EXPERIMENT_ID
MEASUREMENT_START_EPOCH=$MEASUREMENT_START_EPOCH
MEASUREMENT_END_EPOCH=$MEASUREMENT_END_EPOCH
SAMPLE_INTERVAL=$SAMPLE_INTERVAL
EOF

kubectl -n "$NAMESPACE" get deployment,hpa,resourcequota -o wide > "$OUT/k8s-after.txt" 2>&1 || true
kubectl -n "$NAMESPACE" get hpa -o yaml > "$OUT/hpa.yaml" 2>&1 || true
kubectl -n "$NAMESPACE" get scaledobject -o yaml > "$OUT/scaledobjects.yaml" 2>/dev/null || true
kubectl -n "$NAMESPACE" get resourcequota -o yaml > "$OUT/resourcequota.yaml" 2>&1 || true
kubectl get pods -A -o wide > "$OUT/pods-after.txt" 2>&1 || true
kubectl get events -A --sort-by=.lastTimestamp 2>/dev/null | tail -n 300 > "$OUT/events-after.txt" || true
kubectl -n "$NAMESPACE" get events --field-selector reason=SuccessfulRescale -o json 2>/dev/null \
    | python3 "$AS/tools/hpa_events.py" "$MEASUREMENT_START_EPOCH" > "$OUT/hpa-events.csv" || true
# controller pods (pbscaler/showar/microscaler/random/deepscaler): action log + stdout
for p in $(kubectl -n "$NAMESPACE" get pods -l experiment=bottleneck-scaling -o name 2>/dev/null); do
    kubectl -n "$NAMESPACE" cp "${p#pod/}:/app/scale_actions.csv" "$OUT/scale_actions.csv" >>"$LOG" 2>&1 || true
    kubectl -n "$NAMESPACE" logs "$p" > "$OUT/controller.log" 2>&1 || true
done

python3 "$AS/tools/locust_to_workload.py" "$OUT"
python3 "$AS/tools/write_metadata.py" "$OUT"

log "Cool-down ${COOLDOWN_SECONDS}s (autoscaler still active, as in run-experiment.sh)"
sleep "$COOLDOWN_SECONDS"
log "Remove autoscaler (stop)"
"$BN/scripts/set-autoscale-ext.sh" stop >>"$LOG" 2>&1 || log "WARN: stop failed"

if [ "$AUTO_COLLECT" = 1 ]; then
    log "Collect Prometheus metrics"
    python3 "$CLOUD2023_RESEARCH/cloud-dynamics-metrics/collector/collect.py" \
        --experiment "$OUT" --prometheus-url "$PROMETHEUS_URL" --namespace "$NAMESPACE" \
        --queries "$BN/queries/bottleneck-metrics.env" --app frontend 2>&1 | tee -a "$LOG"
    awk -F, 'NR > 1 && $2 != "ok" { print "WARN : query " $1 " status " $2 > "/dev/stderr" }
             NR > 1 && $2 == "ok" && $3 == 0 { print "WARN : query " $1 " returned no data" > "/dev/stderr" }' \
        "$OUT/metrics/collection-status.csv" 2>&1 | tee -a "$LOG"
    python3 "$AS/tools/pivot_series.py" "$OUT"
    python3 "$AS/tools/summarize.py" "$OUT" 2>&1 | tee -a "$LOG"
fi
log "Done: $OUT"
