"""EDA of the bottleneck-scaling pilot runs + the autoscale-stability campaign.

Offline only: reads result directories, never the cluster.
  <venv with pandas+matplotlib>/python3 analysis/eda.py
Writes analysis/out/*.csv (tables) and analysis/figs/*.png (figures), prints a summary.

Sections
  A  closed-loop workload model  X = N*k / (Z + k*R)    (interactive response-time law)
  B  operational laws per service: visit ratio V, CPU demand D, utilisation of the limit
  C  CPU throttling vs mean utilisation (why averages hide saturation)
  D  availability: liveness-probe kills of recommendationservice across the campaign
  E  latency decomposition frontend vs downstream
  F  black_sale + CPU HPA: phase SLO violations (1-min windows), reaction lag, pods
"""
import glob
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.normpath(os.path.join(HERE, "../../autoscale-stability/results"))
OUT, FIG = os.path.join(HERE, "out"), os.path.join(HERE, "figs")
os.makedirs(OUT, exist_ok=True)
os.makedirs(FIG, exist_ok=True)
CAL = os.path.join(RES, "boutique-knee_calib-none-20261116T201457Z-r1")
BS = os.path.join(RES, "boutique-black_sale-cpu-20261116T210602Z-r1")

SVCS = ["frontend", "recommendationservice", "currencyservice", "productcatalogservice",
        "cartservice", "checkoutservice", "adservice", "shippingservice", "emailservice", "paymentservice"]
# release/kubernetes-manifests.yaml v0.10.7, container "server"
LIMIT = {s: 0.2 for s in SVCS} | {"adservice": 0.3, "cartservice": 0.3}
REQUEST = {s: 0.1 for s in SVCS} | {"adservice": 0.2, "cartservice": 0.2}
Z = 5.5           # mean think time, between(1, 10)
SLO = 200.0
SUMMARY = {}
plt.rcParams.update({"figure.dpi": 130, "font.size": 9, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True, "grid.alpha": 0.3})
C1, C2, C3, C4 = "#2a6fdb", "#e0663a", "#3aa76d", "#8e5cd9"


def env_of(d):
    e = {}
    for line in open(os.path.join(d, "scenario.env")):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            e[k] = v.strip('"')
    return e


def stages(d):
    e = env_of(d)
    trim = int(e.get("STAGE_TRIM_SECONDS", 30))
    t, out = 0, []
    for s in e["STAGES"].split():
        p = s.split(":")
        out.append((t, t + int(p[0]), int(p[1]), trim))
        t += int(p[0])
    return out


def interval_mean_rt(d):
    """Per-second mean response time from Locust's cumulative history (sum = avg*count)."""
    h = pd.read_csv(os.path.join(d, "locust_stats_history.csv"))
    h = h[h.Name == "Aggregated"].copy()
    h["sum"] = h["Total Average Response Time"] * h["Total Request Count"]
    h = h.drop_duplicates("Timestamp").set_index("Timestamp")
    return h[["sum", "Total Request Count", "User Count"]]


def stage_table(d):
    t = pd.read_csv(os.path.join(d, "timeline.csv"))
    h = interval_mean_rt(d)
    t0 = t.timestamp_epoch.iloc[0] - t.elapsed_s.iloc[0]
    rows = []
    for a, b, users, trim in stages(d):
        s = t[(t.elapsed_s >= a + trim) & (t.elapsed_s < b)]
        hh = h[(h.index >= t0 + a + trim) & (h.index < t0 + b)]
        n = hh["Total Request Count"].iloc[-1] - hh["Total Request Count"].iloc[0]
        rt = (hh["sum"].iloc[-1] - hh["sum"].iloc[0]) / n if n > 0 else np.nan
        r = dict(users=users, start=a, x_client=n / (hh.index[-1] - hh.index[0]), mean_rt_ms=rt,
                 p50=s.p50_latency_ms.median(), p95=s.p95_latency_ms.median(), n_s=len(s))
        for v in SVCS:
            for m in ("cpu", "rps", "p95", "throttle_ratio", "replicas"):
                c = f"{m}_{v}"
                if c in s:
                    r[c] = s[c].mean() if m in ("cpu", "rps") else s[c].median()
        rows.append(r)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- A closed loop
cal = stage_table(CAL)
valid = cal[cal.users < 1000].copy()        # 1000-user stage: recommendationservice kill loop
# requests per action k: fit k on the low-load stages, where R << Z and X = N k / Z
k_hat = float((valid.x_client * Z / valid.users).iloc[:2].mean())
valid["x_pred"] = valid.users * k_hat / (Z + k_hat * valid.mean_rt_ms / 1000)
valid["x_no_rt"] = valid.users * k_hat / Z
valid["err_pct"] = 100 * (valid.x_client / valid.x_pred - 1)
valid["fe_over_client"] = valid.rps_frontend / valid.x_client
SUMMARY["A"] = dict(k_requests_per_action=round(k_hat, 3),
                    max_abs_err_pct=round(float(valid.err_pct.abs().max()), 1),
                    frontend_server_over_client=round(float(valid.fe_over_client.median()), 3))
valid[["users", "x_client", "x_pred", "x_no_rt", "err_pct", "mean_rt_ms", "p50", "p95",
       "rps_frontend", "fe_over_client"]].round(3).to_csv(os.path.join(OUT, "A_closed_loop.csv"), index=False)

fig, ax = plt.subplots(1, 2, figsize=(8.6, 3.2))
ax[0].plot(valid.users, valid.x_no_rt, "--", c="grey", label="no queueing (R = 0)")
ax[0].plot(valid.users, valid.x_pred, "-", c=C1, label=r"model $Nk/(Z+kR)$")
ax[0].plot(valid.users, valid.x_client, "o", c=C2, label="measured (Locust)")
ax[0].set(xlabel="concurrent users N", ylabel="client throughput (req/s)", title="Throughput: closed-loop law")
ax[0].legend(frameon=False)
ax[1].plot(valid.users, valid.p50, "o-", c=C1, label="p50")
ax[1].plot(valid.users, valid.p95, "s-", c=C2, label="p95")
ax[1].plot(valid.users, valid.mean_rt_ms, "^-", c=C3, label="mean")
ax[1].axhline(SLO, c="k", lw=0.8, ls=":")
ax[1].text(105, SLO * 1.08, "SLO 200 ms", fontsize=8)
ax[1].set(xlabel="concurrent users N", ylabel="response time (ms)", yscale="log", title="Latency (mode none)")
ax[1].legend(frameon=False)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "A_closed_loop.png"))

# ---------------------------------------------------------------- B operational laws
rows = []
for _, r in valid.iterrows():
    for v in SVCS:
        x, u = r.get(f"rps_{v}"), r.get(f"cpu_{v}")
        if x and x > 0.5:
            rows.append(dict(users=r.users, svc=v, X=x, V=x / r.rps_frontend, cpu=u, D_ms=1000 * u / x,
                             U_limit=u / LIMIT[v], throttle=r.get(f"throttle_ratio_{v}")))
ol = pd.DataFrame(rows)
ol.round(4).to_csv(os.path.join(OUT, "B_operational.csv"), index=False)
low = ol[ol.users <= 200].groupby("svc").agg(V=("V", "mean"), D_ms=("D_ms", "mean"))
low["VD_ms"] = low.V * low.D_ms
low["limit"] = [LIMIT[s] for s in low.index]
# frontend arrival rate at which each service's mean CPU would hit its limit (one replica)
low["X_fe_sat"] = low.limit / (low.VD_ms / 1000)
fe_per_user = float((valid.rps_frontend / valid.users).iloc[:2].mean())
low["N_sat_users"] = low.X_fe_sat / fe_per_user
low = low.sort_values("N_sat_users")
low.round(3).to_csv(os.path.join(OUT, "B_bottleneck_ranking.csv"))
SUMMARY["B"] = dict(frontend_req_per_user_s=round(fe_per_user, 4),
                    ranking=low[["V", "D_ms", "N_sat_users"]].round(2).head(5).to_dict("index"))

fig, ax = plt.subplots(1, 2, figsize=(8.6, 3.2))
for v, c in zip(["frontend", "recommendationservice", "currencyservice", "productcatalogservice"], [C1, C2, C3, C4]):
    s = ol[ol.svc == v]
    ax[0].plot(s.users, s.D_ms, "o-", c=c, label=v.replace("service", ""))
    ax[1].plot(s.users, s.U_limit, "o-", c=c, label=v.replace("service", ""))
ax[0].set(xlabel="users", ylabel="CPU ms per request", title="Service demand D = U / X")
ax[1].axhline(1, c="k", lw=0.8, ls=":")
ax[1].set(xlabel="users", ylabel="mean CPU / limit", title="Utilisation of the CPU limit (1 replica)")
ax[0].legend(frameon=False, fontsize=8)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "B_demand_utilisation.png"))

# ---------------------------------------------------------------- C throttling vs mean utilisation
pts = []
for d in sorted(glob.glob(os.path.join(RES, "boutique-*"))):
    p = os.path.join(d, "timeline.csv")
    if not os.path.exists(p):
        continue
    t = pd.read_csv(p)
    if "throttle_ratio_frontend" not in t:
        continue
    mode = os.path.basename(d).split("-")[2]
    t = t[t.users > 0]
    for v in ("frontend", "recommendationservice", "currencyservice"):
        rep = t.get(f"replicas_{v}")
        if rep is None:
            continue
        ok = (rep > 0) & t[f"cpu_{v}"].notna() & t[f"throttle_ratio_{v}"].notna()
        s = t[ok]
        u = s[f"cpu_{v}"] / (s[f"replicas_{v}"] * LIMIT[v])  # per-pod mean CPU / limit
        pts.append(pd.DataFrame(dict(svc=v, mode=mode, u=u.values, thr=s[f"throttle_ratio_{v}"].values)))
th = pd.concat(pts)
th["u_bin"] = pd.cut(th.u, np.arange(0, 1.15, 0.1))
curve = th.groupby(["svc", "u_bin"], observed=True).thr.agg(["median", "count"]).reset_index()
curve.to_csv(os.path.join(OUT, "C_throttle_curve.csv"), index=False)
onset = {}
for v in th.svc.unique():
    c = curve[(curve.svc == v) & (curve["count"] >= 30) & (curve["median"] >= 0.1)]
    onset[v] = str(c.u_bin.iloc[0]) if len(c) else None
SUMMARY["C"] = dict(n_points=int(len(th)), u_bin_where_median_throttle_ge_0_1=onset)

fig, ax = plt.subplots(figsize=(4.6, 3.2))
for v, c in zip(["frontend", "recommendationservice", "currencyservice"], [C1, C2, C3]):
    s = curve[(curve.svc == v) & (curve["count"] >= 30)]
    mid = [i.mid for i in s.u_bin]
    ax.plot(mid, s["median"], "o-", c=c, label=v.replace("service", ""))
ax.axvline(0.5, c="grey", ls="--", lw=0.8)
ax.text(0.51, 0.9, "HPA target\n(50% of request\n= 25% of limit)", fontsize=7, va="top")
ax.axvline(0.25, c="grey", ls=":", lw=0.8)
ax.set(xlabel="mean CPU per pod / limit (1-s samples)", ylabel="CFS throttled-period share",
       title="Throttling starts far below the limit", xlim=(0, 1.1), ylim=(0, 1.02))
ax.legend(frameon=False, fontsize=8)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "C_throttle_vs_util.png"))

# ---------------------------------------------------------------- D availability across campaign
rows = []
for d in sorted(glob.glob(os.path.join(RES, "boutique-*"))):
    p = os.path.join(d, "timeline.csv")
    if not os.path.exists(p):
        continue
    t = pd.read_csv(p)
    if "replicas_recommendationservice" not in t:
        continue
    name = os.path.basename(d)
    prof, mode = name.split("-")[1], name.split("-")[2]
    on = t[t.users > 0]
    r = dict(run=name, profile=prof, mode=mode, max_users=int(t.users.max()),
             rec_zero_share=float((on.replicas_recommendationservice == 0).mean()),
             fe_zero_share=float((on.replicas_frontend == 0).mean()) if "replicas_frontend" in on else np.nan)
    if "restarts_recommendationservice" in t:
        r["rec_restarts"] = float(t.restarts_recommendationservice.ffill().diff().clip(lower=0).sum())
    rows.append(r)
av = pd.DataFrame(rows)
av.to_csv(os.path.join(OUT, "D_availability_runs.csv"), index=False)
avg = av.groupby("mode").agg(runs=("run", "size"), rec_zero_mean=("rec_zero_share", "mean"),
                             rec_zero_max=("rec_zero_share", "max"), fe_zero_mean=("fe_zero_share", "mean"),
                             runs_any_outage=("rec_zero_share", lambda s: int((s > 0).sum())))
avg.round(3).to_csv(os.path.join(OUT, "D_availability_by_mode.csv"))
SUMMARY["D"] = avg.round(3).to_dict("index")

# availability vs users, all runs pooled (1-s samples)
pool = []
for d in sorted(glob.glob(os.path.join(RES, "boutique-*"))):
    p = os.path.join(d, "timeline.csv")
    if os.path.exists(p):
        t = pd.read_csv(p, usecols=lambda c: c in ("users", "replicas_recommendationservice"))
        if "replicas_recommendationservice" in t:
            t["mode"] = os.path.basename(d).split("-")[2]
            pool.append(t[t.users > 0])
pool = pd.concat(pool)
pool["ubin"] = pd.cut(pool.users, [0, 200, 400, 600, 800, 1000, 1500, 3000, 6000])
zb = pool.assign(zero=pool.replicas_recommendationservice == 0).groupby(["mode", "ubin"], observed=True).zero.agg(["mean", "count"]).reset_index()
zb.to_csv(os.path.join(OUT, "D_zero_ready_by_users.csv"), index=False)
fig, ax = plt.subplots(figsize=(4.6, 3.2))
for m, c in zip(["none", "memory", "cpu", "fixed10"], [C2, C4, C1, C3]):
    s = zb[(zb["mode"] == m) & (zb["count"] >= 60)]
    ax.plot(range(len(s)), s["mean"], "o-", c=c, label=m)
    ax.set_xticks(range(len(s)), [f"{int(i.left)}-{int(i.right)}" for i in s.ubin], rotation=35, fontsize=7)
ax.set(xlabel="concurrent users", ylabel="share of seconds with 0 ready pods",
       title="recommendationservice unavailable")
ax.legend(frameon=False, fontsize=8)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "D_rec_unavailable.png"))

# ---------------------------------------------------------------- E latency decomposition
dec = valid[["users", "p95"] + [f"p95_{v}" for v in SVCS if f"p95_{v}" in valid]].copy()
dec.round(1).to_csv(os.path.join(OUT, "E_p95_by_service.csv"), index=False)
fig, ax = plt.subplots(figsize=(4.6, 3.2))
for v, c in zip(["frontend", "recommendationservice", "checkoutservice", "cartservice", "currencyservice"],
                [C1, C2, C4, C3, "grey"]):
    ax.plot(dec.users, dec[f"p95_{v}"].clip(lower=0.5), "o-", c=c, label=v.replace("service", ""))
ax.axhline(SLO, c="k", lw=0.8, ls=":")
ax.set(yscale="log", xlabel="users (mode none)", ylabel="server-side p95 (ms)", title="Where the latency builds up")
ax.legend(frameon=False, fontsize=8)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "E_p95_by_service.png"))

# ---------------------------------------------------------------- F black sale + CPU HPA
b = pd.read_csv(os.path.join(BS, "timeline.csv"))
hb = interval_mean_rt(BS)
t0 = b.timestamp_epoch.iloc[0] - b.elapsed_s.iloc[0]
# 1-min windows: p95 of per-second p95 is not a true p95; use the median per window of
# the per-second p95 and the window mean response time from cumulative Locust counters
b["win"] = (b.elapsed_s // 60).astype(int)
w = b.groupby("win").agg(users=("users", "mean"), p95_med=("p95_latency_ms", "median"),
                         rps=("achieved_rps", "mean"), pods=("TOTAL_READY_PODS", "mean")).reset_index()
mrt = []
for wi in w.win:
    hh = hb[(hb.index >= t0 + wi * 60) & (hb.index < t0 + wi * 60 + 60)]
    n = hh["Total Request Count"].iloc[-1] - hh["Total Request Count"].iloc[0] if len(hh) > 1 else 0
    mrt.append((hh["sum"].iloc[-1] - hh["sum"].iloc[0]) / n if n else np.nan)
w["mean_rt"] = mrt
phases = [(0, 480, "normal+presale"), (480, 690, "doors+peak"), (690, 1020, "decay+2nd wave"), (1020, 1260, "aftermath")]
w["phase"] = pd.cut(w.win * 60, [p[0] for p in phases] + [1260], right=False, labels=[p[2] for p in phases])
ph = w.groupby("phase", observed=True).agg(windows=("win", "size"), viol_1min=("p95_med", lambda s: float((s > SLO).mean())),
                                           p95_med=("p95_med", "median"), pods=("pods", "mean")).reset_index()
persec = []
for a, z, name in phases:
    s = b[(b.elapsed_s >= a) & (b.elapsed_s < z)]
    persec.append(float((s.p95_latency_ms > SLO).mean()))
ph["viol_per_second"] = persec
ph.round(3).to_csv(os.path.join(OUT, "F_black_sale_phases.csv"), index=False)
w.round(2).to_csv(os.path.join(OUT, "F_black_sale_windows.csv"), index=False)

# reaction lag: first time each service reaches its max replica count after the doors open
lag = {}
for v in SVCS:
    c = f"replicas_{v}"
    if c in b:
        s = b[b.elapsed_s >= 480]
        mx = s[c].max()
        if mx > b[b.elapsed_s < 480][c].max():
            lag[v] = dict(before=int(b[b.elapsed_s < 480][c].max()), max=int(mx),
                          reached_at_s=int(s[s[c] == mx].elapsed_s.iloc[0]), lag_s=int(s[s[c] == mx].elapsed_s.iloc[0] - 480))
# decompose lag: HPA decision (hpa-events.csv) vs replica Ready (timeline, kube-state-metrics)
ev = pd.read_csv(os.path.join(BS, "hpa-events.csv")).drop_duplicates(["epoch", "hpa", "new_size"])
ev["t"] = ev.epoch - t0
dec_rows = []
for _, e in ev[(ev.t >= 300) & (ev.t <= 700)].sort_values("t").iterrows():
    c = f"replicas_{e.hpa}"
    if c not in b:
        continue
    later = b[(b.elapsed_s >= e.t) & (b[c] >= e.new_size)]
    ready = int(later.elapsed_s.iloc[0]) if len(later) else None
    dec_rows.append(dict(svc=e.hpa, new_size=int(e.new_size), decided_s=int(e.t),
                         ready_s=ready, startup_s=(ready - int(e.t)) if ready is not None else None))
lagdec = pd.DataFrame(dec_rows)
lagdec.to_csv(os.path.join(OUT, "F_hpa_decision_vs_ready.csv"), index=False)
SUMMARY["F_lag_decomposition"] = lagdec.to_dict("records")
# calibration counterfactual: mode none p95 at the peak user count, interpolated in log space
peak_users = int(b.users.max())
cp = valid[["users", "p95"]].sort_values("users")
none_p95_peak = float(np.exp(np.interp(peak_users, cp.users, np.log(cp.p95))))
peak = b[(b.elapsed_s >= 600) & (b.elapsed_s < 690)]
SUMMARY["F"] = dict(phases=ph.round(3).to_dict("records"), lag=lag, peak_users=peak_users,
                    none_p95_at_peak_interp_ms=round(none_p95_peak), cpu_p95_steady_peak_ms=float(peak.p95_latency_ms.median()),
                    replica_seconds=float(b.TOTAL_READY_PODS.sum()), max_pods=float(b.TOTAL_READY_PODS.max()),
                    rec_restarts=float(b.restarts_recommendationservice.diff().clip(lower=0).sum()))

fig, ax = plt.subplots(3, 1, figsize=(8.6, 6.4), sharex=True, gridspec_kw=dict(height_ratios=[1, 1.3, 1.3]))
ax[0].plot(b.elapsed_s, b.users, c="k", lw=1)
ax[0].set(ylabel="users")
ax[1].plot(b.elapsed_s, b.p95_latency_ms.rolling(15, center=True).median(), c=C2, lw=1, label="p95 (15-s rolling median)")
ax[1].step(w.win * 60 + 30, w.p95_med, where="mid", c="k", lw=0.8, label="1-min window")
ax[1].axhline(SLO, c="k", ls=":", lw=0.8)
ax[1].set(ylabel="p95 (ms)", yscale="log")
ax[1].legend(frameon=False, fontsize=8, loc="upper right")
for v, c in zip(["frontend", "currencyservice", "recommendationservice", "productcatalogservice", "cartservice"],
                [C1, C3, C2, C4, "grey"]):
    ax[2].step(b.elapsed_s, b[f"replicas_{v}"], where="post", c=c, lw=1.2, label=v.replace("service", ""))
ax[2].set(ylabel="ready replicas", xlabel="measurement time (s)")
ax[2].legend(frameon=False, fontsize=7, ncol=5, loc="upper left")
for a_ in ax:
    for x0, _, name in phases[1:]:
        a_.axvline(x0, c="grey", lw=0.6, ls="--")
for x0, _, name in phases:
    ax[0].text(x0 + 8, ax[0].get_ylim()[1] * 0.85, name, fontsize=7)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "F_black_sale_cpu.png"))

# HPA input signal vs throttling, black sale, for the two services that matter
fig, ax = plt.subplots(1, 2, figsize=(8.6, 3.0), sharey=True)
for a_, v in zip(ax, ["frontend", "recommendationservice"]):
    util_req = b[f"cpu_{v}"] / (b[f"replicas_{v}"].replace(0, np.nan) * REQUEST[v])
    a_.plot(b.elapsed_s, util_req.rolling(30).mean(), c=C1, lw=1, label="HPA signal: CPU / request (30-s mean)")
    a_.plot(b.elapsed_s, b[f"throttle_ratio_{v}"], c=C2, lw=1, label="throttled-period share")
    a_.axhline(0.5, c=C1, ls=":", lw=0.8)
    a_.set(title=v, xlabel="measurement time (s)")
ax[0].legend(frameon=False, fontsize=7)
fig.tight_layout()
fig.savefig(os.path.join(FIG, "F_hpa_signal.png"))

with open(os.path.join(OUT, "summary.json"), "w") as f:
    json.dump(SUMMARY, f, indent=1, default=str)
print(json.dumps(SUMMARY, indent=1, default=str))
