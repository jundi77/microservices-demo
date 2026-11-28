#!/usr/bin/env python3
# Rata-rata ± std per konfigurasi flashsale: fase puncak (1200 user) + seluruh run.
import csv, glob, json, os, re, statistics as stt
from collections import defaultdict

BASE = os.path.expanduser("~/microservices-demo/experiments/autoscale-stability/results/")
SLO = 500
TARGETS = {"replicas_" + s for s in "frontend productcatalogservice currencyservice recommendationservice cartservice checkoutservice".split()}
PEAK = (180, 540)

def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

rows = defaultdict(list)
for d in sorted(glob.glob(BASE + "boutique-flashsale-*")):
    name = os.path.basename(d)
    if "probe" in name or not os.path.exists(d + "/summary.json"):
        continue
    cfg = re.sub(r"^boutique-flashsale-|-\d{8}T\d{6}Z-r\d+$", "", name)
    s = json.load(open(d + "/summary.json"))
    st = next(x for x in s["per_stage"] if x["users"] == 1200)
    over = worst = 0.0
    pods = 0.0
    with open(d + "/timeline.csv") as f:
        for r in csv.DictReader(f):
            t = num(r["elapsed_s"])
            p95 = num(r["p95_latency_ms"])
            if p95 is not None and p95 > SLO:
                over += 1
            if p95 is not None and PEAK[0] <= t < PEAK[0] + 60:
                worst = max(worst, p95)
            pods += sum(num(v) or 0 for k, v in r.items()
                        if k in TARGETS)
    rows[cfg].append(dict(rps=st["client_rps"]["mean"], p95=st["p95_latency_ms_median"],
                          cvc=st["client_cv_10s"], cvs=st["server_cv_10s"],
                          worst=worst, over=over, pods=pods))

def ms(xs, fmt):
    m = stt.mean(xs)
    sd = stt.stdev(xs) if len(xs) > 1 else 0
    return f"{m:{fmt}}±{sd:{fmt}}"

base_pods = stt.mean(r["pods"] for r in rows["none"])
order = ["none", "memory", "cpu-t80", "cpu", "cpu-t30", "cpu-prescale", "cpu-tuned", "cpu-tuned-prescale"]
print(f"{'config':20} {'n':>2} {'rps':>10} {'p95':>12} {'cv_client':>14} {'cv_server':>14} {'worst_p95_awal':>16} {'detik>SLO':>12} {'biaya':>6}")
for cfg in order:
    xs = rows.get(cfg)
    if not xs:
        continue
    g = lambda k: [x[k] for x in xs]
    print(f"{cfg:20} {len(xs):2} {ms(g('rps'),'.0f'):>10} {ms(g('p95'),'.0f'):>12} "
          f"{ms(g('cvc'),'.3f'):>14} {ms(g('cvs'),'.3f'):>14} {ms(g('worst'),'.0f'):>16} "
          f"{ms(g('over'),'.0f'):>12} {stt.mean(g('pods'))/base_pods:5.1f}x")
print()
for cfg in order:
    for x in rows.get(cfg, []):
        print(f"{cfg:20} cvc={x['cvc']:.3f} p95={x['p95']:.0f} worst={x['worst']:.0f} over={x['over']:.0f}")
