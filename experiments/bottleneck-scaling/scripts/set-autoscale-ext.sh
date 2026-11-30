#!/usr/bin/env bash
# Autoscale modes for the bottleneck study. Same call signature as
# autoscale-stability/scripts/set-autoscale.sh, which still handles the old modes.
#
#   none | fixedN | cpu | memory      -> delegated to autoscale-stability (unchanged)
#   keda-latency                      KEDA ScaledObject per service on Linkerd p90 (per-service targets)
#   keda-slo                          same, every service's target = SLO_MS (threshold sensitivity)
#   alloc                             static allocation ALLOC_REPLICAS (operational-law placement, no scaler)
#   pbscaler | showar | microscaler | microscaler-fixed | microscaler-fixscore | random   PBScaler repo controllers (run_pbscaler.py)
#   pbscaler-fixcap                   PBScaler with the max-1 root filter fixed (PLAN 2026-11-23)
#   deepscaler | deepscaler2          run_deepscaler.py (deepscaler2: model v2, models/v2)
#   patternscaler                     run_patternscaler.py: seasonal-naive forecast + downstream-first
#                                     scaling (CONTROLLER_PLAN.md, added 2026-11-30)
#   stop                             remove controller pods, ScaledObjects, quota
#
# Every mode first clears all other modes, resets SCALE_TARGETS to MIN_REPLICAS and
# applies the same ResourceQuota (GLOBAL_MAX_PODS + QUOTA_EXTRA_PODS), so all
# scalers run under one pod budget.
#
# RENDER_ONLY=1 prints the manifests and touches nothing (no API server call at all).
set -euo pipefail
HERE=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
STAB="$HERE/../autoscale-stability"
# load_env is first-wins: caller exports > bottleneck.env (preloaded) > experiment.env
PRELOAD_ENV="$HERE/config/bottleneck.env" . "$STAB/scripts/lib.sh"

MODE=${1:?Usage: set-autoscale-ext.sh MODE}
RENDER_ONLY=${RENDER_ONLY:-0}
NS=$NAMESPACE
LABEL=experiment=bottleneck-scaling

render() {  # render TEMPLATE: substitute ${VARS} from the environment
    python3 -I - "$1" <<'PY'
import os, string, sys
print(string.Template(open(sys.argv[1]).read()).substitute(os.environ))
PY
}
apply() { if [ "$RENDER_ONLY" = 1 ]; then cat; echo "---"; else kubectl apply -f -; fi; }
kc()    { if [ "$RENDER_ONLY" = 1 ]; then echo "# kubectl $*"; else kubectl "$@"; fi; }

clear_all() {
    kc -n "$NS" delete deploy,scaledobject,resourcequota -l "$LABEL" --ignore-not-found
    kc -n "$NS" delete hpa -l experiment=boutique-autoscale --ignore-not-found
    kc -n "$NS" delete hpa -l "$LABEL" --ignore-not-found
}

export NS LABEL
# Quota = budget for SCALE_TARGETS + the non-target pods that actually exist in this mode, so
# every mode gets exactly GLOBAL_MAX_PODS for the services (2026-11-21 fix: a flat
# QUOTA_EXTRA_PODS=3 gave HPA/KEDA modes 1-2 more service pods than controller modes).
# Non-target pods: redis-cart (1), loadgenerator (scaled to 0), controller pod (controller modes).
case "$MODE" in
    pbscaler|pbscaler-fixcap|showar|microscaler|microscaler-fixed|microscaler-fixscore|random|deepscaler|deepscaler2|patternscaler) CTRL_PODS=1 ;;
    *) CTRL_PODS=0 ;;
esac
export QUOTA_PODS=$((GLOBAL_MAX_PODS + 1 + CTRL_PODS))

case "$MODE" in
    none|fixed[0-9]*|cpu|memory)
        clear_all
        render "$HERE/k8s/quota.tmpl.yaml" | apply
        [ "$RENDER_ONLY" = 1 ] && { echo "# delegate: set-autoscale.sh $MODE"; exit 0; }
        exec "$STAB/scripts/set-autoscale.sh" "$MODE" ;;
    stop)
        # full cleanup: scaler objects, RBAC, and replicas back to the floor (a controller
        # leaves deployments at whatever it last chose; found in the 2026-11-17 smoke test)
        clear_all
        kc -n "$NS" delete rolebinding,role,serviceaccount -l "$LABEL" --ignore-not-found
        for d in $SCALE_TARGETS; do kc -n "$NS" scale deployment "$d" --replicas="$MIN_REPLICAS"; done
        exit 0 ;;
    keda-latency|keda-slo|alloc|pbscaler|pbscaler-fixcap|showar|microscaler|microscaler-fixed|microscaler-fixscore|random|deepscaler|deepscaler2|patternscaler) ;;
    *) echo "Unknown mode: $MODE" >&2; exit 1 ;;
esac

need python3
[ "$RENDER_ONLY" = 1 ] || need kubectl
clear_all
for d in $SCALE_TARGETS; do kc -n "$NS" scale deployment "$d" --replicas="$MIN_REPLICAS"; done
render "$HERE/k8s/quota.tmpl.yaml" | apply

case "$MODE" in
    keda-latency)
        for d in $SCALE_TARGETS; do
            t=KEDA_P90_TARGET_MS_$d   # per-service target (bottleneck.env), else the global one
            SVC=$d KEDA_P90_TARGET_MS=${!t:-$KEDA_P90_TARGET_MS} render "$HERE/k8s/keda-latency.tmpl.yaml" | apply
        done ;;
    keda-slo)
        for d in $SCALE_TARGETS; do
            SVC=$d KEDA_P90_TARGET_MS=$SLO_MS render "$HERE/k8s/keda-latency.tmpl.yaml" | apply
        done ;;
    alloc)
        # static placement, same budget; checked against it so a typo cannot exceed the quota
        tot=0
        for kv in $ALLOC_REPLICAS; do tot=$((tot + ${kv#*=})); done
        [ "$tot" -le "$GLOBAL_MAX_PODS" ] || { echo "ALLOC_REPLICAS sums to $tot > $GLOBAL_MAX_PODS" >&2; exit 1; }
        for kv in $ALLOC_REPLICAS; do kc -n "$NS" scale deployment "${kv%%=*}" --replicas="${kv#*=}"; done ;;
    deepscaler|deepscaler2)
        # deepscaler2 = same code, model v2 (more teacher data, models/v2), own image tag
        img=$SCALER_IMAGE_DEEPSCALER; [ "$MODE" = deepscaler2 ] && img=$SCALER_IMAGE_DEEPSCALER2
        export SCALER_NAME=$MODE SCALER_IMAGE=$img \
               SCALER_CMD="python run_deepscaler.py" CONTROLLER=DeepScaler
        render "$HERE/k8s/rbac.tmpl.yaml" | apply
        render "$HERE/k8s/controller.tmpl.yaml" | apply ;;
    patternscaler)
        # same controller template, RBAC, CPU cap and quota slot as the other controller modes (L-B1);
        # thresholds.json is baked into the image at /model (scripts/build-images.sh patternscaler)
        export SCALER_NAME=$MODE SCALER_IMAGE=$SCALER_IMAGE_PATTERNSCALER \
               SCALER_CMD="python run_patternscaler.py" CONTROLLER=patternscaler
        render "$HERE/k8s/rbac.tmpl.yaml" | apply
        render "$HERE/k8s/controller.tmpl.yaml" | apply ;;
    *)
        declare -A NAME=([pbscaler]=PBScaler [pbscaler-fixcap]=PBScalerFixCap [showar]=SHOWAR [microscaler]=MicroScaler [microscaler-fixed]=MicroScalerFixed [microscaler-fixscore]=MicroScalerFixScore [random]=random)
        export SCALER_NAME=$MODE SCALER_IMAGE=$SCALER_IMAGE_PBSCALER \
               SCALER_CMD="python run_pbscaler.py" CONTROLLER=${NAME[$MODE]}
        render "$HERE/k8s/rbac.tmpl.yaml" | apply
        render "$HERE/k8s/controller.tmpl.yaml" | apply ;;
esac

[ "$RENDER_ONLY" = 1 ] && exit 0
for d in $SCALE_TARGETS; do kubectl -n "$NS" rollout status deployment "$d" --timeout=300s; done
echo "Autoscale mode active: $MODE (budget $GLOBAL_MAX_PODS pods, per-service [$MIN_REPLICAS,$MAX_REPLICAS])"
