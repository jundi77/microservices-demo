"""Ringkas replikasi black_sale di VM 100 memakai summarise() milik Jundi (compare_runs.py),
tanpa menimpa analysis/out milik repo. Output ke folder argumen pertama."""
import glob, json, os, sys
BN = os.path.expanduser("~/microservices-demo/experiments/bottleneck-scaling")
sys.path.insert(0, os.path.join(BN, "analysis"))
import pandas as pd
from compare_runs import summarise

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
rows = []
for d in sorted(glob.glob(os.path.join(BN, "results", "boutique-black_sale-*-202611[23]*"))):
    if not (os.path.exists(os.path.join(d, "summary.json")) and os.path.exists(os.path.join(d, "probes.txt"))):
        continue
    meta = json.load(open(os.path.join(d, "metadata.json")))
    r, _ = summarise(d)
    rows.append(dict(mode=meta["autoscale_mode"], rep="r" + d.rsplit("-r", 1)[1], **{k: v for k, v in r.items() if k != "scaler"}))
df = pd.DataFrame(rows)
df.to_csv(os.path.join(out, "replika_runs.csv"), index=False)
g = df.groupby("mode")
cols = [c for c in ["p90viol_req_total", "p90viol_req_sale", "p90_steady_peak_ms", "p90_flash_crowd_max_1min",
                    "first_scale_up_after_sale_s", "pods_mean", "pods_max"] if c in df]
by = g[cols].median().round(3)
by.insert(0, "n", g.size())
by["viol_min"] = g["p90viol_req_total"].min().round(3)
by["viol_max"] = g["p90viol_req_total"].max().round(3)
by = by.sort_values("p90viol_req_total")
by.to_csv(os.path.join(out, "replika_by_mode.csv"))
with pd.option_context("display.width", 200, "display.max_columns", 20):
    print(by.to_string())
