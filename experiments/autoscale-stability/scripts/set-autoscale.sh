#!/usr/bin/env bash
# Pasang mode autoscale untuk SCALE_TARGETS di namespace boutique.
#   none    replika tetap = FIXED_REPLICAS, semua HPA dihapus
#   cpu     HPA ContainerResource cpu    (container "server"), target HPA_CPU_UTILIZATION %
#   memory  HPA ContainerResource memory (container "server"), target HPA_MEMORY_UTILIZATION %
#   vpa     replika tetap = FIXED_REPLICAS, VPA mengatur CPU container "server" secara in-place
#           (VPA_UPDATE_MODE); batas bawah = request bawaan, batas atas = request x VPA_MAX_FACTOR
#   fixedN  replika tetap = N (mis. fixed10 = kapasitas maksimum HPA sejak awal), tanpa HPA
#   deepscaler  replika awal HPA_MIN tanpa HPA; replika diatur controller tools/deepscaler
#           yang dijalankan run-experiment.sh selama run
#
# ContainerResource dipakai karena sidecar linkerd-proxy tidak punya resource request;
# metrik tipe Resource menghitung seluruh pod sehingga utilisasi tidak bisa dihitung.
#
# DRY_RUN=1: hanya validasi manifest HPA/VPA di API server, cluster tidak diubah.
set -euo pipefail
. "$(dirname -- "$0")/lib.sh"
need kubectl

MODE=${1:?Usage: set-autoscale.sh none|cpu|memory|vpa|fixedN|deepscaler}
DRY_RUN=${DRY_RUN:-0}
VPA_CRD=verticalpodautoscalers.autoscaling.k8s.io

case "$MODE" in
    none)   ;;
    cpu)    RESOURCE=cpu;    UTILIZATION=$HPA_CPU_UTILIZATION ;;
    memory) RESOURCE=memory; UTILIZATION=$HPA_MEMORY_UTILIZATION ;;
    fixed[0-9]*) FIXED_REPLICAS=${MODE#fixed} ;;
    deepscaler) ;;
    vpa)    kubectl get crd "$VPA_CRD" >/dev/null 2>&1 || { echo "VPA belum terpasang (CRD $VPA_CRD tidak ada)" >&2; exit 1; } ;;
    *) echo "Mode tidak dikenal: $MODE" >&2; exit 1 ;;
esac

if [ "$DRY_RUN" = 1 ]; then
    APPLY="kubectl apply --dry-run=server -f -"
    echo "DRY_RUN: cluster tidak diubah"
else
    APPLY="kubectl apply -f -"
    echo "Hapus HPA lama di namespace $NAMESPACE"
    kubectl -n "$NAMESPACE" delete hpa -l experiment=boutique-autoscale --ignore-not-found
    # VPA mengubah resource pod secara in-place tanpa menyentuh template Deployment, jadi
    # setelah VPA dihapus pod harus dibuat ulang agar kembali ke resource bawaan.
    RESTART=0
    if kubectl get crd "$VPA_CRD" >/dev/null 2>&1; then
        echo "Hapus VPA lama di namespace $NAMESPACE"
        [ -n "$(kubectl -n "$NAMESPACE" get vpa -l experiment=boutique-autoscale -o name)" ] && RESTART=1
        kubectl -n "$NAMESPACE" delete vpa -l experiment=boutique-autoscale --ignore-not-found
    fi
    "$ROOT/scripts/set-resources.sh"

    if [ "$MODE" = none ] || [ "$MODE" = vpa ] || [ "${MODE#fixed}" != "$MODE" ]; then
        START_REPLICAS=$FIXED_REPLICAS
    else
        START_REPLICAS=$HPA_MIN
    fi
    for d in $SCALE_TARGETS; do
        kubectl -n "$NAMESPACE" scale deployment "$d" --replicas="$START_REPLICAS"
    done
    if [ "$RESTART" = 1 ]; then
        echo "Pod dibuat ulang agar resource kembali ke nilai Deployment"
        kubectl -n "$NAMESPACE" rollout restart deployment $SCALE_TARGETS
    fi
fi

if [ "$MODE" = vpa ]; then
    for d in $SCALE_TARGETS; do
        req=$(kubectl -n "$NAMESPACE" get deployment "$d" -o jsonpath='{.spec.template.spec.containers[?(@.name=="server")].resources.requests.cpu}')
        case "$req" in *m) req_m=${req%m} ;; *) req_m=$((req * 1000)) ;; esac
        cat <<EOF | $APPLY
apiVersion: autoscaling.k8s.io/v1
kind: VerticalPodAutoscaler
metadata:
  name: $d
  namespace: $NAMESPACE
  labels:
    experiment: boutique-autoscale
spec:
  targetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: $d
  updatePolicy:
    updateMode: $VPA_UPDATE_MODE
    minReplicas: 1
  resourcePolicy:
    containerPolicies:
    - containerName: server
      controlledResources: ["cpu"]
      minAllowed:
        cpu: ${req_m}m
      maxAllowed:
        cpu: $((req_m * VPA_MAX_FACTOR))m
    - containerName: "*"
      mode: "Off"
EOF
    done
fi

if [ "$MODE" = cpu ] || [ "$MODE" = memory ]; then
    for d in $SCALE_TARGETS; do
        cat <<EOF | $APPLY
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: $d
  namespace: $NAMESPACE
  labels:
    experiment: boutique-autoscale
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: $d
  minReplicas: $HPA_MIN
  maxReplicas: $HPA_MAX
  metrics:
  - type: ContainerResource
    containerResource:
      name: $RESOURCE
      container: server
      target:
        type: Utilization
        averageUtilization: $UTILIZATION
  behavior:
    scaleDown:
      stabilizationWindowSeconds: $HPA_SCALE_DOWN_WINDOW
EOF
    done
fi

[ "$DRY_RUN" = 1 ] && exit 0

for d in $SCALE_TARGETS; do
    kubectl -n "$NAMESPACE" rollout status deployment "$d" --timeout=300s
done

echo
kubectl -n "$NAMESPACE" get deployment $SCALE_TARGETS
kubectl -n "$NAMESPACE" get hpa 2>/dev/null || true
[ "$MODE" = vpa ] && kubectl -n "$NAMESPACE" get vpa
echo "Mode autoscale aktif: $MODE"
