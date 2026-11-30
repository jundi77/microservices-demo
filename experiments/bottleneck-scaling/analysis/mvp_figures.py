"""Figures and numbers for the MVP deck (presentation/build_mvp_deck.py).

Every number the deck quotes is computed here and written to analysis/out/mvp/numbers.json, so no
number on a slide is typed by hand (LESSONS L-A3). Figures go to analysis/figs/mvp/*.png and keep
their own colours (the deck itself is monochrome).

Inputs (all produced earlier, nothing re-run on the cluster):
    out/rq2/auc.csv, out/rq2/auc_service.csv           rq2_features.py
    out/rq1_replay/per_run.csv, peaks.csv               rq1_replay.py
    ../models/patternscaler/thresholds.json             calibrate_patternscaler.py
    out/report/*_by_mode.csv                            campaign_report.ipynb
    ../results/boutique-knee_periodic-patternscaler-*   the live run (2026-11-30)

Run:  cd analysis && ../.venv-report/bin/python mvp_figures.py
"""
import glob
import json
import os
import re
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np               # noqa: E402
import pandas as pd              # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scalers"))
from campaign_summary import runs                                  # noqa: E402
from compare_runs import locust_windows, SLO, SVCS                 # noqa: E402
from calibrate_patternscaler import per_service_windows            # noqa: E402
import pattern_forecast as pf                                      # noqa: E402

FIG = os.path.join(HERE, "figs", "mvp")
OUT = os.path.join(HERE, "out", "mvp")
RES = os.path.join(HERE, "..", "results")
os.makedirs(FIG, exist_ok=True)
os.makedirs(OUT, exist_ok=True)

# Same look as the campaign figures: serif text, light grid, no top/right spines.
plt.rcParams.update({"font.family": "serif",
                     "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
                     "figure.dpi": 130, "savefig.dpi": 200, "font.size": 11,
                     "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.alpha": 0.25})

# Colour per feature family (figures may use colour; the deck is monochrome).
FAMILY = {"rps_frontend": "load", "rps_trend": "load", "rps_per_pod": "capacity", "pods_total": "capacity",
          "throttle_max": "saturation", "throttle_mean": "saturation", "cpu_util_max": "saturation",
          "p95_backend_max": "latency", "p95_frontend_mesh": "latency",
          "host_cpu_busy": "host", "host_load1": "host", "persistence": "baseline"}
FAM_COLOR = {"load": "#4C72B0", "capacity": "#8172B2", "saturation": "#C44E52", "latency": "#DD8452",
             "host": "#8C8C8C", "baseline": "#000000"}
NICE = {"rps_frontend": "frontend RPS", "rps_trend": "RPS trend (Δ 1 min)", "rps_per_pod": "RPS per pod",
        "pods_total": "total pods", "throttle_max": "max throttle ratio", "throttle_mean": "mean throttle ratio",
        "cpu_util_max": "max CPU / request", "p95_backend_max": "max backend p95 (mesh)",
        "p95_frontend_mesh": "frontend p95 (mesh)", "host_cpu_busy": "host CPU busy", "host_load1": "host load1",
        "persistence": "persistence (baseline)"}
MODE_LABEL = {"none": "none", "alloc": "alloc (static)", "cpu": "CPU HPA", "keda-latency": "KEDA latency",
              "pbscaler": "PBScaler", "pbscaler-fixcap": "PBScaler cap-fixed", "deepscaler": "DeepScaler v1",
              "deepscaler2": "DeepScaler v2", "patternscaler": "patternscaler (ours)"}
MODE_COLOR = {"none": "#8C8C8C", "alloc": "#937860", "cpu": "#4C72B0", "keda-latency": "#DD8452",
              "pbscaler": "#55A868", "pbscaler-fixcap": "#8FD18F", "deepscaler": "#8172B2",
              "deepscaler2": "#B9A9E0", "patternscaler": "#C44E52"}
N = {}   # everything the deck quotes


def save(fig, name):
    fig.savefig(os.path.join(FIG, name), bbox_inches="tight")
    plt.close(fig)


# =============================================================================================
# 0. Campaign tables (already computed by the campaign notebook; copied into numbers.json)
# =============================================================================================
for scen in ("black_sale", "knee_step", "knee_burst", "knee_periodic"):
    t = pd.read_csv(os.path.join(HERE, "out", "report", f"{scen}_by_mode.csv"))
    N[f"campaign_{scen}"] = t.to_dict(orient="records")
N["campaign_runs"] = sum(1 for s_, m_, r_, d_ in runs() if m_ != "patternscaler")   # campaign only

# =============================================================================================
# 1. RQ2: AUC per feature and setting
# =============================================================================================
auc = pd.read_csv(os.path.join(HERE, "out", "rq2", "auc.csv"))
svc = pd.read_csv(os.path.join(HERE, "out", "rq2", "auc_service.csv"))
win = pd.read_csv(os.path.join(HERE, "out", "rq2", "windows.csv"))
N["rq2_windows"] = int(len(win))
N["rq2_violating"] = int(win.y.sum())
N["rq2_runs"] = int(win.run.nunique())
on = auc[(auc.setting == "onset") & (auc.scenario == "all")]
N["rq2_onset_windows"] = int(on.n_windows.iloc[0])
N["rq2_onsets"] = int(on.n_violating.iloc[0])
N["rq2_table"] = (auc[auc.scenario == "all"].pivot(index="feature", columns="setting", values="auc")
                  .round(3).reset_index().to_dict(orient="records"))
N["rq2_onset_ci"] = on.set_index("feature")[["auc", "ci_lo", "ci_hi"]].round(3).to_dict(orient="index")

order = on[on.feature != "persistence"].sort_values("auc").feature.tolist() + ["persistence"]
fig, axes = plt.subplots(1, 3, figsize=(15, 6.2), sharey=True)
for ax, setting, title in zip(axes, ("concurrent", "leading", "onset"),
                              ("concurrent: does it see the bad minute?",
                               "leading: bad next minute?",
                               "onset: warning before the FIRST bad minute")):
    a = auc[(auc.setting == setting) & (auc.scenario == "all")].set_index("feature").reindex(order)
    if setting != "leading":
        # persistence = this window's own label: trivially 1.0 concurrently, 0.5 by construction at onset
        a.loc["persistence", ["auc", "ci_lo", "ci_hi"]] = np.nan
    y = np.arange(len(order))
    cols = [FAM_COLOR[FAMILY[f]] for f in order]
    ax.barh(y, a.auc - 0.5, left=0.5, color=cols, alpha=0.85, height=0.65)
    ax.errorbar(a.auc, y, xerr=[a.auc - a.ci_lo, a.ci_hi - a.auc], fmt="none", ecolor="black", lw=1, capsize=2)
    for yi, v, hi in zip(y, a.auc, a.ci_hi):
        if not np.isnan(v):
            ax.text(max(hi, 0.5) + 0.012, yi, f"{v:.2f}", va="center", fontsize=9)
        elif order[yi] == "persistence":
            ax.text(0.51, yi, "n/a (is the label itself)", va="center", fontsize=8, color="#555555")
    ax.axvline(0.5, color="black", lw=0.8)
    ax.set_xlim(0.35, 1.05)
    ax.set_title(title, fontsize=11)
    ax.set_xlabel("AUC (0.5 = no information)")
axes[0].set_yticks(np.arange(len(order)))
axes[0].set_yticklabels([NICE[f] for f in order])
handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in FAM_COLOR.values()]
fig.legend(handles, FAM_COLOR.keys(), loc="lower center", ncol=6, frameon=False, bbox_to_anchor=(0.55, -0.04))
fig.suptitle(f"RQ2: single-signal AUC for client p90 > 200 ms per 1-min window "
             f"({N['rq2_runs']} runs, {N['rq2_windows']} windows; bars = 95 % CI, bootstrap over runs)", fontsize=12)
save(fig, "rq2_auc.png")

# per service, onset: throttle vs mesh p95
s_on = svc[(svc.setting == "onset") & (svc.scenario == "all")].set_index("feature")
fig, ax = plt.subplots(figsize=(11, 4.6))
x = np.arange(len(SVCS))
thr = [s_on.loc[f"thr_{s}", "auc"] for s in SVCS]
p95 = [s_on.loc[f"p95_{s}", "auc"] for s in SVCS]
ax.bar(x - 0.2, thr, 0.4, color=FAM_COLOR["saturation"], label="throttle ratio of the service")
ax.bar(x + 0.2, p95, 0.4, color=FAM_COLOR["latency"], label="mesh p95 of the service")
ax.axhline(0.5, color="black", lw=0.8)
ax.set_ylim(0.4, 0.7)
ax.set_xticks(x)
ax.set_xticklabels([s.replace("service", "") for s in SVCS], rotation=25)
ax.set_ylabel("onset AUC")
ax.legend(frameon=False, loc="upper right")
ax.set_title("RQ2 per service: which service's signal warns before the first bad minute")
save(fig, "rq2_service.png")
N["rq2_service_onset"] = {s: {"throttle": round(float(t), 3), "p95": round(float(p), 3)}
                          for s, t, p in zip(SVCS, thr, p95)}

# per scenario heat map (onset)
feats = [f for f in order if f != "persistence"][::-1]
scen = ["black_sale", "knee_step", "knee_burst", "knee_periodic"]
hm = (auc[(auc.setting == "onset") & auc.scenario.isin(scen)]
      .pivot(index="feature", columns="scenario", values="auc").reindex(index=feats, columns=scen))
fig, ax = plt.subplots(figsize=(8.5, 5.6))
im = ax.imshow(hm.values, cmap="RdBu_r", vmin=0.3, vmax=0.9, aspect="auto")
for i in range(hm.shape[0]):
    for j in range(hm.shape[1]):
        ax.text(j, i, f"{hm.values[i, j]:.2f}", ha="center", va="center", fontsize=9)
ax.set_xticks(range(len(scen)))
ax.set_xticklabels(scen)
ax.set_yticks(range(len(feats)))
ax.set_yticklabels([NICE[f] for f in feats])
ax.grid(False)
fig.colorbar(im, ax=ax, label="onset AUC")
ons = auc[(auc.setting == "onset")].groupby("scenario").first()
ax.set_title("Onset AUC per scenario (red = warns, blue = misleading)")
save(fig, "rq2_scenario.png")
N["rq2_onsets_per_scenario"] = {s: int(ons.loc[s, "n_violating"]) for s in scen}
N["rq2_periodic_range"] = [round(float(hm["knee_periodic"].min()), 2), round(float(hm["knee_periodic"].max()), 2)]

# =============================================================================================
# 2. Lead time: HPA scale-up decision -> new replica ready (CPU HPA knee runs)
# =============================================================================================
lag = []
for d in glob.glob(os.path.join(RES, "boutique-knee_*-cpu-*")):
    if not os.path.exists(os.path.join(d, "probes.txt")):
        continue
    e = pd.read_csv(os.path.join(d, "hpa-events.csv"))
    t = pd.read_csv(os.path.join(d, "timeline.csv"))
    for _, r in e.iterrows():
        col = f"replicas_{r.hpa}"
        if col not in t:
            continue
        before = t[t.timestamp_epoch < r.epoch]
        if not len(before) or before[col].iloc[-1] >= r.new_size:
            continue                                     # scale-ups only (LESSONS L-D6)
        after = t[(t.timestamp_epoch >= r.epoch) & (t[col] >= r.new_size)]
        if len(after):
            lag.append(int(after.timestamp_epoch.iloc[0] - r.epoch))
lag = np.array(lag)
N["lead"] = {"n": int(len(lag)), "median": float(np.median(lag)), "p90": round(float(np.percentile(lag, 90)), 1),
             "max": int(lag.max())}
fig, ax = plt.subplots(figsize=(7.5, 3.8))
ax.hist(lag, bins=np.arange(0, lag.max() + 10, 5), color="#4C72B0", alpha=0.85)
ax.axvline(np.median(lag), color="black", ls="--", lw=1, label=f"median {np.median(lag):.0f} s")
ax.axvline(np.percentile(lag, 90), color="#C44E52", lw=1.5, label=f"p90 {np.percentile(lag, 90):.0f} s  -> horizon 45 s")
ax.set_xlabel("seconds from HPA scale-up decision to the new replica being ready")
ax.set_ylabel("scale-ups")
ax.legend(frameon=False)
ax.set_title(f"How far ahead must we know? ({len(lag)} scale-ups, CPU HPA, knee scenarios)")
save(fig, "lead_time.png")

# =============================================================================================
# 3. RQ1 replay
# =============================================================================================
pr = pd.read_csv(os.path.join(HERE, "out", "rq1_replay", "per_run.csv"))
pk = pd.read_csv(os.path.join(HERE, "out", "rq1_replay", "peaks.csv"))
summ = pr.groupby(["scenario", "forecaster"]).agg(mae=("mae", "median"), mae_min=("mae", "min"),
                                                  mae_max=("mae", "max"), under=("under_share", "median"),
                                                  runs=("run", "nunique")).round(3).reset_index()
N["rq1_summary"] = summ.to_dict(orient="records")
kp = pk[pk.scenario == "knee_periodic"].groupby(["forecaster", "ramp"]).peak_ratio.agg(["median", "min", "max"]).round(3)
N["rq1_peak"] = {f"{f}|{r}": v for (f, r), v in kp.to_dict(orient="index").items()}
fp = pr[pr.forecaster == "seasonal@0.5"]
N["rq1_period_found"] = {s: int(g.first_period_s.notna().sum()) for s, g in fp.groupby("scenario")}
N["rq1_runs"] = {s: int(g.run.nunique()) for s, g in fp.groupby("scenario")}
N["rq1_first_period_median"] = float(fp[fp.scenario == "knee_periodic"].first_period_s.median())

fig, axes = plt.subplots(1, 2, figsize=(14, 4.8), gridspec_kw={"width_ratios": [1.5, 1]})
ax = axes[0]
fcs = ["persistence", "seasonal@0.5", "seasonal+pad@0.5"]
fcol = {"persistence": "#8C8C8C", "seasonal@0.5": "#C44E52", "seasonal+pad@0.5": "#DD8452"}
for i, sc in enumerate(scen):
    for j, f in enumerate(fcs):
        v = pr[(pr.scenario == sc) & (pr.forecaster == f)].mae
        xs = i + (j - 1) * 0.25 + np.random.default_rng(1).uniform(-0.05, 0.05, len(v))
        ax.scatter(xs, v, s=10, color=fcol[f], alpha=0.7, label=f if i == 0 else None)
        ax.plot([i + (j - 1) * 0.25 - 0.1, i + (j - 1) * 0.25 + 0.1], [v.median()] * 2, color="black", lw=1.5)
ax.set_xticks(range(len(scen)))
ax.set_xticklabels(scen)
ax.set_ylabel("MAE of 45-s-ahead forecast (req/s)")
ax.set_yscale("log")
ax.legend(frameon=False, loc="upper left", markerscale=2)
ax.set_title("Forecast error per run (dots = runs, bar = median)")
ax = axes[1]
for f, off in (("persistence", -0.2), ("seasonal@0.5", 0.2)):
    for r in (1, 2, 3):
        v = pk[(pk.scenario == "knee_periodic") & (pk.forecaster == f) & (pk.ramp == r)].peak_ratio
        ax.scatter(r + off + np.random.default_rng(r).uniform(-0.05, 0.05, len(v)), v, s=12, color=fcol[f], alpha=0.7,
                   label=f if r == 1 else None)
ax.axhline(1, color="black", lw=0.8, ls="--")
ax.set_xticks([1, 2, 3])
ax.set_xticklabels(["surge 1", "surge 2", "surge 3"])
ax.set_ylabel("forecast 45 s before the peak / actual peak")
ax.set_title("knee_periodic: was the peak foreseen? (1 = yes)")
ax.legend(frameon=False, loc="upper left", markerscale=2)
save(fig, "rq1_replay.png")

# example run: actual vs forecasts over time
ex = sorted(d for s, m, r, d in runs() if s == "knee_periodic" and m == "cpu")[0]
t = pd.read_csv(os.path.join(ex, "timeline.csv"), usecols=["elapsed_s", "rps_frontend"]).dropna()
ser = dict(zip(t.elapsed_s.astype(int), t.rps_frontend))
per = pf.SeasonalNaive(horizon_s=45, acf_min=2.0, pad=False)   # same settings as rq1_replay / controller
sea = pf.SeasonalNaive(horizon_s=45, acf_min=0.5, pad=False)
probe = pf.SeasonalNaive(horizon_s=45, acf_min=-1)
rows, first = [], None
for e in range(0, max(ser) + 1):
    if e not in ser:
        continue
    for f in (per, sea, probe):
        f.observe(e, ser[e])
    if e % 5 == 0:
        lagb, best = pf.detect_period(probe.bins(), acf_min=-1)
        per.set_period(lagb, best)
        sea.set_period(lagb, best)
        rows.append((e + 45, per.forecast(e)["value"], sea.forecast(e)["value"], best))
        if first is None and sea.period:
            first = e
fx = pd.DataFrame(rows, columns=["t", "persistence", "seasonal", "acf"])
fig, axes = plt.subplots(2, 1, figsize=(13, 5.6), sharex=True, gridspec_kw={"height_ratios": [2.2, 1]})
ax = axes[0]
ax.plot(t.elapsed_s, t.rps_frontend, color="black", lw=1, label="actual frontend RPS")
ax.plot(fx.t, fx.persistence, color="#8C8C8C", lw=1.2, label="persistence forecast (made 45 s earlier)")
ax.plot(fx.t, fx.seasonal, color="#C44E52", lw=1.4, label="seasonal-naive forecast (made 45 s earlier)")
for e in (180, 540, 900):
    ax.axvline(e, color="black", ls=":", lw=0.8)
ax.axvline(first, color="#C44E52", ls="--", lw=1)
ax.text(first + 5, ax.get_ylim()[1] * 0.92, f"period accepted at {first} s", color="#C44E52", fontsize=10)
ax.set_ylabel("req/s")
ax.legend(frameon=False, loc="upper left", fontsize=9)
ax.set_title(f"Replay of one recorded knee_periodic run ({os.path.basename(ex)}); dotted = ends of rising ramps", fontsize=11)
ax = axes[1]
ax.plot(fx.t - 45, fx.acf, color="#4C72B0")
ax.axhline(pf.ACF_MIN, color="#C44E52", ls="--", lw=1, label=f"ACF_MIN = {pf.ACF_MIN}")
ax.set_ylabel("best ACF peak")
ax.set_xlabel("seconds into the measurement window")
ax.set_ylim(-1.05, 1)
ax.legend(frameon=False, loc="lower right")
save(fig, "rq1_example.png")
N["rq1_example_first"] = int(first)

# ACF rule illustration: false period (knee_step) vs real period (knee_periodic)
def acf_curve(d, upto):
    tt = pd.read_csv(os.path.join(d, "timeline.csv"), usecols=["elapsed_s", "rps_frontend"]).dropna()
    f = pf.SeasonalNaive()
    for e, v in zip(tt.elapsed_s, tt.rps_frontend):
        if e <= upto:
            f.observe(e, v)
    b = f.bins()
    lags = list(range(1, len(b) // 2 + 1))
    return [l * pf.BIN_S for l in lags], [pf.acf(b, l) for l in lags], f
step_run = sorted(d for s, m, r, d in runs() if s == "knee_step" and m == "cpu")[0]
fig, axes = plt.subplots(1, 2, figsize=(13, 4.2), sharey=True)
for ax, d, upto, name in ((axes[0], step_run, 720, "knee_step (nothing repeats), history 720 s"),
                          (axes[1], ex, 780, "knee_periodic (6-min cycle), history 780 s")):
    L, R, f = acf_curve(d, upto)
    ax.plot(L, R, color="#4C72B0")
    ax.axhline(pf.ACF_MIN, color="#C44E52", ls="--", lw=1)
    ax.axvspan(0, pf.MIN_LAG_S, color="#8C8C8C", alpha=0.15)
    old = max((l for l in L if pf.MIN_LAG_S <= l), key=lambda l: R[L.index(l)])
    ax.scatter([old], [R[L.index(old)]], color="#8C8C8C", s=50, zorder=3, label=f"old rule: highest ACF -> {old} s")
    new, best = pf.detect_period(f.bins(), acf_min=-1)
    if new:
        ax.scatter([new], [best], color="#C44E52", s=60, marker="*", zorder=4,
                   label=f"new rule: highest LOCAL peak -> {new} s (ACF {best:.2f})")
    else:
        ax.plot([], [], " ", label="new rule: no local peak -> no period (persistence)")
    ax.set_title(name)
    ax.set_xlabel("lag (s)")
    ax.legend(frameon=False, fontsize=9, loc="lower left")
axes[0].set_ylabel("autocorrelation of frontend RPS")
save(fig, "rq1_acf_rule.png")

# =============================================================================================
# 4. Calibration figure
# =============================================================================================
cfg = json.load(open(os.path.join(HERE, "..", "models", "patternscaler", "thresholds.json")))
N["calib"] = {"theta": cfg["THROTTLE_HOT"], "capacity": cfg["CAPACITY_RPS_PER_POD"],
              "table": cfg["calibration_table"]}
dfw = per_service_windows()
dfw = dfw[~dfw.run.str.contains("patternscaler")]   # calibration used the 117 campaign runs
fig, axes = plt.subplots(1, 3, figsize=(14, 4.2))
for ax, s in zip(axes, ["frontend", "recommendationservice", "currencyservice"]):
    sub = dfw[dfw.svc == s].dropna(subset=["rps_per_pod", "throttle"])
    ax.scatter(sub.rps_per_pod, sub.throttle, s=6, alpha=0.35, color="#4C72B0")
    ax.axhline(cfg["THROTTLE_HOT"], color="#C44E52", ls="--", lw=1, label=f"θ = {cfg['THROTTLE_HOT']}")
    c = cfg["CAPACITY_RPS_PER_POD"][s]
    ax.axvline(c, color="black", lw=1.2, label=f"capacity = {c:g} req/s per pod")
    ax.set_title(s)
    ax.set_xlabel("req/s per pod (1-min window)")
    ax.legend(frameon=False, fontsize=9, loc="lower right")
axes[0].set_ylabel("CFS throttle ratio")
fig.suptitle("Calibration: the per-pod load at which each service starts to throttle (all 117 runs)", fontsize=12)
save(fig, "calib_capacity.png")

# =============================================================================================
# 5. Live run
# =============================================================================================
live = sorted(glob.glob(os.path.join(RES, "boutique-knee_periodic-patternscaler-*")))[-1]
score = pd.read_csv(os.path.join(HERE, "out", "patternscaler_r1_vs_knee_periodic.csv")).drop_duplicates("run")
N["live_run"] = os.path.basename(live)
N["live_scores"] = score.round(3).to_dict(orient="records")
by = score.groupby("mode").agg(n=("run", "count"), viol=("viol_total", "median"), vmin=("viol_total", "min"),
                               vmax=("viol_total", "max"), pod_s=("pod_seconds", "median"),
                               c1=("viol_c1", "median"), c2=("viol_c2", "median"), c3=("viol_c3", "median"),
                               pre3=("pods_45s_before_peak3", "median")).sort_values("viol")
N["live_by_mode"] = by.round(3).reset_index().to_dict(orient="records")

# throughput CV and p95 per mode (main-RQ terms)
rows = []
for s, m, r, d in runs():
    if s != "knee_periodic":
        continue
    j = json.load(open(os.path.join(d, "summary.json")))
    w, _ = locust_windows(d)
    rows.append(dict(mode=m, cv=j["mean_client_cv_10s"], p95viol=float(w.requests[w.p95 > SLO].sum() / w.requests.sum())))
cvp = pd.DataFrame(rows).groupby("mode").agg(n=("cv", "size"), cv=("cv", "median"), p95viol=("p95viol", "median"))
N["live_cv_p95"] = cvp.round(3).reset_index().to_dict(orient="records")

# controller heartbeats: forecast kind, period and ACF as the controller saw them
hb = []
for line in open(os.path.join(live, "controller.log")):
    m = re.match(r"(\d+) front_rps=([\d.]+) forecast=([\d.]+) kind=(\w+) period=(\S+) acf=([-\d.]+) pods=(\d+)", line)
    if m:
        hb.append(dict(ts=int(m[1]), rps=float(m[2]), fc=float(m[3]), kind=m[4], period=m[5], acf=float(m[6]),
                       pods=int(m[7])))
hb = pd.DataFrame(hb)
env = dict(l.strip().split("=", 1) for l in open(os.path.join(live, "measurement-window.env")) if "=" in l)
t0 = int(env["MEASUREMENT_START_EPOCH"])
hb["el"] = hb.ts - t0
N["live_controller_start_before_s"] = int(t0 - hb.ts.min()) + 30   # first heartbeat is 30 s after start
seasonal = hb[hb.kind == "seasonal"]
N["live_period_first_el"] = int(seasonal.el.min()) if len(seasonal) else None
N["live_period_value"] = seasonal.period.iloc[0] if len(seasonal) else None
N["live_period_acf"] = float(seasonal.acf.iloc[0]) if len(seasonal) else None
N["live_measure_end_el"] = int(int(env["MEASUREMENT_END_EPOCH"]) - t0)

tl = pd.read_csv(os.path.join(live, "timeline.csv"))
cpu_runs = score[score["mode"] == "cpu"].sort_values("viol_total")
cpu_med = cpu_runs.iloc[len(cpu_runs) // 2].run            # median CPU HPA run by score
cpu_dir = [d for d in glob.glob(os.path.join(RES, "boutique-knee_periodic-cpu-*")) if d.endswith(cpu_med)][0]
tc = pd.read_csv(os.path.join(cpu_dir, "timeline.csv"))
N["live_cpu_median_run"] = os.path.basename(cpu_dir)
wl, _ = locust_windows(live)
wc, _ = locust_windows(cpu_dir)
fig, axes = plt.subplots(2, 1, figsize=(13, 6.2), sharex=True, gridspec_kw={"height_ratios": [1, 1.3]})
fig2, axes2 = plt.subplots(2, 1, figsize=(13, 6.2), sharex=True)
ax = axes[0]
ax.step(wl.index * 60, wl.p90, where="post", color=MODE_COLOR["patternscaler"], lw=1.8, label="patternscaler (ours)")
ax.step(wc.index * 60, wc.p90, where="post", color=MODE_COLOR["cpu"], lw=1.4, ls="--", label="CPU HPA (median run)")
ax.axhline(SLO, color="black", ls=":", lw=1)
ax.set_yscale("log")
ax.set_yticks([20, 50, 100, 200, 500])
ax.set_yticklabels(["20", "50", "100", "200 = SLO", "500"])
ax.minorticks_off()
ax.set_ylabel("client p90 (ms)\n1-min window")
ax.legend(frameon=False, loc="upper left", fontsize=9)
ax = axes[1]
ax.plot(tl.elapsed_s, tl.rps_frontend, color="black", lw=1, label="frontend RPS (Linkerd)")
ax.plot(hb.el, hb.fc, "o-", color=MODE_COLOR["patternscaler"], ms=3, lw=1, label="controller forecast (heartbeats)")
ax.set_ylabel("req/s")
ax2 = ax.twinx()
ax2.plot(hb.el, hb.acf, color="#4C72B0", lw=1, alpha=0.7)
ax2.axhline(pf.ACF_MIN, color="#4C72B0", ls="--", lw=0.8)
ax2.set_ylabel("ACF seen live", color="#4C72B0")
ax2.set_ylim(-1.05, 1)
ax2.grid(False)
ax.legend(frameon=False, loc="upper left", fontsize=9)
for ax, tt, name in ((axes2[0], tl, "patternscaler (ours)"), (axes2[1], tc, "CPU HPA (median run)")):
    for s, c in (("frontend", "#4C72B0"), ("recommendationservice", "#C44E52"), ("currencyservice", "#55A868"),
                 ("productcatalogservice", "#DD8452")):
        ax.plot(tt.elapsed_s, tt[f"replicas_{s}"], color=c, lw=1.4, label=s)
    ax.plot(tt.elapsed_s, tt[[f"replicas_{s}" for s in SVCS]].sum(axis=1) / 5, color="black", lw=1, ls=":",
            label="total pods / 5")
    ax.set_ylabel(f"ready replicas\n{name}")
    ax.set_ylim(0, 5.2)
    ax.legend(frameon=False, loc="upper left", fontsize=8, ncol=5)
for ax in list(axes) + list(axes2):
    for e in (180, 540, 900):
        ax.axvline(e, color="black", ls=":", lw=0.6)
axes[-1].set_xlabel("seconds into the measurement window (dotted = peaks reached; < 0 = settle and warm-up)")
axes2[-1].set_xlabel("seconds into the measurement window (dotted = peaks reached)")
axes[1].annotate("controller starts:\nhistory is ~0 req/s", xy=(hb.el.min(), 0), xytext=(hb.el.min() + 20, 70),
                 fontsize=9, arrowprops=dict(arrowstyle="->", lw=0.8))
fig.suptitle("Live run, knee_periodic, 2026-11-30 (n = 1): latency, load and forecast", fontsize=12)
fig.tight_layout()
save(fig, "live_run.png")
fig2.suptitle("Ready replicas: ours vs the median CPU HPA run (same scenario)", fontsize=12)
fig2.tight_layout()
save(fig2, "live_replicas.png")

# cost vs SLO, all knee_periodic runs
fig, ax = plt.subplots(figsize=(9, 5.2))
for m, g in score.groupby("mode"):
    ax.scatter(g.pod_seconds, g.viol_total, s=180 if m == "patternscaler" else 45,
               marker="*" if m == "patternscaler" else "o", color=MODE_COLOR.get(m, "grey"),
               edgecolor="black", lw=0.5, label=MODE_LABEL.get(m, m), zorder=3 if m == "patternscaler" else 2)
ax.set_xlabel("pod-seconds over the run (cost)")
ax.set_ylabel("SLO violation ratio (client p90 > 200 ms)")
ax.legend(frameon=False, fontsize=9, loc="upper right")
ax.set_title("knee_periodic: every run, cost vs SLO (lower-left is better)")
save(fig, "live_cost_slo.png")

# diagnosis: replay the live run's own RPS with and without pre-load history
lt = tl[["elapsed_s", "rps_frontend"]].dropna()
fig, ax = plt.subplots(figsize=(11, 4))
for pre, c, lab in ((0, "#C44E52", "replay from measurement start (as in the offline replay)"),
                    (150, "#8C8C8C", "replay with 150 s of idle history first (as the live controller)")):
    f = pf.SeasonalNaive()
    for k in range(pre):
        f.observe(k - pre, 0.2)
    xs, ys = [], []
    for e, v in zip(lt.elapsed_s, lt.rps_frontend):
        f.observe(e, v)
        if e % 5 == 0:
            lg, b = pf.detect_period(f.bins(), acf_min=-1)
            xs.append(e)
            ys.append(b)
    ax.plot(xs, ys, color=c, lw=1.5, label=lab)
    acc = [x for x, y in zip(xs, ys) if y >= pf.ACF_MIN]
    N[f"diag_first_accept_pre{pre}"] = int(acc[0]) if acc else None
ax.scatter(hb.el, hb.acf, color="black", s=12, zorder=3, label="ACF the controller logged live")
ax.axhline(pf.ACF_MIN, color="black", ls="--", lw=0.8)
for e in (180, 540, 900):
    ax.axvline(e, color="black", ls=":", lw=0.6)
ax.set_ylim(-1.05, 1)
ax.set_xlabel("seconds into the measurement window")
ax.set_ylabel("best ACF peak  (-1 = no peak yet)")
ax.legend(frameon=False, fontsize=9, loc="center left")
ax.set_title("Why the live forecaster never switched on: idle history before the load dilutes the ACF")
save(fig, "live_diagnosis.png")

# scaling actions in the live run (what the controller decided)
sa = pd.read_csv(os.path.join(live, "scale_actions.csv"))
sa["el"] = sa.ts - t0
ups = sa[(sa.applied > sa["from"])]
N["live_scaleups"] = {s: int(n) for s, n in ups.service.value_counts().items()}
N["live_refused"] = int(((sa.requested > sa.applied) & (sa.requested > sa["from"])).sum())
N["live_reasons"] = {k: int(v) for k, v in sa.reason.value_counts().items()}
N["live_max_replicas"] = {s: int(tl[f"replicas_{s}"].max()) for s in SVCS}
N["live_pods_max"] = int(tl[[f"replicas_{s}" for s in SVCS]].sum(axis=1).max())

json.dump(N, open(os.path.join(OUT, "numbers.json"), "w"), indent=1, default=str)
print("figures:", sorted(os.listdir(FIG)))
print(json.dumps({k: N[k] for k in ("lead", "rq1_first_period_median", "rq1_example_first", "live_period_first_el",
                                    "live_controller_start_before_s", "diag_first_accept_pre0",
                                    "diag_first_accept_pre150", "live_scaleups", "live_refused", "live_reasons",
                                    "live_pods_max", "live_cpu_median_run")}, indent=1, default=str))
