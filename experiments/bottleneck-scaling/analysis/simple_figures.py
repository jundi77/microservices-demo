"""Plain-language figures and numbers for the simple deck (presentation/build_simple_deck.py).

Same data as mvp_figures.py, but drawn without statistics/ML vocabulary: no AUC, no ACF axis.
Numbers go to analysis/out/mvp/simple_numbers.json so the deck never types a number (LESSONS L-A3).

Run (after mvp_figures.py):  cd analysis && ../.venv-report/bin/python simple_figures.py
"""
import glob
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np               # noqa: E402
import pandas as pd              # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scalers"))
from campaign_summary import runs                     # noqa: E402
from compare_runs import locust_windows, SLO, SVCS    # noqa: E402
import pattern_forecast as pf                         # noqa: E402

FIG = os.path.join(HERE, "figs", "simple")
OUT = os.path.join(HERE, "out", "mvp")
RES = os.path.join(HERE, "..", "results")
os.makedirs(FIG, exist_ok=True)
plt.rcParams.update({"font.family": "serif",
                     "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
                     "figure.dpi": 130, "savefig.dpi": 200, "font.size": 13,
                     "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": 0.25})
OURS, HPA, GREYC = "#C44E52", "#4C72B0", "#8C8C8C"
N = json.load(open(os.path.join(OUT, "numbers.json")))   # produced by mvp_figures.py
S = {}


def save(fig, name):
    fig.savefig(os.path.join(FIG, name), bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------------------------
# 1. knee_periodic, every mode: share of requests in slow minutes, and average pods in use
# ---------------------------------------------------------------------------------------------
rows = []
for scen, mode, rep, d in runs():
    if scen != "knee_periodic":
        continue
    w, _ = locust_windows(d)
    t = pd.read_csv(os.path.join(d, "timeline.csv"))
    pods = t[[f"replicas_{s}" for s in SVCS]].sum(axis=1)
    rows.append(dict(mode=mode, slow=float(w.requests[w.p90 > SLO].sum() / w.requests.sum()),
                     avg_pods=float(pods.mean())))
kp = pd.DataFrame(rows).groupby("mode").agg(n=("slow", "size"), slow=("slow", "median"),
                                             slow_min=("slow", "min"), slow_max=("slow", "max"),
                                             avg_pods=("avg_pods", "median")).reset_index()
S["knee_periodic"] = kp.round(3).to_dict(orient="records")

# ---------------------------------------------------------------------------------------------
# 2. "spot the repeat": one recorded knee_periodic run, load vs our forecast (no ACF panel)
# ---------------------------------------------------------------------------------------------
ex = sorted(d for s, m, r, d in runs() if s == "knee_periodic" and m == "cpu")[0]
t = pd.read_csv(os.path.join(ex, "timeline.csv"), usecols=["elapsed_s", "rps_frontend"]).dropna()
ser = dict(zip(t.elapsed_s.astype(int), t.rps_frontend))
fc = pf.SeasonalNaive(horizon_s=45, acf_min=pf.ACF_MIN, pad=False)   # the controller's settings
pts, first = [], None
for e in range(0, max(ser) + 1):
    if e not in ser:
        continue
    fc.observe(e, ser[e])
    if e % 5 == 0:
        fc.refresh_period()
        out = fc.forecast(e)
        pts.append((e + 45, out["value"]))
        if first is None and fc.period:
            first = e
f = pd.DataFrame(pts, columns=["t", "fc"])
fig, ax = plt.subplots(figsize=(12, 4.6))
ax.plot(t.elapsed_s, t.rps_frontend, color="black", lw=1.4, label="real load (requests per second)")
ax.plot(f.t, f.fc, color=OURS, lw=1.8, label="what our controller expects 45 s later")
ax.axvspan(0, first, color=GREYC, alpha=0.12)
ax.text(20, 135, "learning the rhythm:\nexpects 'same as now'", fontsize=12, color="#444444", va="top")
ax.axvline(first, color=OURS, ls="--", lw=1.2)
ax.text(first + 10, 135, "repeat found\n(period 6 min)", fontsize=12, color=OURS, va="top")
ax.set_xlabel("seconds")
ax.set_ylabel("requests per second")
ax.set_ylim(0, 145)
ax.legend(frameon=False, loc="lower right")
ax.set_title("Once the repeat is found, the red line rises BEFORE the load does")
save(fig, "repeat.png")
S["repeat_found_s"] = int(first)

# ---------------------------------------------------------------------------------------------
# 3. live run: slow minutes and load, ours vs CPU HPA (no ACF axis)
# ---------------------------------------------------------------------------------------------
live = sorted(glob.glob(os.path.join(RES, "boutique-knee_periodic-patternscaler-*")))[-1]
cpu_dir = [d for d in glob.glob(os.path.join(RES, "boutique-knee_periodic-cpu-*"))
           if d.endswith(N["live_cpu_median_run"].split("cpu-")[1])][0]
wl, _ = locust_windows(live)
wc, _ = locust_windows(cpu_dir)
tl = pd.read_csv(os.path.join(live, "timeline.csv"))
fig, axes = plt.subplots(2, 1, figsize=(12, 6.2), sharex=True, gridspec_kw={"height_ratios": [1.2, 1]})
ax = axes[0]
ax.step(wl.index * 60, wl.p90, where="post", color=OURS, lw=2, label="our controller")
ax.step(wc.index * 60, wc.p90, where="post", color=HPA, lw=1.6, ls="--", label="Kubernetes HPA (typical run)")
ax.axhline(SLO, color="black", ls=":", lw=1.2)
ax.text(5, SLO * 1.06, "target: 200 ms", fontsize=11)
ax.set_ylabel("response time (ms)\n90 % of users faster than")
ax.legend(frameon=False, loc="upper right")
ax = axes[1]
ax.plot(tl.elapsed_s, tl.rps_frontend, color="black", lw=1.2)
ax.set_ylabel("load\n(requests/s)")
ax.set_xlabel("seconds into the test")
for a in axes:
    for e in (180, 540, 900):
        a.axvline(e, color="black", ls=":", lw=0.6)
fig.suptitle("Live test: three rush hours, 6 minutes apart", fontsize=14)
fig.tight_layout()
save(fig, "live.png")

# ---------------------------------------------------------------------------------------------
# 4. pods per service over time, ours vs HPA (same as the detailed deck, larger labels)
# ---------------------------------------------------------------------------------------------
tc = pd.read_csv(os.path.join(cpu_dir, "timeline.csv"))
fig, axes = plt.subplots(2, 1, figsize=(12, 6.2), sharex=True)
for ax, tt, name in ((axes[0], tl, "our controller"), (axes[1], tc, "Kubernetes HPA")):
    for s, c in (("frontend", "#4C72B0"), ("recommendationservice", "#C44E52"), ("currencyservice", "#55A868")):
        ax.plot(tt.elapsed_s, tt[f"replicas_{s}"], color=c, lw=1.8, label=s.replace("service", ""))
    ax.set_ylabel(f"copies (pods)\n{name}")
    ax.set_ylim(0, 4.8)
    ax.legend(frameon=False, loc="upper left", ncol=3, fontsize=11)
    for e in (180, 540, 900):
        ax.axvline(e, color="black", ls=":", lw=0.6)
axes[1].set_xlabel("seconds into the test (dotted = top of each rush hour)")
fig.suptitle("How many copies each busy service got", fontsize=14)
fig.tight_layout()
save(fig, "pods.png")

json.dump(S, open(os.path.join(OUT, "simple_numbers.json"), "w"), indent=1)
print(json.dumps(S, indent=1))
