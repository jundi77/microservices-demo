#!/bin/bash
# knee_burst_vm100 (5 mode x 3 ulangan). Mulai setelah run-main.sh selesai DAN file ~/burst-go dibuat
# (dibuat setelah analisis hasil antrean utama selesai).
cd ~/microservices-demo/experiments/bottleneck-scaling
export PATH=$PATH:$HOME/cloud2023/kubernetes/bin HOST_IP=192.168.18.60 NAMESPACE=boutique CLOUD2023_RESEARCH=$HOME/cloud2023/kubernetes/research
echo "$(date '+%F %T') WAIT run-main.sh + ~/burst-go"
while pgrep -f run-main.sh >/dev/null || [ ! -f ~/burst-go ]; do sleep 60; done
MODES="none cpu pbscaler deepscaler2 patternscaler"
if grep -q 'BUILD FAILED' ~/run-main.log; then MODES="none cpu pbscaler deepscaler2"; echo "$(date '+%F %T') patternscaler dilewati (build gagal)"; fi
for MODE in $MODES; do
  echo "$(date '+%F %T') START $MODE knee_burst_vm100"
  scripts/run-batch.sh scenarios/knee_burst_vm100.env 20261215 $MODE:1 $MODE:2 $MODE:3
  echo "$(date '+%F %T') END $MODE knee_burst_vm100 rc=$?"
  ~/sync-hasil.sh 2>&1 | grep -v 'CRLF will be replaced' >> ~/sync-hasil.log || true
done
echo "$(date '+%F %T') BURST ALL DONE"
