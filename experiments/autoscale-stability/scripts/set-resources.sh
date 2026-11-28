#!/usr/bin/env bash
# Atur resource CPU container "server" pada SCALE_TARGETS.
#   SERVER_CPU_REQUEST / SERVER_CPU_LIMIT kosong -> nilai bawaan release/kubernetes-manifests.yaml
# Dipanggil set-autoscale.sh sebelum replika di-reset, sehingga run tanpa override
# selalu kembali ke resource bawaan walaupun run sebelumnya memakai override.
set -euo pipefail
. "$(dirname -- "$0")/lib.sh"
need kubectl

MANIFEST="$ROOT/../../release/kubernetes-manifests.yaml"
DEFAULTS=$(kubectl create --dry-run=client -f "$MANIFEST" -o jsonpath='{.kind}|{.metadata.name}|{.spec.template.spec.containers[?(@.name=="server")].resources.requests.cpu}|{.spec.template.spec.containers[?(@.name=="server")].resources.limits.cpu}{"\n"}')

for d in $SCALE_TARGETS; do
    IFS="|" read -r _ _ def_req def_lim <<<"$(grep "^Deployment|$d|" <<<"$DEFAULTS")"
    req=${SERVER_CPU_REQUEST:-$def_req}
    lim=${SERVER_CPU_LIMIT:-$def_lim}
    echo "$d: cpu request=$req limit=$lim"
    kubectl -n "$NAMESPACE" set resources deployment "$d" -c server --requests=cpu="$req" --limits=cpu="$lim"
done
