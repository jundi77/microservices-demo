#!/bin/bash
# Main confirmatory runs, VM 100, knee 850. Order per Helmi: none -> cpu -> pbscaler -> deepscaler2 -> patternscaler.
export PATH=$PATH:$HOME/cloud2023/kubernetes/bin HOST_IP=192.168.18.60 NAMESPACE=boutique CLOUD2023_RESEARCH=$HOME/cloud2023/kubernetes/research
cd ~/microservices-demo/experiments/bottleneck-scaling
for MODE in none cpu pbscaler deepscaler2 patternscaler; do
  if [ "$MODE" = patternscaler ]; then
    echo "$(date '+%F %T') BUILD patternscaler"
    scripts/build-images.sh patternscaler || { echo "$(date '+%F %T') BUILD FAILED patternscaler"; break; }
  fi
  for SC in black_sale_vm100 knee_periodic_vm100; do
    echo "$(date '+%F %T') START $MODE $SC"
    scripts/run-batch.sh scenarios/$SC.env 20261214 $MODE:1 $MODE:2 $MODE:3
    echo "$(date '+%F %T') END $MODE $SC rc=$?"
  done
done
echo "$(date '+%F %T') ALL DONE"
