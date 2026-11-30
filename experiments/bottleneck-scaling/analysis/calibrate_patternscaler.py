"""Calibrate the two data-derived constants of the patternscaler controller.

Every free constant must have a source (LESSONS L-A6). This script derives them from the 117
valid campaign runs and writes them, with their source, to
models/patternscaler/thresholds.json, which the controller reads at start-up.

1. THROTTLE_HOT (θ): throttle ratio above which a service counts as saturated.
   Source: the Youden point (cut-off maximising TPR - FPR) of the ROC of `throttle_max`
   (highest throttle ratio among the 10 services in a 1-min window) for "this window violates
   the SLO" (client p90 > 200 ms). Uses analysis/out/rq2/windows.csv (run rq2_features.py first).

2. CAPACITY_RPS_PER_POD[s] (c_s): requests/s one pod of service s handles before it throttles.
   Source: for each service, 1-min windows of all runs with
       per-pod RPS = Linkerd inbound RPS of s / ready replicas of s
       label       = throttle ratio of s > θ
   c_s = Youden point of per-pod RPS for that label. Services whose throttle never exceeds θ in
   enough windows get no capacity (the controller leaves them to the reactive throttle rule).

Also reported, not used by the controller: how well each cut-off separates (AUC, TPR, FPR), so the
deck can show the calibration is not arbitrary.

Run:   cd analysis && ../.venv-report/bin/python calibrate_patternscaler.py
"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from campaign_summary import runs
from compare_runs import SVCS
from rq2_features import auc

OUT_JSON = os.path.join(HERE, "..", "models", "patternscaler", "thresholds.json")
MIN_POSITIVE_WINDOWS = 20   # a service needs at least this many throttled windows to get a c_s


def youden(score, label):
    """Return (cut, tpr, fpr): the cut-off on `score` that maximises TPR - FPR for `label`.

    A window is predicted positive when score >= cut. Candidate cuts are the observed values.
    """
    m = ~(np.isnan(score) | np.isnan(label))
    s, y = score[m], label[m].astype(bool)
    best = (np.nan, 0.0, 0.0, -1.0)
    for cut in np.unique(s):
        pred = s >= cut
        tpr = (pred & y).sum() / max(1, y.sum())
        fpr = (pred & ~y).sum() / max(1, (~y).sum())
        if tpr - fpr > best[3]:
            best = (float(cut), float(tpr), float(fpr), float(tpr - fpr))
    return best[:3]


def per_service_windows():
    """1-min windows per (run, service): mean RPS, ready replicas, throttle ratio."""
    rows = []
    for scen, mode, rep, d in runs():
        t = pd.read_csv(os.path.join(d, "timeline.csv")).copy()
        t["win"] = (t.elapsed_s // 60).astype(int)
        g = t.groupby("win")
        for s in SVCS:
            w = pd.DataFrame({"rps": g[f"rps_{s}"].mean(), "replicas": g[f"replicas_{s}"].mean(),
                              "throttle": g[f"throttle_ratio_{s}"].mean()})
            w["svc"], w["run"], w["scenario"] = s, os.path.basename(d), scen
            rows.append(w.reset_index())
    df = pd.concat(rows, ignore_index=True)
    df["rps_per_pod"] = df.rps / df.replicas.where(df.replicas > 0)
    return df


def main():
    # --- 1. θ from the RQ2 window table --------------------------------------------------------
    w = pd.read_csv(os.path.join(HERE, "out", "rq2", "windows.csv"))
    theta, tpr, fpr = youden(w.throttle_max.to_numpy(float), w.y.to_numpy(float))
    theta_auc = auc(w.throttle_max.to_numpy(float), w.y.to_numpy(float))
    print(f"THROTTLE_HOT = {theta:.3f}  (TPR {tpr:.2f}, FPR {fpr:.2f}, AUC {theta_auc:.3f})")

    # --- 2. c_s per service ----------------------------------------------------------------------
    df = per_service_windows()
    cap, report = {}, []
    for s in SVCS:
        sub = df[df.svc == s].dropna(subset=["rps_per_pod", "throttle"])
        label = (sub.throttle > theta).to_numpy(float)
        npos = int(label.sum())
        row = dict(service=s, windows=len(sub), throttled_windows=npos)
        if npos >= MIN_POSITIVE_WINDOWS:
            cut, tp, fp = youden(sub.rps_per_pod.to_numpy(float), label)
            cap[s] = round(cut, 2)
            row.update(capacity_rps_per_pod=round(cut, 2), tpr=round(tp, 2), fpr=round(fp, 2),
                       auc=round(auc(sub.rps_per_pod.to_numpy(float), label), 3))
        report.append(row)
    rep = pd.DataFrame(report)
    print(rep.to_string(index=False))

    # --- write, with provenance ---------------------------------------------------------------
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    out = {
        "THROTTLE_HOT": round(theta, 3),
        "THROTTLE_HOT_source": (f"Youden point of throttle_max vs client p90>200ms per 1-min window, "
                                f"{w.run.nunique()} runs / {len(w)} windows; TPR {tpr:.2f}, FPR {fpr:.2f}, "
                                f"AUC {theta_auc:.3f} (analysis/calibrate_patternscaler.py)"),
        "CAPACITY_RPS_PER_POD": cap,
        "CAPACITY_source": ("per service: Youden point of (Linkerd inbound RPS / ready replicas) vs "
                            "throttle ratio > THROTTLE_HOT, 1-min windows of all valid runs; services "
                            f"with < {MIN_POSITIVE_WINDOWS} throttled windows get no capacity"),
        "calibration_table": report,
        "note": "in-sample: calibrated on the same campaign the new mode is compared with",
    }
    with open(OUT_JSON, "w") as fh:
        json.dump(out, fh, indent=2)
    print("wrote", os.path.relpath(OUT_JSON, HERE))


if __name__ == "__main__":
    main()
