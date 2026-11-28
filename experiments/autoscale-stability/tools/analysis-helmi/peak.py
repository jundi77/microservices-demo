#!/usr/bin/env python3
# Ringkas fase puncak (stage 2, 1200 user) dari summary.json tiap run flashsale.
import glob, json, os, sys

pattern = sys.argv[1] if len(sys.argv) > 1 else "boutique-flashsale-*"
base = os.path.expanduser("~/microservices-demo/experiments/autoscale-stability/results/")
print(f"{'run':58} {'rps':>6} {'p95':>6} {'cvC':>6} {'cvS':>6} {'err':>6} {'fe_max':>6}")
for d in sorted(glob.glob(base + pattern)):
    try:
        s = json.load(open(d + "/summary.json"))
    except FileNotFoundError:
        continue
    st = next(x for x in s["per_stage"] if x["users"] == 1200)
    fe = s["scaling"].get("frontend", {}).get("max", 0)
    print(f"{os.path.basename(d):58} {st['client_rps']['mean']:6.0f} {st['p95_latency_ms_median']:6.0f} "
          f"{st['client_cv_10s']:6.3f} {st['server_cv_10s']:6.3f} {st['error_rate']:6.3f} {fe:6.0f}")
