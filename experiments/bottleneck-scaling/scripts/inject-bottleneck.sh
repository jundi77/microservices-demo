#!/usr/bin/env bash
# Ground-truth bottlenecks for plan P4. Changes ONE service, records what it changed.
#
#   inject-bottleneck.sh cpu SVC MILLICORES    lower SVC's server CPU limit (and request)
#        -> a bottleneck replicas CAN fix; the right answer is "scale SVC first"
#   inject-bottleneck.sh latency MS            productcatalogservice EXTRA_LATENCY (server.go:88)
#        -> a bottleneck replicas CANNOT fix (fixed delay per request); negative control:
#           a good scaler should not burn budget on it
#   inject-bottleneck.sh clear                 undo both (restores values saved at inject time)
#
# Writes $OUT_DIR/injection.json for the analysis. Not run during P0/P1.
set -euo pipefail
HERE=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PRELOAD_ENV="$HERE/config/bottleneck.env" . "$HERE/../autoscale-stability/scripts/lib.sh"
need kubectl
NS=$NAMESPACE
STATE="$HERE/.injection-state"
OUT_DIR=${OUT_DIR:-.}

case "${1:?cpu|latency|clear}" in
cpu)
    SVC=${2:?svc}; M=${3:?millicores}
    [ -e "$STATE" ] && { echo "injection already active: $(cat "$STATE")" >&2; exit 1; }
    old_lim=$(kubectl -n "$NS" get deploy "$SVC" -o jsonpath='{.spec.template.spec.containers[?(@.name=="server")].resources.limits.cpu}')
    old_req=$(kubectl -n "$NS" get deploy "$SVC" -o jsonpath='{.spec.template.spec.containers[?(@.name=="server")].resources.requests.cpu}')
    echo "cpu $SVC $old_req $old_lim" > "$STATE"
    # request lowered with the limit: otherwise HPA utilisation (usage/request) hides the cap
    kubectl -n "$NS" set resources deploy "$SVC" -c server --limits=cpu="${M}m" --requests=cpu="${M}m"
    kubectl -n "$NS" rollout status deploy "$SVC" --timeout=300s
    printf '{"type":"cpu","service":"%s","millicores":%s,"was_request":"%s","was_limit":"%s"}\n' \
        "$SVC" "$M" "$old_req" "$old_lim" > "$OUT_DIR/injection.json" ;;
latency)
    MS=${2:?ms}
    [ -e "$STATE" ] && { echo "injection already active: $(cat "$STATE")" >&2; exit 1; }
    echo "latency productcatalogservice" > "$STATE"
    kubectl -n "$NS" set env deploy productcatalogservice -c server EXTRA_LATENCY="${MS}ms"
    kubectl -n "$NS" rollout status deploy productcatalogservice --timeout=300s
    printf '{"type":"latency","service":"productcatalogservice","extra_ms":%s}\n' "$MS" > "$OUT_DIR/injection.json" ;;
clear)
    [ -e "$STATE" ] || { echo "nothing injected"; exit 0; }
    read -r kind svc req lim < "$STATE"
    if [ "$kind" = cpu ]; then
        kubectl -n "$NS" set resources deploy "$svc" -c server --limits=cpu="$lim" --requests=cpu="$req"
    else
        kubectl -n "$NS" set env deploy productcatalogservice -c server EXTRA_LATENCY-
    fi
    kubectl -n "$NS" rollout status deploy "$svc" --timeout=300s
    rm -f "$STATE" ;;
*) echo "usage: $0 cpu SVC MILLICORES | latency MS | clear" >&2; exit 1 ;;
esac
