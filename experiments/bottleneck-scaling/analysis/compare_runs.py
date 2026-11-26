"""Side-by-side comparison of runs of the same scenario (any autoscaler).

  <venv>/python3 analysis/compare_runs.py <result_dir> <result_dir> [...]

Primary SLO (PLAN "SLO", fixed 2026-11-21): client (Locust) p90 <= 200 ms per 1-min window.
Window p90 = request-weighted median of Locust's per-second p90 (Aggregated row; Locust has
no raw latencies, so this is an approximation). Violation ratio = share of requests that fall
in violating windows, plus the count of violating windows. Sensitivity at 100 / 500 ms.
p95 (same windowing) is secondary, for continuity. Pods = sum of replicas over the 10 scaled
services (controller / redis-cart excluded, the same for every mode).
Also: p90/p95 at the steady peak, first scale-up after doors open, pods mean/max, pod-seconds,
errors, per-service max replicas, recommendationservice restarts (descriptive, not an SLO term). Writes analysis/out/compare_<profile>.csv
and analysis/figs/compare_<profile>.png.
"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from viz_autoscale import scaler_label, phases  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SLO = 200.0
SLO_SENS = (100.0, 500.0)
SVCS = ["frontend", "recommendationservice", "productcatalogservice", "currencyservice", "cartservice",
        "checkoutservice", "adservice", "shippingservice", "emailservice", "paymentservice"]
plt.rcParams.update({"figure.dpi": 130, "savefig.dpi": 220, "font.size": 9,
                     "axes.spines.top": False, "axes.spines.right": False})


def wmedian(x, wt):
    m = x.notna() & (wt > 0)
    x, wt = x[m].to_numpy(), wt[m].to_numpy()
    if not len(x):
        return np.nan
    o = np.argsort(x)
    c = np.cumsum(wt[o])
    return float(x[o][np.searchsorted(c, c[-1] / 2)])


def locust_windows(d):
    """Per 1-min window: requests, request-weighted median of per-second p90 and p95."""
    env = dict(l.strip().split("=", 1) for l in open(os.path.join(d, "measurement-window.env")) if "=" in l)
    t0 = int(env["MEASUREMENT_START_EPOCH"])
    h = pd.read_csv(os.path.join(d, "locust_stats_history.csv"), na_values=["N/A"])
    h = h[h.Name == "Aggregated"].copy()
    h["el"] = h.Timestamp - t0
    h = h[h.el >= 0].drop_duplicates("el")
    h["win"] = (h.el // 60).astype(int)
    rows = []
    for k, g in h.groupby("win"):
        rq = g["Requests/s"].fillna(0)
        rows.append(dict(win=k, requests=float(rq.sum()), p90=wmedian(g["90%"], rq), p95=wmedian(g["95%"], rq)))
    return pd.DataFrame(rows).set_index("win"), h


def viol(w, col, slo, lo=None, hi=None):
    if lo is not None:
        w = w[(w.index * 60 >= lo) & (w.index * 60 < hi)]
    bad = w[col] > slo
    req = w.requests.sum()
    return f"{int(bad.sum())}/{len(w)}", round(float(w.requests[bad].sum() / req), 3) if req else np.nan


def summarise(d):
    t = pd.read_csv(os.path.join(d, "timeline.csv")).copy()
    ph = phases(d)
    bounds = [p[0] for p in ph] + [int(t.elapsed_s.max()) + 1]
    w, h = locust_windows(d)
    r = dict(run=os.path.basename(d), scaler=scaler_label(d)[0].replace("Autoscaler: ", ""))
    for (a, name), z in zip(ph, bounds[1:]):
        r[f"p90viol_win_{name}"], r[f"p90viol_req_{name}"] = viol(w, "p90", SLO, a, z)
    r["p90viol_win_total"], r["p90viol_req_total"] = viol(w, "p90", SLO)
    for s_ in SLO_SENS:
        r[f"p90viol_req_total_{int(s_)}ms"] = viol(w, "p90", s_)[1]
    r["p95viol_win_total"], r["p95viol_req_total"] = viol(w, "p95", SLO)
    t["SCALED_PODS"] = t[[f"replicas_{v}" for v in SVCS if f"replicas_{v}" in t]].sum(axis=1)
    sale = [a for a, n in ph if n == "sale"]
    if sale:
        s0 = sale[0]
        pk = h[(h.el >= s0 + 120) & (h.el < s0 + 210)]
        r["p90_steady_peak_ms"] = wmedian(pk["90%"], pk["Requests/s"].fillna(0))
        r["p95_steady_peak_ms"] = wmedian(pk["95%"], pk["Requests/s"].fillna(0))
        r["p90_flash_crowd_max_1min"] = float(w[(w.index * 60 >= s0) & (w.index * 60 < s0 + 120)].p90.max())
        first = None
        for v in SVCS:
            c = f"replicas_{v}"
            if c in t:
                base = t[t.elapsed_s < s0][c].iloc[-30:].max()
                up = t[(t.elapsed_s >= s0) & (t[c] > base)]
                if len(up):
                    first = min(first, up.elapsed_s.iloc[0] - s0) if first is not None else up.elapsed_s.iloc[0] - s0
        r["first_scale_up_after_sale_s"] = first
    r["pods_mean"] = round(float(t.SCALED_PODS.mean()), 1)
    r["pods_max"] = float(t.SCALED_PODS.max())
    r["pod_seconds"] = float(t.SCALED_PODS.sum())
    r["errors_pct"] = round(100 * t.failed.sum() / max(t.sent.sum(), 1), 3)
    for v in SVCS:
        c = f"replicas_{v}"
        if c in t:
            r[f"max_{v[:6]}"] = int(t[c].max())
    if "restarts_recommendationservice" in t:
        r["rec_restarts"] = float(t.restarts_recommendationservice.ffill().diff().clip(lower=0).sum())
        r["rec_zero_ready_s"] = int((t.replicas_recommendationservice == 0).sum())
    return r, t


def main(dirs):
    rows, tls = [], []
    for d in dirs:
        r, t = summarise(d.rstrip("/"))
        rows.append(r)
        tls.append((r, t))
    df = pd.DataFrame(rows)
    prof = os.path.basename(dirs[0].rstrip("/")).split("-")[1]
    df.to_csv(os.path.join(HERE, "out", f"compare_{prof}.csv"), index=False)
    with pd.option_context("display.width", 200, "display.max_columns", 50):
        print(df.drop(columns=["run"]).T.to_string())

    fig, ax = plt.subplots(3, 1, figsize=(9, 6.6), sharex=True, gridspec_kw=dict(height_ratios=[0.8, 1.4, 1.4]))
    ax[0].plot(tls[0][1].elapsed_s, tls[0][1].users, c="k", lw=1)
    ax[0].set_ylabel("users")
    styles = ["-", "--", ":", "-."]
    cols = ["#2a6fdb", "#e0663a", "#3aa76d", "#8e5cd9"]
    for i, (r, t) in enumerate(tls):
        lab = r["scaler"].split(",")[0]
        w, _ = locust_windows(dirs[i].rstrip("/"))
        ax[1].step(w.index * 60, w.p90, where="post", c=cols[i], ls=styles[i], lw=1.3, label=lab)
        ax[2].step(t.elapsed_s, t.SCALED_PODS, where="post", c=cols[i], ls=styles[i], lw=1.3, label=lab)
    ax[1].axhline(SLO, c="k", ls=":", lw=0.8)
    ax[1].set(yscale="log", ylabel="client p90 (ms)\n1-min window")
    ax[1].legend(frameon=False, fontsize=8)
    ax[2].set(ylabel="ready pods\n(10 scaled services)", xlabel="measurement time (s)")
    for a in ax:
        for x0, name in phases(dirs[0].rstrip("/"))[1:]:
            a.axvline(x0, c="grey", lw=0.6, ls="--")
    fig.suptitle(f"{prof}: " + " vs ".join(r["scaler"].split(",")[0] for r, _ in tls), fontsize=10)
    fig.tight_layout()
    fig.savefig(os.path.join(HERE, "figs", f"compare_{prof}.png"))
    print(os.path.join(HERE, "figs", f"compare_{prof}.png"))


if __name__ == "__main__":
    main(sys.argv[1:])
