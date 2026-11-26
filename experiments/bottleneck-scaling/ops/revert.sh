#!/usr/bin/env bash
# Revert every host/cluster change logged in ops/OPS_LOG.md. Idempotent: safe to re-run.
# Leaves Boutique deployed in `default` at 1 replica per service (the user-approved baseline).
# Never touches fairvpa*, fairrec or anything outside the objects listed here.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
NS=default
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*"; }

log "1. stop load generators started by this session"
pkill -f 'bottleneck-scaling/locust' 2>/dev/null || true

log "2. scalers in $NS: controller pods, KEDA ScaledObjects, HPAs, quota, RBAC"
kubectl -n "$NS" delete deploy -l experiment=bottleneck-scaling --ignore-not-found
kubectl -n "$NS" delete scaledobject --all --ignore-not-found 2>/dev/null || true
kubectl -n "$NS" delete hpa --all --ignore-not-found
kubectl -n "$NS" delete resourcequota -l experiment=bottleneck-scaling --ignore-not-found
kubectl -n "$NS" delete rolebinding,role,serviceaccount -l experiment=bottleneck-scaling --ignore-not-found

log "3. Boutique back to 1 replica, original CPU limits / no injected latency, upstream probes"
"$HERE/../scripts/inject-bottleneck.sh" clear 2>/dev/null || true
"$HERE/../scripts/set-probes.sh" upstream 2>/dev/null || true
for d in adservice cartservice checkoutservice currencyservice emailservice frontend \
         paymentservice productcatalogservice recommendationservice shippingservice; do
  kubectl -n "$NS" scale deploy "$d" --replicas=1
done

# ---- KEDA (entry 3 in OPS_LOG) ------------------------------------------------------
if [ -f "$HERE/keda-2.21.0.yaml" ] && kubectl get ns keda >/dev/null 2>&1; then
  log "4. uninstall KEDA"
  kubectl delete -f "$HERE/keda-2.21.0.yaml" --ignore-not-found --wait=true
fi

# ---- images in kind nodes (entry 2) --------------------------------------------------
log "5. remove scaler images from kind nodes"
for n in $(docker ps --format '{{.Names}}' | grep '^mylab99-'); do
  docker exec "$n" sh -c "crictl images | awk '/bottleneck\\//{print \$1\":\"\$2}' | xargs -r crictl rmi" 2>/dev/null || true
done

log "done. Compare with: kubectl get ns; kubectl -n $NS get deploy,hpa,resourcequota"
log "local docker images bottleneck/* are kept (host disk only); remove with: docker rmi \$(docker images -q 'bottleneck/*')"
