#!/usr/bin/env bash
# P3: training data -> models -> images (plan P3). Uses ONLY results/boutique-train_mix-* runs
# (training runs are never evaluation runs). Prometheus read-only; no kubectl.
#   PBScaler RF : every train_mix run (random configs + teacher runs: more coverage of
#                 (qps, replicas) -> SLO), 5 s rows, label entry p90 <= SLO
#   DeepScaler  : teacher runs only (cpu, keda-latency), 30 s steps; each run sampled at
#                 offsets 0/10/20 s (3 phase-shifted sequences, windows never span runs)
# Then build-images.sh all (models baked into /model) and an offline load test of both.
# Model v2 (2026-11-23, DeepScaler only, v1 models untouched):
#   P3_ONLY=deepscaler P3_MODELS=models/v2 P3_BUILD=deepscaler2 scripts/p3-train.sh
set -euo pipefail
BN=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PY=${PY:-/home/jundi/Documents/ITS/CC/experiments/.venv/bin/python3}
. "$BN/config/bottleneck.env"
PROM=${PROMETHEUS_URL:-http://prometheus.172.22.182.39.sslip.io}
NS=${NAMESPACE:-default}
M=${P3_MODELS:-$BN/models}; T="$M/train"; ONLY=${P3_ONLY:-all}; BUILD=${P3_BUILD:-all}
case "$M" in /*) ;; *) M="$BN/$M"; T="$M/train" ;; esac
mkdir -p "$T"; rm -f "$T"/pbscaler_train.csv "$T"/seq_*.npz
log() { echo "$(date -u +%FT%TZ) P3 $*"; }

runs=$(ls -d "$BN"/results/boutique-train_mix-* 2>/dev/null || true)
[ -n "$runs" ] || { log "no train_mix runs"; exit 1; }
first_teacher=""
for d in $runs; do
    . "$d/measurement-window.env"
    mode=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['autoscale_mode'])" "$d/metadata.json")
    log "collect $(basename "$d") mode=$mode"
    [ "$ONLY" = deepscaler ] || $PY "$BN/scalers/collect_training.py" pbscaler --prom "$PROM" --ns "$NS" \
        --start "$MEASUREMENT_START_EPOCH" --end "$MEASUREMENT_END_EPOCH" --out "$T/pbscaler_train.csv" --slo-ms "$SLO_MS"
    case "$mode" in cpu|keda-latency)
        for off in 0 10 20; do
            $PY "$BN/scalers/collect_training.py" deepscaler --prom "$PROM" --ns "$NS" \
                --start $((MEASUREMENT_START_EPOCH + off)) --end "$MEASUREMENT_END_EPOCH" --step 30 \
                --out "$T/seq_$(basename "$d")_o$off.npz"
        done
        [ -n "$first_teacher" ] || first_teacher=$d ;;
    esac
done
[ -n "$first_teacher" ] || { log "no teacher (cpu/keda-latency) run"; exit 1; }
. "$first_teacher/measurement-window.env"
$PY "$BN/scalers/collect_training.py" edges --prom "$PROM" --ns "$NS" --at "$MEASUREMENT_END_EPOCH" --out "$T/adj_mx_init.npy"

if [ "$ONLY" != deepscaler ]; then
log "train PBScaler RF (in image, scikit-learn as at runtime)"
docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$BN/tools:/tools:ro" -v "$M:/m" bottleneck/pbscaler:83820c5 \
    python /tools/train_pbscaler.py /m/train/pbscaler_train.csv /m 2>&1 | grep -vi warning
fi
log "train DeepScaler (in image, CPU)"
docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$BN/tools:/tools:ro" -v "$BN/config:/cfg:ro" -v "$M:/m" -w /m \
    -e MODEL_CONFIG=/cfg/deepscaler_model.yaml -e ADJ_INIT=/m/train/adj_mx_init.npy \
    -e NUM_EPOCH="${DS_NUM_EPOCH:-5}" -e NUM_ITER="${DS_NUM_ITER:-5}" bottleneck/deepscaler:1dd4e33 \
    sh -c 'python /tools/train_deepscaler.py /m/ds /m/train/seq_*.npz' 2>&1 | grep -vi warning | tee "$M/deepscaler_train.log" | tail -8
cp "$M/ds/AdapGLA.pkl" "$M/ds/best_adj_mx.npy" "$M/ds/scaler_stats.npz" "$M/ds/deepscaler_train_report.json" "$M/"

log "rebuild images with models"
"$BN/scripts/build-images.sh" "$BUILD" 2>&1 | grep -v DEPRECATION | grep -E "load|no |error|Error" || true

log "offline load test"
DSIMG=$SCALER_IMAGE_DEEPSCALER; [ "$BUILD" = deepscaler2 ] && DSIMG=$SCALER_IMAGE_DEEPSCALER2
[ "$ONLY" = deepscaler ] || docker run --rm --network none "$SCALER_IMAGE_PBSCALER" python -c \
    "import joblib,os; m=joblib.load(os.environ['PBS_MODEL']); print('PBScaler RF features', m.n_features_in_)"
docker run --rm --network none -v "$T:/t:ro" "$DSIMG" python -c "
import os,sys,yaml,torch,numpy as np,glob; sys.path.insert(0,os.environ['DEEPSCALER_SRC']); from models import AdapGL
m=yaml.safe_load(open(os.environ['MODEL_CONFIG'])); c=dict(m['AdapGLA']); c.update(m['dataset'])
n=AdapGL.AdapGLA(**c); n.load_state_dict(torch.load(os.environ['MODEL_PATH'],map_location='cpu')); n.eval()
adj=torch.from_numpy(np.load(os.environ['ADJ_PATH'])).float(); st=np.load(os.environ['STATS_PATH'])
s=np.load(sorted(glob.glob('/t/seq_*.npz'))[0])['arr_0']; x=(s[-12:]-st['mean'])/st['std']
y=n(torch.from_numpy(x[None].astype(np.float32)),adj); print('DeepScaler pred pods', (y[0,0].detach().numpy()*st['std'][0]+st['mean'][0]).round(2))" 2>&1 | grep -vi warning
[ "$ONLY" = deepscaler ] || log "done: $(cat "$M/pbscaler_train_report.json")"
log "done: $(cat "$M/deepscaler_train_report.json")"
