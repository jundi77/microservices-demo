#!/usr/bin/env bash
# Build the scaler images and load them into the kind nodes (no `kind` binary needed).
#   scripts/build-images.sh [pbscaler|deepscaler|deepscaler2|all]   (default all; all = v1 models)
# Models are optional: missing model files leave /model empty (baselines SHOWAR/MicroScaler/
# random run without one; PBScaler/DeepScaler need P3 outputs, then rebuild: only the last
# COPY layers change). Logged in ops/OPS_LOG.md; reverted by ops/revert.sh (node images).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${SCALER_SRC_ROOT:-$HERE/../../../scalers}"   # ~/Documents/ITS/CC/scalers
NODES="$(docker ps --format '{{.Names}}' | grep '^mylab99-' || true)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
. "$HERE/config/bottleneck.env"

build() {  # name upstream_dir image model_files...
  local name=$1 up=$2 img=$3; shift 3
  local ctx="$STAGE/$name"
  mkdir -p "$ctx/model"
  cp -r "$SRC/$up" "$ctx/upstream"; rm -rf "$ctx/upstream/.git"
  cp -r "$HERE/scalers" "$ctx/scalers"; rm -rf "$ctx/scalers/__pycache__"
  for f in "$@"; do [ -f "$f" ] && cp "$f" "$ctx/model/" || echo "  (no $(basename "$f") yet)"; done
  docker build -f "$HERE/docker/Dockerfile.$name" -t "$img" "$ctx"
  for n in $NODES; do
    echo "  load $img -> $n"
    docker save "$img" | docker exec -i "$n" ctr -n k8s.io images import - >/dev/null
  done
}

M="$HERE/models"
case "${1:-all}" in
  pbscaler|all) build pbscaler PBScaler "$SCALER_IMAGE_PBSCALER" "$M/RandomForestClassify.model" ;;&
  deepscaler|all) build deepscaler DeepScaler "$SCALER_IMAGE_DEEPSCALER" \
      "$M/AdapGLA.pkl" "$M/best_adj_mx.npy" "$M/scaler_stats.npz" "$HERE/config/deepscaler_model.yaml" ;;
  deepscaler2) M2="$M/v2"; build deepscaler DeepScaler "$SCALER_IMAGE_DEEPSCALER2" \
      "$M2/AdapGLA.pkl" "$M2/best_adj_mx.npy" "$M2/scaler_stats.npz" "$HERE/config/deepscaler_model.yaml" ;;
  pbscaler|deepscaler|all) ;;
  *) echo "usage: $0 [pbscaler|deepscaler|deepscaler2|all]" >&2; exit 2 ;;
esac
