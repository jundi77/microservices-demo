#!/usr/bin/env bash
export PATH=$PATH:$HOME/cloud2023/kubernetes/bin HOST_IP=192.168.18.60 NAMESPACE=boutique CLOUD2023_RESEARCH=$HOME/cloud2023/kubernetes/research
cd ~/microservices-demo/experiments/bottleneck-scaling
echo "$(date '+%F %T') START knee_calib none r1"
scripts/run-batch.sh scenarios/knee_calib.env 20261214 none:1
echo "$(date '+%F %T') EXIT rc=$?"
