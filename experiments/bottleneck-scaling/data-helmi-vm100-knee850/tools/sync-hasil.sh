#!/bin/bash
# Salin run VM 100 (knee 850) yang sudah selesai ke worktree branch hasil, ringkas, commit, push.
# Folder results/ yang dipakai runner tidak diubah. FORCE=1 untuk meringkas ulang tanpa run baru.
set -euo pipefail
REPO=$HOME/microservices-demo
BN=$REPO/experiments/bottleneck-scaling
WT=$HOME/mdemo-hasil
BR=helmi/hasil-vm100-knee850
[ -d "$WT" ] || git -C "$REPO" worktree add -q -b "$BR" "$WT" origin/main
WBN=$WT/experiments/bottleneck-scaling
D=$WBN/data-helmi-vm100-knee850
mkdir -p "$D/runs" "$D/kalibrasi" "$D/tools"
for f in black_sale knee_periodic knee_burst knee_calib2 knee_calib3; do cp "$BN/scenarios/${f}_vm100.env" "$WBN/scenarios/"; done
cp "$HOME/run-main.sh" "$HOME/run-knee-calib.sh" "$HOME/run-calib2.sh" "$HOME/run-calib3.sh" "$HOME/run-burst.sh" "$HOME/sync-hasil.sh" "$D/tools/"
NEW=0
copy_run() {
  local src=$BN/results/$1 dst=$2/$1
  if [ -f "$src/summary.json" ] && [ ! -d "$dst" ]; then
    rsync -a --exclude metrics/ --exclude locust-report.html --exclude combined.csv "$src/" "$dst/"
    NEW=1
  fi
}
for r in boutique-knee_calib-none-20261214T025600Z-r1 boutique-knee_calib2_vm100-none-20261214T040202Z-r1 \
         boutique-knee_calib3_vm100-none-20261214T043129Z-r1 boutique-black_sale_vm100-none-20261214T032407Z-r1; do
  copy_run "$r" "$D/kalibrasi"
done
for p in "$BN"/results/boutique-*_vm100-*; do
  r=$(basename "$p")
  case $r in *calib*|*T032407Z*) continue ;; esac
  copy_run "$r" "$D/runs"
done
if [ "$NEW" = 1 ] || [ "${FORCE:-0}" = 1 ]; then
  (cd "$BN/analysis" && "$HOME/deepscaler-venv/bin/python3" "$D/tools/ringkas_knee850.py" "$D")
fi
cd "$WT"
git add -A experiments/bottleneck-scaling/data-helmi-vm100-knee850 experiments/bottleneck-scaling/scenarios
[ "${NOPUSH:-0}" = 1 ] && { git status --short | wc -l; exit 0; }
if git diff --cached --quiet; then echo "$(date '+%F %T') tidak ada yang baru"; exit 0; fi
N=$(find "$D/runs" -mindepth 1 -maxdepth 1 -type d | wc -l)
AN=$(git -C "$REPO" log -1 --format=%an origin/helmi/replika-bottleneck-vm100)
AE=$(git -C "$REPO" log -1 --format=%ae origin/helmi/replika-bottleneck-vm100)
git -c user.name="$AN" -c user.email="$AE" commit -q -m "data-helmi-vm100-knee850: $N/45 run"
git push -q -u origin "$BR" </dev/null
echo "$(date '+%F %T') push $N/45 run"
