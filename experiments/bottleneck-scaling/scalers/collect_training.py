"""Build scaler training data from Prometheus history of finished runs.

Read-only against Prometheus (query_range); never touches Kubernetes.

  pbscaler  -> CSV in the layout simulation/RandomForestClassify.py reads:
               <svc>&qps, <svc>&count, slo_reward (1 = entry p90 <= SLO in that step)
  deepscaler-> seq_<run>.npz with arr_0 of shape (T, N, F), the layout upstream
               prepareData.read_and_generate_dataset() consumes; plus adj_mx_init.npy
               from observed Linkerd call edges (replaces DeepScaler's Jaeger step)

Usage:
  python3 collect_training.py pbscaler   --prom URL --ns NS --start T0 --end T1 --out file.csv [--slo-ms 200]
  python3 collect_training.py deepscaler --prom URL --ns NS --start T0 --end T1 --out seq.npz [--step 30]
  python3 collect_training.py edges      --prom URL --ns NS --at T --out adj_mx_init.npy
T0/T1 are unix seconds (take them from a run's metadata, measurement window only).
"""
import argparse
import csv
import json
import os
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import linkerd_promql as lq  # noqa: E402

SERVICES = ["adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice",
            "frontend", "paymentservice", "productcatalogservice", "recommendationservice",
            "shippingservice"]


def q_range(prom, query, start, end, step):
    p = urllib.parse.urlencode({"query": query, "start": start, "end": end, "step": step})
    with urllib.request.urlopen(f"{prom}/api/v1/query_range?{p}", timeout=60) as r:
        return json.load(r)["data"]["result"]


def q_at(prom, query, at):
    p = urllib.parse.urlencode({"query": query, "time": at})
    with urllib.request.urlopen(f"{prom}/api/v1/query?{p}", timeout=60) as r:
        return json.load(r)["data"]["result"]


def _f(v):
    try:
        x = float(v)
        return 0.0 if x != x or x in (float("inf"), float("-inf")) else x
    except (TypeError, ValueError):
        return 0.0


def pbscaler(a):
    step = 5  # PBScaler config.step and its real_trace_5s training file
    rows = {}

    def put(series, col):
        for ts, v in series:
            rows.setdefault(int(float(ts)), {})[col] = _f(v)

    for r in q_range(a.prom, lq.svc_qps(a.ns), a.start, a.end, step):
        put(r["values"], r["metric"].get("destination_workload", "") + "&qps")
    for s in SERVICES:
        for r in q_range(a.prom, lq.svc_pods(a.ns, s), a.start, a.end, step):
            put(r["values"], s + "&count")
    # entry latency: frontend inbound p90 over all callers (ScalerEval uses ingress p90)
    entry = f'histogram_quantile(0.90, sum by (le) (irate(response_latency_ms_bucket{{namespace="{a.ns}",' \
            f'direction="inbound",srv_port!="4191",app="frontend"}}[1m])))'
    for r in q_range(a.prom, entry, a.start, a.end, step):
        put(r["values"], "entry_p90_ms")

    cols = [f"{s}&qps" for s in SERVICES] + [f"{s}&count" for s in SERVICES]
    new = not os.path.exists(a.out)
    with open(a.out, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp"] + cols + ["entry_p90_ms", "slo_reward"])
        for ts in sorted(rows):
            r = rows[ts]
            if "entry_p90_ms" not in r:
                continue  # no traffic -> no label
            w.writerow([ts] + [r.get(c, 0.0) for c in cols] +
                       [r["entry_p90_ms"], int(r["entry_p90_ms"] <= a.slo_ms)])


def deepscaler(a):
    import numpy as np
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    os.environ.setdefault("NAMESPACE", a.ns)
    os.environ["STEP_S"] = str(a.step)
    import run_deepscaler as rd  # same feature queries as the online loop
    rd.NS = a.ns
    n_t = (a.end - a.start) // a.step + 1
    seq = np.zeros((n_t, len(SERVICES), len(rd.FEATURES)), dtype=np.float32)
    for i, s in enumerate(SERVICES):
        for j, feat in enumerate(rd.FEATURES):
            for r in q_range(a.prom, rd.feature_query(feat, s, f"{a.step}s"), a.start, a.end, a.step):
                for ts, v in r["values"]:
                    k = round((float(ts) - a.start) / a.step)
                    if 0 <= k < n_t:
                        seq[k, i, j] = _f(v)
    np.savez(a.out, arr_0=seq)
    print(f"saved {a.out}: {seq.shape}")


def edges(a):
    import numpy as np
    adj = np.zeros((len(SERVICES), len(SERVICES)), dtype=np.float32)
    for r in q_at(a.prom, lq.call_edges(a.ns), a.at):
        src, dst = r["metric"].get("source_workload"), r["metric"].get("destination_workload")
        if src in SERVICES and dst in SERVICES and _f(r["value"][1]) > 0:
            adj[SERVICES.index(src), SERVICES.index(dst)] = 1.0
    np.save(a.out, adj)
    print(f"saved {a.out}: {int(adj.sum())} edges")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=["pbscaler", "deepscaler", "edges"])
    p.add_argument("--prom", required=True)
    p.add_argument("--ns", required=True)
    p.add_argument("--start", type=int)
    p.add_argument("--end", type=int)
    p.add_argument("--at", type=int)
    p.add_argument("--out", required=True)
    p.add_argument("--slo-ms", type=float, default=200.0)
    p.add_argument("--step", type=int, default=30)
    a = p.parse_args()
    a.prom = a.prom.rstrip("/")
    {"pbscaler": pbscaler, "deepscaler": deepscaler, "edges": edges}[a.kind](a)
