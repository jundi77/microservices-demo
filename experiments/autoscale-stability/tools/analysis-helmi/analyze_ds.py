"""Ringkasan run periodic_2000: throughput, latency, ketersediaan recommendationservice, biaya.

  python3 analyze_ds.py results/boutique-periodic_2000-*/  > ringkasan.csv
"""
import csv
import json
import os
import statistics as st
import sys
import urllib.parse
import urllib.request

PROM = os.environ.get("PROMETHEUS_URL", "http://prometheus.192.168.18.60.sslip.io")
NS = os.environ.get("NAMESPACE", "boutique")

TARGETS = ["frontend", "productcatalogservice", "currencyservice",
           "recommendationservice", "cartservice", "checkoutservice"]
SLO = 500


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def stages(d):
    env = open(os.path.join(d, "scenario.env")).read()
    st_ = env.split('STAGES="')[1].split('"')[0].split()
    out, t = [], 0
    for s in st_:
        dur, users = map(int, s.split(":"))
        out.append((t, t + dur, users))
        t += dur
    return out


rows_out = []
for d in sys.argv[1:]:
    d = d.rstrip("/")
    tl = os.path.join(d, "timeline.csv")
    if not os.path.exists(tl):
        continue
    r = list(csv.DictReader(open(tl)))
    meta = json.load(open(os.path.join(d, "metadata.json")))
    name = os.path.basename(d)
    mode = meta.get("autoscale_mode")
    rep = meta.get("replicate")
    stg = stages(d)
    peaks = [(a, b) for a, b, u in stg if u > 100]

    def in_peak(t):
        return any(a + 30 <= t < b for a, b in peaks)

    el = [f(x["elapsed_s"]) or 0 for x in r]
    rps = [f(x["achieved_rps"]) or 0 for x in r]
    p95 = [f(x["p95_latency_ms"]) for x in r]
    pk = [i for i, t in enumerate(el) if in_peak(t)]
    rps_pk = [rps[i] for i in pk]
    p95_pk = [p95[i] for i in pk if p95[i] is not None]
    # CV throughput per jendela 10 s di puncak
    bins = {}
    for i in pk:
        bins.setdefault(int(el[i] // 10), []).append(rps[i])
    b = [st.mean(v) for v in bins.values()]
    cv = st.pstdev(b) / st.mean(b) if b and st.mean(b) else float("nan")
    over = sum(1 for x in p95 if x is not None and x > SLO)
    rec_ready = [f(x.get("replicas_recommendationservice")) for x in r]
    rec_zero_pk = sum(1 for i in pk if (rec_ready[i] or 0) < 1)
    rec_zero = sum(1 for x in rec_ready if (x or 0) < 1)
    rs = [f(x.get("restarts_recommendationservice")) for x in r]
    rs = [x for x in rs if x is not None]
    if rs:
        # jumlah kenaikan counter (counter reset saat pod diganti)
        restarts = sum(max(0, b_ - a_) for a_, b_ in zip(rs, rs[1:]))
    else:
        # bundle VM 100 tidak merekam restart: hitung dari Prometheus untuk jendela run
        w = dict(l.split("=", 1) for l in open(os.path.join(d, "measurement-window.env")).read().split() if "=" in l)
        t0, t1 = int(w["MEASUREMENT_START_EPOCH"]), int(w["MEASUREMENT_END_EPOCH"])
        q = (f'sum(increase(kube_pod_container_status_restarts_total{{namespace="{NS}",'
             f'pod=~"recommendationservice-.*",container="server"}}[{t1 - t0}s]))')
        try:
            res = json.load(urllib.request.urlopen(f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": q, "time": t1}), timeout=10))
            v = res["data"]["result"]
            restarts = round(float(v[0]["value"][1])) if v else 0
        except Exception:
            restarts = ""
    cost = sum(sum(f(x.get(f"replicas_{s}")) or 0 for s in TARGETS) for x in r)
    total = sum(f(x["sent"]) or 0 for x in r)
    fail = sum(f(x["failed"]) or 0 for x in r)
    rows_out.append({
        "run": name, "mode": mode, "rep": rep,
        "rps_peak": round(st.mean(rps_pk), 1),
        "p95_peak_median_ms": round(st.median(p95_pk)) if p95_pk else "",
        "p95_peak_p90_ms": round(sorted(p95_pk)[int(0.9 * len(p95_pk))]) if p95_pk else "",
        "cv_peak": round(cv, 3),
        "sec_p95_over_slo": over,
        "error_rate_pct": round(100 * fail / total, 3) if total else "",
        "rec_restarts": restarts,
        "rec_unavailable_sec": rec_zero,
        "rec_unavailable_peak_sec": rec_zero_pk,
        "replica_seconds": round(cost),
        "requests": int(total),
    })

w = csv.DictWriter(sys.stdout, fieldnames=list(rows_out[0].keys()))
w.writeheader()
for row in sorted(rows_out, key=lambda x: (x["mode"], x["rep"])):
    w.writerow(row)
