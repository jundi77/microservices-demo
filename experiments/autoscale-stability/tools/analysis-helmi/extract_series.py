import csv, glob, json, os, statistics as st
R = os.path.expanduser("~/microservices-demo/experiments/autoscale-stability/results")
out = {}
for d in sorted(glob.glob(R + "/boutique-periodic_2000-*")):
    tl = d + "/timeline.csv"
    if not os.path.exists(tl):
        continue
    meta = json.load(open(d + "/metadata.json"))
    key = f'{meta["autoscale_mode"]}-r{meta["replicate"]}'
    rows = list(csv.DictReader(open(tl)))
    t0 = int(rows[0]["timestamp_epoch"])
    def f(x):
        try: return float(x)
        except: return None
    bins = {}
    for r in rows:
        b = int(f(r["elapsed_s"]) // 10)
        bins.setdefault(b, []).append(r)
    ser = {k: [] for k in ["users", "rps", "p95", "rec_ready", "fe_ready", "cur_ready", "pc_ready"]}
    for b in sorted(bins):
        v = bins[b]
        def m(col, agg=st.mean):
            xs = [f(x[col]) for x in v if f(x[col]) is not None]
            return round(agg(xs), 2) if xs else None
        ser["users"].append(m("users"))
        ser["rps"].append(m("achieved_rps"))
        ser["p95"].append(m("p95_latency_ms", st.median))
        ser["rec_ready"].append(m("replicas_recommendationservice", min))
        ser["fe_ready"].append(m("replicas_frontend"))
        ser["cur_ready"].append(m("replicas_currencyservice"))
        ser["pc_ready"].append(m("replicas_productcatalogservice"))
    dec = d + "/deepscaler-decisions.csv"
    if os.path.exists(dec):
        dd = [x for x in csv.DictReader(open(dec))]
        ser["ds"] = {}
        for s in ["frontend", "recommendationservice", "currencyservice"]:
            ser["ds"][s] = [(int(x["epoch"]) - t0, float(x["pred_rps"]), float(x["rps_now"]), int(x["target"]), int(x["want_pred"]), int(x["want_react"])) for x in dd if x["service"] == s and int(x["epoch"]) >= t0]
    out[key] = ser
json.dump(out, open(os.path.expanduser("~/series.json"), "w"))
print({k: len(v["rps"]) for k, v in out.items()})
