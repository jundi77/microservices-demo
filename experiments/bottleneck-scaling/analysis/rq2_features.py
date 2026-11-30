"""RQ2 analysis on existing campaign data: which signals predict SLO-violating windows?

Question (deck slide 15, RQ2): which metrics are suitable as features for an online-learning
autoscaler? This script answers the measurable part of it with the 117 valid evaluation runs of
the bottleneck-scaling campaign. No cluster access; it only reads results/.

Unit of analysis
    One 1-minute window of one run (the same windows the campaign's SLO uses).
Label
    y = 1 if the client (Locust) p90 of that window is > 200 ms (primary SLO, PLAN.md "SLO"),
    computed with compare_runs.locust_windows so it is identical to the campaign scoring.
Features
    Only signals a controller could read from Prometheus/the host at run time; client latency
    itself is NOT a feature (it is the label). Each feature is averaged over the window
    (see FEATURES below for the exact definition of each one).
Two prediction settings
    concurrent: features of window t vs label of window t   (does the signal "see" the violation?)
    leading:    features of window t vs label of window t+1 (does it warn one minute ahead?)
    The leading setting is the one that matters for proactive scaling.
Score
    ROC AUC of each single feature (0.5 = no information, 1.0 = perfect ranking; < 0.5 means the
    feature is higher in GOOD windows). AUC is computed from ranks (Mann-Whitney U), so it needs
    no model and no free threshold. 95 % interval: bootstrap over RUNS (windows of one run stay
    together), because windows within a run are not independent.

Known limits (written to the output README as well)
    - Observational: modes that scale more have both more pods and fewer violations, so a feature
      can rank well partly because it tracks the mode. This is association, not causation.
    - cAdvisor / kube-state-metrics are scraped every 30 s, so per-window means rest on ~2 samples.
    - Host PSI and HOST_CPU_BUSY exist in only 2 of 117 runs (metric missing in this Prometheus,
      LESSONS L-D2), so host CPU comes from host-monitor.csv (/proc, every 5 s) instead.

Run:
    cd analysis && ../.venv-report/bin/python rq2_features.py
Writes:
    out/rq2/windows.csv       one row per (run, window): label + all features
    out/rq2/auc.csv           AUC + 95 % CI per feature, setting and scenario
    out/rq2/auc_service.csv   AUC of each service's throttle ratio and p95 (for the traversal design)
    out/rq2/README.md         what the columns mean and the limits above
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from campaign_summary import runs           # yields only valid, finished, current-settings runs
from compare_runs import locust_windows, SLO, SVCS  # same windows and SLO as the campaign

OUT = os.path.join(HERE, "out", "rq2")
N_BOOT = 1000            # bootstrap resamples over runs
RNG = np.random.default_rng(20261130)  # fixed seed so the intervals are reproducible

# Backend services = every scaled service except the entry point.
BACKEND = [s for s in SVCS if s != "frontend"]

# Human-readable description of every pooled feature (also written to the README).
FEATURES = {
    "rps_frontend":       "Linkerd inbound requests/s at frontend (the offered load the controller sees)",
    "rps_trend":          "rps_frontend minus its value in the previous window (load going up or down)",
    "rps_per_pod":        "rps_frontend / total ready pods of the 10 scaled services (load per unit of capacity)",
    "throttle_max":       "highest CFS throttle ratio (throttled periods / periods) among the 10 services",
    "throttle_mean":      "mean CFS throttle ratio over the 10 services",
    "cpu_util_max":       "highest CPU usage / CPU request among the 10 services",
    "p95_backend_max":    "highest Linkerd server-side p95 among the 9 backend services (ms)",
    "p95_frontend_mesh":  "Linkerd server-side p95 of frontend (ms); close to the label itself, shown for reference",
    "pods_total":         "total ready pods of the 10 scaled services",
    "host_cpu_busy":      "host CPU busy fraction from /proc (host-monitor.csv, 5 s samples)",
    "host_load1":         "host 1-minute load average (host-monitor.csv)",
    # Naive baseline (LESSONS L-C4): "the next minute will be like this one".
    "persistence":        "baseline: this window's own label (1 = violating now); meaningful only in 'leading'",
}


def window_features(d):
    """Return one row per 1-min window of run directory d: label + features.

    Timeline rows (1 s) are assigned to the window of their elapsed second, exactly like the
    Locust history in locust_windows, so features and label cover the same minute.
    """
    w, _ = locust_windows(d)                       # index = window number, columns p90, requests
    t = pd.read_csv(os.path.join(d, "timeline.csv")).copy()  # copy: avoids a fragmented frame warning
    t["win"] = (t.elapsed_s // 60).astype(int)
    g = t.groupby("win")

    f = pd.DataFrame(index=w.index)
    f["p90_client"] = w.p90                        # kept for checking only, never used as feature
    f["requests"] = w.requests
    f["y"] = (w.p90 > SLO).astype(float)
    f.loc[w.p90.isna(), "y"] = np.nan              # window without requests: no label

    # --- load signals (Linkerd) ---
    f["rps_frontend"] = g["rps_frontend"].mean()
    f["rps_trend"] = f["rps_frontend"].diff()

    # --- capacity ---
    rep = g[[f"replicas_{s}" for s in SVCS]].mean()
    f["pods_total"] = rep.sum(axis=1)
    f["rps_per_pod"] = f["rps_frontend"] / f["pods_total"]

    # --- saturation signals (cAdvisor), per service then pooled ---
    thr = g[[f"throttle_ratio_{s}" for s in SVCS]].mean()
    thr.columns = SVCS
    f["throttle_max"] = thr.max(axis=1)
    f["throttle_mean"] = thr.mean(axis=1)
    cpu = g[[f"cpu_util_{s}" for s in SVCS]].mean()
    f["cpu_util_max"] = cpu.max(axis=1)

    # --- mesh latency (Linkerd server side) ---
    p95 = g[[f"p95_{s}" for s in SVCS]].mean()
    p95.columns = SVCS
    f["p95_backend_max"] = p95[BACKEND].max(axis=1)
    f["p95_frontend_mesh"] = p95["frontend"]

    # --- host (from /proc, because HOST_CPU_* is missing in Prometheus for most runs) ---
    hm = pd.read_csv(os.path.join(d, "host-monitor.csv"))
    t0 = int(t.timestamp_epoch.iloc[0])
    hm["win"] = ((hm.epoch - t0) // 60).astype(int)
    hg = hm.groupby("win")
    f["host_cpu_busy"] = hg.host_cpu_busy.mean()
    f["host_load1"] = hg.host_load1.mean()

    # --- per-service columns, used for the traversal question ---
    for s in SVCS:
        f[f"thr_{s}"] = thr[s]
        f[f"p95_{s}"] = p95[s]
    return f


def auc(x, y):
    """ROC AUC of score x for binary label y, via average ranks (ties count half).

    Equivalent to the Mann-Whitney U statistic divided by n_pos * n_neg.
    Returns NaN when one class is missing.
    """
    m = ~(np.isnan(x) | np.isnan(y))
    x, y = x[m], y[m]
    n1 = int(y.sum())
    n0 = len(y) - n1
    if n1 == 0 or n0 == 0:
        return np.nan
    ranks = pd.Series(x).rank(method="average").to_numpy()
    return float((ranks[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def auc_with_ci(sub, cols, ycol):
    """Point AUC plus a 95 % bootstrap interval (resampling whole runs) for every column.

    The same run resamples are shared by all columns, so one bootstrap draw is built once
    (as an index array) and reused; this keeps the run time to seconds instead of minutes.
    Returns {column: (point, lo, hi)}.
    """
    X = sub[cols].to_numpy(float)                  # windows x features
    y = sub[ycol].to_numpy(float)
    # Row indices of each run, so a resample is just a concatenation of index blocks.
    blocks = [np.flatnonzero(sub.run.to_numpy() == r) for r in sub.run.unique()]
    boots = np.full((N_BOOT, len(cols)), np.nan)
    for b in range(N_BOOT):
        pick = RNG.integers(0, len(blocks), size=len(blocks))
        idx = np.concatenate([blocks[i] for i in pick])
        for j in range(len(cols)):
            boots[b, j] = auc(X[idx, j], y[idx])
    out = {}
    for j, c in enumerate(cols):
        lo, hi = np.nanpercentile(boots[:, j], [2.5, 97.5])
        out[c] = (auc(X[:, j], y), lo, hi)
    return out


def score(df, cols, tag):
    """AUC table for the given feature columns, for both settings and per scenario."""
    rows = []
    # "onset" = leading, but only windows that are still within the SLO now: can the feature
    # warn BEFORE the first bad minute? This removes the easy case "bad now -> bad next".
    for setting, ycol in (("concurrent", "y"), ("leading", "y_next"), ("onset", "y_next")):
        for scen, sub in [("all", df)] + list(df.groupby("scenario")):
            sub = sub.dropna(subset=[ycol])
            if setting == "onset":
                sub = sub[sub.y == 0]
            res = auc_with_ci(sub, cols, ycol)
            for c in cols:
                a, lo, hi = res[c]
                rows.append(dict(set=tag, setting=setting, scenario=scen, feature=c,
                                 auc=round(a, 3), ci_lo=round(lo, 3), ci_hi=round(hi, 3),
                                 n_windows=len(sub), n_violating=int(sub[ycol].sum()),
                                 n_runs=sub.run.nunique()))
    return pd.DataFrame(rows)


def main():
    os.makedirs(OUT, exist_ok=True)

    # 1. Build the window table for every valid run.
    parts = []
    for scen, mode, rep, d in runs():
        f = window_features(d)
        f["y_next"] = f["y"].shift(-1)             # label of the following minute (leading setting)
        f["persistence"] = f["y"]                  # naive baseline feature
        f["scenario"], f["mode"], f["rep"], f["run"] = scen, mode, rep, os.path.basename(d)
        parts.append(f.reset_index())
    df = pd.concat(parts, ignore_index=True)
    df.to_csv(os.path.join(OUT, "windows.csv"), index=False)
    print(f"{df.run.nunique()} runs, {len(df)} windows, {int(df.y.sum())} violating (concurrent)")

    # 2. Pooled features.
    a = score(df, list(FEATURES), "pooled")
    a.to_csv(os.path.join(OUT, "auc.csv"), index=False)

    # 3. Per-service throttle ratio and p95: which service's signal tracks violations?
    svc_cols = [f"thr_{s}" for s in SVCS] + [f"p95_{s}" for s in SVCS]
    b = score(df, svc_cols, "per_service")
    b.to_csv(os.path.join(OUT, "auc_service.csv"), index=False)

    # 4. README next to the numbers (LESSONS L-D4: metrics live in files, not only stdout).
    with open(os.path.join(OUT, "README.md"), "w") as fh:
        fh.write("# RQ2 feature analysis (generated by analysis/rq2_features.py)\n\n")
        fh.write(f"Runs: {df.run.nunique()}; windows: {len(df)}; label: client p90 > {SLO:.0f} ms per 1-min window.\n\n")
        fh.write("Features:\n\n" + "\n".join(f"- `{k}`: {v}" for k, v in FEATURES.items()) + "\n\n")
        fh.write(__doc__.split("Known limits")[1].split("Run:")[0])

    # 5. Short console view: leading setting, all scenarios, sorted by distance from 0.5.
    for setting in ("concurrent", "leading", "onset"):
        v = a[(a.setting == setting) & (a.scenario == "all")].copy()
        v["info"] = (v.auc - 0.5).abs()
        print(f"\n{setting}:\n", v.sort_values("info", ascending=False)
              [["feature", "auc", "ci_lo", "ci_hi", "n_windows", "n_violating"]].to_string(index=False))


if __name__ == "__main__":
    main()
