"""Controller DeepScaler: tiap INTERVAL detik baca Prometheus, prediksi permintaan semua
service sekaligus, lalu set replika lewat kubectl.

Keputusan per service:
  prediktif  = ceil(RPS_prediksi x CPU_per_request / (request_CPU x target_util))
  reaktif    = rumus HPA dari CPU saat ini (jaring pengaman bila prediksi meleset)
  trust/SLA  = bila p95 service > SLO dan CPU ter-throttle, tambah 1 dari replika sekarang
  replika    = max(ketiganya), dibatasi [min, max]; scale-down memakai nilai maksimum
               dalam jendela stabilisasi (sama dengan HPA_SCALE_DOWN_WINDOW).
"""
import argparse
import csv
import json
import math
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request

import numpy as np
import torch

from dsmodel import FEATS, TARGETS, DeepScaler, replicas_for, transform

p = argparse.ArgumentParser()
p.add_argument("--model", required=True)
p.add_argument("--prometheus", required=True)
p.add_argument("--namespace", required=True)
p.add_argument("--queries", required=True, help="queries/boutique-metrics.env")
p.add_argument("--log", required=True)
p.add_argument("--interval", type=float, default=15)
p.add_argument("--util", type=float, default=0.5)
p.add_argument("--min", type=int, default=1)
p.add_argument("--max", type=int, default=10)
p.add_argument("--scale-down-window", type=float, default=60)
p.add_argument("--slo-ms", type=float, default=500)
a = p.parse_args()
torch.set_num_threads(1)

ck = torch.load(a.model, weights_only=False)
step, tau = ck["step"], ck["tau"]
model = DeepScaler(len(TARGETS), len(FEATS), tau)
model.load_state_dict(ck["state"])
model.eval()

qenv = {}
for line in open(a.queries):
    m = re.match(r"^([A-Z0-9_]+)=(.*)$", line.strip())
    if m:
        qenv[m.group(1)] = m.group(2).replace("__NAMESPACE__", a.namespace)
QUERY = {"rps": qenv["RPS_BY_APP"], "cpu": qenv["CPU_BY_DEPLOY"], "replicas": qenv["REPLICAS_BY_DEPLOY"],
         "p95": qenv["P95_BY_APP"],
         "throttle_ratio": qenv.get("THROTTLE_RATIO_BY_DEPLOY") or qenv["THROTTLED_BY_DEPLOY"]}


def kubectl(*args):
    return subprocess.run(["kubectl", "-n", a.namespace, *args], check=True,
                          capture_output=True, text=True).stdout


def requests_cores():
    out = {}
    for s in TARGETS:
        v = kubectl("get", "deployment", s, "-o",
                    'jsonpath={.spec.template.spec.containers[?(@.name=="server")].resources.requests.cpu}')
        out[s] = float(v[:-1]) / 1000 if v.endswith("m") else float(v)
    return out


def spec_replicas():
    data = json.loads(kubectl("get", "deployment", *TARGETS, "-o", "json"))
    return {d["metadata"]["name"]: d["spec"]["replicas"] for d in data["items"]}


def fetch_window(now):
    """[tau, N, C] rata-rata per `step` detik, sama dengan cara data latih dibuat."""
    n_sec = tau * step
    raw = np.full((n_sec, len(TARGETS), len(FEATS)), np.nan, dtype=np.float32)
    start = int(now) - n_sec + 1
    for j, feat in enumerate(FEATS):
        q = urllib.parse.urlencode({"query": QUERY[feat], "start": start, "end": start + n_sec - 1, "step": 1})
        res = json.load(urllib.request.urlopen(f"{a.prometheus}/api/v1/query_range?{q}", timeout=10))
        for series in res["data"]["result"]:
            name = next(iter(series["metric"].values()), "")
            if name in TARGETS:
                i = TARGETS.index(name)
                for ts, v in series["values"]:
                    k = int(float(ts)) - start
                    if 0 <= k < n_sec and v not in ("NaN", "+Inf", "-Inf"):
                        raw[k, i, j] = float(v)
    for i in range(len(TARGETS)):
        for j in range(len(FEATS)):
            col, last = raw[:, i, j], np.nan
            for k in range(n_sec):
                col[k] = last if np.isnan(col[k]) else col[k]
                last = col[k]
    raw = np.nan_to_num(raw, nan=0.0)
    return raw.reshape(tau, step, len(TARGETS), len(FEATS)).mean(axis=1)


req = requests_cores()
history = {s: [] for s in TARGETS}  # (waktu, replika yang diinginkan)
RPS, CPU, REP, P95, THR = (FEATS.index(f) for f in ("rps", "cpu", "replicas", "p95", "throttle_ratio"))
new = not os.path.exists(a.log)
logf = open(a.log, "a", newline="")
log = csv.writer(logf)
if new:
    log.writerow(["epoch", "service", "pred_rps", "rps_now", "cpu_now", "ready", "p95_now", "throttle_now",
                  "want_pred", "want_react", "want_sla", "current", "target", "latency_ms"])
print(f"DeepScaler aktif: interval {a.interval}s, util {a.util}, replika {a.min}-{a.max}, req {req}", flush=True)

while True:
    t0 = time.time()
    try:
        win = fetch_window(t0)
        x = ((transform(win) - ck["mean"]) / ck["std"]).transpose(1, 2, 0)[None]
        with torch.no_grad():
            delta = model(torch.tensor(x, dtype=torch.float32)).numpy()[0]
        pred = np.expm1(transform(win)[-1, :, RPS] + delta)  # model memprediksi residual
        cur = spec_replicas()
        last = win[-1]
        for i, s in enumerate(TARGETS):
            ready = last[i, REP]
            want_pred = replicas_for(max(pred[i], 0), ck["cpu_per_req"][s], req[s], a.util)
            util_now = last[i, CPU] / (max(ready, 1) * req[s])
            want_react = math.ceil(max(ready, 1) * util_now / a.util) if util_now / a.util > 1.1 else 1
            want_sla = cur[s] + 1 if last[i, P95] > a.slo_ms and last[i, THR] > 0.5 else 1
            want = min(a.max, max(a.min, want_pred, want_react, want_sla))
            history[s].append((t0, want))
            history[s] = [(t, w) for t, w in history[s] if t0 - t <= a.scale_down_window]
            target = max(w for _, w in history[s])
            if target != cur[s]:
                kubectl("scale", "deployment", s, f"--replicas={target}")
            log.writerow([int(t0), s, round(float(pred[i]), 2), round(float(last[i, RPS]), 2),
                          round(float(last[i, CPU]), 3), int(ready), round(float(last[i, P95]), 1),
                          round(float(last[i, THR]), 3), want_pred, want_react, want_sla, cur[s], target,
                          int((time.time() - t0) * 1000)])
        logf.flush()
    except Exception as e:  # satu siklus gagal tidak boleh menghentikan controller
        print(f"{time.strftime('%H:%M:%S')} siklus gagal: {e!r}", flush=True)
    time.sleep(max(0.0, a.interval - (time.time() - t0)))
