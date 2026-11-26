"""Campaign summary: every finished evaluation run (black_sale + knee_*), scored with
compare_runs.summarise (primary SLO: client p90 <= 200 ms per 1-min window, share of
requests in violating windows). Training (train_mix) and smoke runs are excluded, and so are runs made before the 2026-11-21
settings (no probes.txt: upstream probes, older budget/quota).

  <venv>/python3 analysis/campaign_summary.py
writes analysis/out/campaign_runs.csv, analysis/out/campaign_by_mode.csv,
       analysis/figs/campaign_<scenario>.png (per-run dots + median bar, monochrome)
"""
import glob
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from compare_runs import summarise  # noqa: E402

RES = os.path.join(HERE, "..", "results")
SCEN = ["black_sale", "knee_step", "knee_burst", "knee_periodic"]
plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
                     "figure.dpi": 130, "savefig.dpi": 220, "font.size": 10,
                     "axes.spines.top": False, "axes.spines.right": False})


def runs():
    for s in SCEN:
        for d in sorted(glob.glob(os.path.join(RES, f"boutique-{s}-*"))):
            if not (os.path.exists(os.path.join(d, "timeline.csv"))
                    and os.path.exists(os.path.join(d, "summary.json"))):  # summary.json = written last
                continue  # unfinished or failed
            if not os.path.exists(os.path.join(d, "probes.txt")):
                continue  # before the 2026-11-21 settings (tolerant probes, budget 20, quota per mode)
            meta = json.load(open(os.path.join(d, "metadata.json")))
            yield s, meta["autoscale_mode"], d.rsplit("-r", 1)[1], d


def main():
    rows = []
    for s, mode, rep, d in runs():
        r, _ = summarise(d)
        rows.append(dict(scenario=s, mode=mode, rep=f"r{rep}", **{k: v for k, v in r.items() if k != "scaler"}))
    df = pd.DataFrame(rows)
    df.to_csv(os.path.join(HERE, "out", "campaign_runs.csv"), index=False)
    v = "p90viol_req_total"
    g = df.groupby(["scenario", "mode"])
    by = g[v].agg(n="count", median="median", min="min", max="max").reset_index()
    by["pods_mean_median"] = g["pods_mean"].median().values
    by.to_csv(os.path.join(HERE, "out", "campaign_by_mode.csv"), index=False)
    with pd.option_context("display.width", 160, "display.max_rows", 200):
        print(by.round(3).to_string(index=False))

    for s in SCEN:
        b = by[by.scenario == s].sort_values("median")
        if b.empty:
            continue
        x = df[df.scenario == s]
        fig, ax = plt.subplots(figsize=(7.2, 0.34 * len(b) + 0.9))
        for i, m in enumerate(b["mode"]):
            pts = x[x["mode"] == m][v]
            ax.barh(i, b[b["mode"] == m]["median"].iloc[0], height=0.55, color="#c8c8c8", lw=0)
            ax.plot(pts, [i] * len(pts), "o", ms=4.5, mfc="black", mec="white", mew=0.8)
        ax.set_yticks(range(len(b)), [f"{m}  (n={n})" for m, n in zip(b["mode"], b["n"])])
        ax.invert_yaxis()
        ax.set_xlim(0, 1)
        ax.set_xlabel("share of requests in 1-min windows with client p90 > 200 ms (bar = median, dots = runs)")
        ax.grid(axis="x", color="#dddddd", lw=0.6)
        ax.set_axisbelow(True)
        ax.set_title(s, loc="left", fontsize=11)
        fig.tight_layout()
        fig.savefig(os.path.join(HERE, "figs", f"campaign_{s}.png"))
        plt.close(fig)


if __name__ == "__main__":
    main()
