#!/usr/bin/env bash
# Probe policy for the bottleneck-scaling study (decision 2026-11-21, see PLAN.md "Probe policy").
# We are the tenant, so probes are ours to configure: make liveness/readiness tolerant of
# CPU-throttled servers so the kubelet does not kill pods that are slow but alive. Latency is
# already judged by the SLO (p90/p95); probe kills would only add a second, confounding penalty.
#
#   scripts/set-probes.sh tolerant   # apply study values (rolls every Boutique deployment once)
#   scripts/set-probes.sh upstream   # back to Kubernetes defaults (= upstream manifests, which set none)
#   scripts/set-probes.sh show       # print effective probe settings
#
# Only timeoutSeconds / failureThreshold are changed; probe type, port, period, initial delay
# stay as in release/kubernetes-manifests.yaml. Container "server" in each deployment.
set -euo pipefail
NS=${NAMESPACE:-default}
SVCS="adservice cartservice checkoutservice currencyservice emailservice frontend paymentservice productcatalogservice recommendationservice shippingservice"
# tolerant values (override via env); upstream manifests leave all four unset (k8s default 1 s / 3)
LIVE_TIMEOUT=${PROBE_LIVENESS_TIMEOUT_S:-5}
LIVE_FAIL=${PROBE_LIVENESS_FAILURES:-6}
READY_TIMEOUT=${PROBE_READINESS_TIMEOUT_S:-5}
READY_FAIL=${PROBE_READINESS_FAILURES:-3}

patch() {  # $1 live timeout, $2 live failures, $3 ready timeout, $4 ready failures
    for d in $SVCS; do
        kubectl -n "$NS" patch deployment "$d" --type=strategic -p "{\"spec\":{\"template\":{\"spec\":{\"containers\":[{\"name\":\"server\",
            \"livenessProbe\":{\"timeoutSeconds\":$1,\"failureThreshold\":$2},
            \"readinessProbe\":{\"timeoutSeconds\":$3,\"failureThreshold\":$4}}]}}}}"
    done
    for d in $SVCS; do kubectl -n "$NS" rollout status deployment "$d" --timeout=180s; done
}

show() {
    kubectl -n "$NS" get deploy $SVCS -o jsonpath='{range .items[*]}{.metadata.name}{"\tlive "}{.spec.template.spec.containers[?(@.name=="server")].livenessProbe.periodSeconds}{"s/"}{.spec.template.spec.containers[?(@.name=="server")].livenessProbe.timeoutSeconds}{"s/x"}{.spec.template.spec.containers[?(@.name=="server")].livenessProbe.failureThreshold}{"\tready "}{.spec.template.spec.containers[?(@.name=="server")].readinessProbe.periodSeconds}{"s/"}{.spec.template.spec.containers[?(@.name=="server")].readinessProbe.timeoutSeconds}{"s/x"}{.spec.template.spec.containers[?(@.name=="server")].readinessProbe.failureThreshold}{"\n"}{end}'
    echo "(format: period/timeout/xfailures; empty = k8s default 10s/1s/x3)"
}

case "${1:-}" in
    tolerant) patch "$LIVE_TIMEOUT" "$LIVE_FAIL" "$READY_TIMEOUT" "$READY_FAIL"; show ;;
    upstream) patch 1 3 1 3; show ;;
    show) show ;;
    *) echo "Usage: $0 tolerant|upstream|show" >&2; exit 2 ;;
esac
