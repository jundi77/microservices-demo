"""p95 heatmaps and autoscaler decision-vs-actual plots for any result directory.

  <venv>/python3 analysis/viz_autoscale.py <result_dir> [<result_dir> ...]

Per run, writes analysis/figs/<tag>_heatmap.png, <tag>_scaling.png (if an autoscaler ran)
and analysis/out/<tag>_actuation_gap.csv. Mode-agnostic: the decision layer comes from
hpa-events.csv / hpa_desired_by_hpa (HPA, KEDA's HPA) or from the controller action log
scale_actions.csv (PBScaler, DeepScaler wrappers) when present.
"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.colors as mcolors  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIG, OUT = os.path.join(HERE, "figs"), os.path.join(HERE, "out")
# call-graph order: entry, then frontend's direct callees, then the checkout chain
ORDER = ["frontend", "recommendationservice", "productcatalogservice", "currencyservice", "cartservice",
         "adservice", "shippingservice", "checkoutservice", "paymentservice", "emailservice"]
REQUEST = {s: 0.1 for s in ORDER} | {"adservice": 0.2, "cartservice": 0.2}
SLO = 200.0
BIN = 10  # s
plt.rcParams.update({"figure.dpi": 130, "font.size": 8.5, "axes.spines.top": False, "axes.spines.right": False})


def short(s):
    return s.replace("service", "")


def scaler_label(d):
    """Which autoscaler ran, with its EFFECTIVE settings. Never from the copied
    experiment.env: it is the config file, not what was applied (black_sale-cpu r1 says
    HPA_MAX=10 / 6 services, the live HPAs were max 4 on 10 services)."""
    import json
    import re
    meta = json.load(open(os.path.join(d, "metadata.json")))
    mode = meta.get("autoscale_mode", "?")
    run = os.path.basename(d)
    hp = os.path.join(d, "hpa.yaml")
    # pod budget: ResourceQuota saved by run-bottleneck.sh (pods incl. QUOTA_EXTRA_PODS)
    budget = "no pod budget"
    rq = os.path.join(d, "resourcequota.yaml")
    if os.path.exists(rq):
        m = re.search(r"hard:\s*\n\s*pods: \"?(\d+)", open(rq).read())
        eff = os.path.join(d, "effective.env")
        g = re.search(r'^GLOBAL_MAX_PODS="?(\d+)', open(eff).read(), re.M) if os.path.exists(eff) else None
        if m:
            budget = f"pod budget {g.group(1) if g else '?'} scalable pods (quota {m.group(1)})"
    so = os.path.join(d, "scaledobjects.yaml")
    if mode in ("keda-latency", "keda-slo") and os.path.exists(so):
        y = open(so).read()
        def u(p):
            v = sorted(set(re.findall(p, y)))
            return "/".join(v) if v else "?"
        return (f"Autoscaler: KEDA {u(r'keda.sh/version: (\S+)')}, Prometheus trigger per-service p90, "
                f"threshold {u(r'threshold: \"?(\d+)')} ms (metricType Value), replicas "
                f"{u(r'minReplicaCount: (\d+)')}-{u(r'maxReplicaCount: (\d+)')}, polling "
                f"{u(r'pollingInterval: (\d+)')} s, {len(re.findall(r'kind: ScaledObject', y))} services, {budget}", run)
    if mode in ("cpu", "memory") and os.path.exists(hp):
        y = open(hp).read()
        names = sorted(set(re.findall(r"^  name: (\S+)", y, re.M)))
        names = names or sorted(set(re.findall(r"^\s{4}name: (\S+)$", y, re.M)))
        def uniq(pat):
            v = sorted(set(re.findall(pat, y, re.S) if "(.*?)" in pat else re.findall(pat, y)))
            v = [x[-1] if isinstance(x, tuple) else x for x in v]
            return "/".join(v) if v else "?"
        mins, maxs = uniq(r"minReplicas: (\d+)"), uniq(r"maxReplicas: (\d+)")
        target = uniq(r"target:\s*\n\s*averageUtilization: (\d+)")
        down = uniq(r"scaleDown:(.*?)stabilizationWindowSeconds: (\d+)")
        up = uniq(r"scaleUp:(.*?)stabilizationWindowSeconds: (\d+)")
        n = len(re.findall(r"maxReplicas:", y))
        kind = {"cpu": "Kubernetes HPA, CPU", "memory": "Kubernetes HPA, memory"}[mode]
        return (f"Autoscaler: {kind} (ContainerResource 'server'), target {target}% of request, "
                f"replicas {mins}-{maxs}, stabilisation up {up} s / down {down} s, {n} services, {budget}", run)
    if os.path.exists(os.path.join(d, "scale_actions.csv")):
        a = pd.read_csv(os.path.join(d, "scale_actions.csv"))
        eff = open(os.path.join(d, "effective.env")).read() if os.path.exists(os.path.join(d, "effective.env")) else ""
        def e(k):
            m = re.search(rf'^{k}="?([^"\n]*)', eff, re.M)
            return m.group(1) if m else "?"
        names = {"PBScaler": "PBScaler (TopoRank + GA, WHU-AISE @83820c5)", "PBScalerFixCap": "PBScaler, max-1 root filter fixed (dev. 3)", "SHOWAR": "SHOWAR (PBScaler repo)",
                 "MicroScaler": "MicroScaler (PBScaler repo)", "MicroScalerFixed": "MicroScaler, BO crash fixed (PBScaler repo + dev. 1)", "MicroScalerFixScore": "MicroScaler, BO crash + score fixed (PBScaler repo + dev. 1-2)", "random": "random (PBScaler repo)"}
        ctl = str(a.controller.iloc[0])
        extra = f", SLO {e('SLO_MS')} ms" if ctl.startswith("PBScaler") else ""
        if ctl.lower().startswith("deep"):
            extra = f", step {e('DEEPSCALER_STEP_S')} s"
        return (f"Autoscaler: {names.get(ctl, ctl)}{extra}, replicas {e('MIN_REPLICAS')}-{e('MAX_REPLICAS')}, "
                f"{len(e('SCALE_TARGETS').split())} services, {budget}", run)
    if mode == "alloc":
        eff = open(os.path.join(d, "effective.env")).read()
        m = re.search(r'^ALLOC_REPLICAS="([^"]*)', eff, re.M)
        return (f"No autoscaler: static operational-law placement ({m.group(1) if m else '?'}), {budget}", run)
    if mode == "none":
        return "Autoscaler: none (1 replica per service, no HPA)", run
    return f"Autoscaler: {mode}", run


def series(d, name, label):
    p = os.path.join(d, "metrics", f"{name}.csv")
    if not os.path.exists(p):
        return None
    m = pd.read_csv(p)
    m["svc"] = m.series.str.split("=").str[1].str.replace(r"^keda-", "", regex=True)  # KEDA's HPA names
    return m.pivot_table(index="timestamp_epoch", columns="svc", values="value", aggfunc="last")


def phases(d):
    e = {}
    for line in open(os.path.join(d, "scenario.env")):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            e[k] = v.strip('"')
    if "SALE_PHASES" in e and len(e["SALE_PHASES"].split()) > 1:
        return [(int(x.split(":")[0]), x.split(":")[1]) for x in e["SALE_PHASES"].split()]
    t, out = 0, []
    for s in e["STAGES"].split():
        p = s.split(":")
        out.append((t, f"{p[1]}u"))
        t += int(p[0])
    return out


def heatmap(d, tag, t, t0):
    p95 = series(d, "p95_by_app", "app")
    p95.index = p95.index - t0
    p95 = p95[[s for s in ORDER if s in p95]]
    b = (p95.index // BIN).astype(int)
    grid = p95.groupby(b).median().T
    client = t.groupby((t.elapsed_s // BIN).astype(int)).p95_latency_ms.median()
    users = t.groupby((t.elapsed_s // BIN).astype(int)).users.mean()
    grid = grid.reindex(columns=client.index)

    fig = plt.figure(figsize=(9, 5.2))
    gs = fig.add_gridspec(3, 2, height_ratios=[0.8, 0.45, 4.2], width_ratios=[60, 1], hspace=0.08, wspace=0.02)
    ax_u, ax_c, ax_h, cax = fig.add_subplot(gs[0, 0]), fig.add_subplot(gs[1, 0]), fig.add_subplot(gs[2, 0]), fig.add_subplot(gs[2, 1])
    x = grid.columns.values * BIN
    ext = [x[0], x[-1] + BIN]
    ax_u.fill_between(x, users.values, step="post", color="#9aa3b3", lw=0)
    ax_u.set(ylabel="users", xlim=ext, xticks=[])
    for t_, name in phases(d):
        ax_u.axvline(t_, c="k", lw=0.5, ls="--")
        ax_u.text(t_ + 6, users.max() * 0.92, name, fontsize=7, va="top")
    norm = mcolors.LogNorm(vmin=1, vmax=5000)
    cmap = plt.get_cmap("magma_r")
    ax_c.imshow(np.atleast_2d(client.values), aspect="auto", cmap=cmap, norm=norm, extent=[*ext, 0, 1], interpolation="nearest")
    ax_c.set(yticks=[0.5], yticklabels=["client p95"], xticks=[], xlim=ext)
    im = ax_h.imshow(grid.values, aspect="auto", cmap=cmap, norm=norm, interpolation="nearest",
                     extent=[*ext, len(grid), 0])
    ax_h.set_yticks(np.arange(len(grid)) + 0.5, [short(s) for s in grid.index])
    ax_h.set(xlabel="measurement time (s)", xlim=ext)
    # outline cells above the SLO
    over = grid.values > SLO
    ys, xs = np.nonzero(over)
    for yy, xx in zip(ys, xs):
        ax_h.add_patch(plt.Rectangle((x[xx], yy), BIN, 1, fill=False, ec="#2a6fdb", lw=0.6))
    cb = fig.colorbar(im, cax=cax)
    cb.set_label("p95 (ms, log)")
    cb.ax.axhline(SLO, c="#2a6fdb", lw=1.2)
    lab, run = scaler_label(d)
    fig.suptitle(f"Server-side p95 per service, {BIN}-s bins; blue outline = above {SLO:.0f} ms\n{lab}\nrun {run}",
                 fontsize=9, y=1.04)
    fig.savefig(os.path.join(FIG, f"{tag}_heatmap.png"), bbox_inches="tight")
    plt.close(fig)


def scaling(d, tag, t, t0):
    ready = series(d, "replicas_by_deploy", "deployment")
    desired = series(d, "hpa_desired_by_hpa", "horizontalpodautoscaler")
    if desired is not None and desired.dropna(how="all").empty:
        desired = None  # file exists but no HPA ran (controller modes)
    ev_p = os.path.join(d, "hpa-events.csv")
    act_p = os.path.join(d, "scale_actions.csv")
    events = None
    if os.path.exists(act_p):  # PBScaler / DeepScaler wrappers
        a = pd.read_csv(act_p)
        events = pd.DataFrame(dict(t=a.ts - t0, svc=a.service, new=a.applied, old=a["from"]))
        events = events[events.new != events.old]
    elif os.path.exists(ev_p):
        e = pd.read_csv(ev_p).drop_duplicates(["epoch", "hpa", "new_size"])
        events = pd.DataFrame(dict(t=e.epoch - t0, svc=e.hpa.str.replace(r"^keda-", "", regex=True), new=e.new_size))
    if ready is None or (desired is None and events is None):
        return None
    ready.index -= t0
    if desired is not None:
        desired.index -= t0
    svcs = [s for s in ORDER if s in ready and ready[s].max() > ready[s].min()]
    if not svcs:
        return None
    fig, axes = plt.subplots(len(svcs), 1, figsize=(9, 1.45 * len(svcs) + 0.6), sharex=True)
    axes = np.atleast_1d(axes)
    gap_rows = []
    for ax, s in zip(axes, svcs):
        r = ready[s].dropna()
        ax.step(r.index, r.values, where="post", c="#1b2230", lw=1.6, label="ready replicas")
        if desired is not None and s in desired:
            de = desired[s].dropna().reindex(r.index, method="ffill")
            ax.step(de.index, de.values, where="post", c="#e0663a", lw=1.1, ls="--", label="desired (HPA)")
            under = (de > r)
            ax.fill_between(r.index, r.values, de.values, where=under, step="post", color="#e0663a", alpha=0.22, lw=0,
                            label="actuation gap")
            over = (de < r)
            ax.fill_between(r.index, de.values, r.values, where=over, step="post", color="#2a6fdb", alpha=0.15, lw=0,
                            label="scale-in pending")
            dt = np.diff(np.r_[r.index.values, r.index.values[-1] + 1])
            gap_rows.append(dict(svc=s, under_pod_s=float(((de - r).clip(lower=0) * dt).sum()),
                                 over_pod_s=float(((r - de).clip(lower=0) * dt).sum()),
                                 pod_s=float((r * dt).sum()), max_ready=float(r.max())))
        if events is not None:
            ev = events[events.svc == s]
            up = ev[ev.new > ev.new.shift(1, fill_value=0) * 0 + r.reindex(ev.t, method="ffill").fillna(1).values]
            dn = ev.drop(up.index)
            ax.scatter(up.t, up.new, marker="^", s=34, c="#e0663a", zorder=5, label="scale-up decision")
            ax.scatter(dn.t, dn.new, marker="v", s=34, c="#2a6fdb", zorder=5, label="scale-down decision")
        # secondary: HPA input signal, utilisation of request per ready pod
        if f"cpu_{s}" in t and f"replicas_{s}" in t:
            ax2 = ax.twinx()
            u = (t[f"cpu_{s}"] / (t[f"replicas_{s}"].replace(0, np.nan) * REQUEST[s])).rolling(30, min_periods=5).mean()
            ax2.plot(t.elapsed_s, u, c="#3aa76d", lw=0.8, alpha=0.9)
            if desired is not None:  # CPU HPA target; other scalers do not use this signal
                ax2.axhline(0.5, c="#3aa76d", lw=0.6, ls=":")
            ax2.set_ylim(0, max(1.6, float(u.max()) * 1.05))
            ax2.tick_params(axis="y", colors="#3aa76d", labelsize=7)
            ax2.spines["right"].set_visible(True)
            ax2.spines["right"].set_color("#3aa76d")
        ax.set_ylim(0.5, max(4.5, float(r.max()) + 0.5))
        ax.set_ylabel(short(s), rotation=0, ha="right", va="center")
        ax.grid(alpha=0.25)
        for t_, _ in phases(d):
            ax.axvline(t_, c="grey", lw=0.5, ls="--")
    axes[-1].set_xlabel("measurement time (s)")
    h, l = axes[0].get_legend_handles_labels()
    h.append(plt.Line2D([], [], c="#3aa76d", lw=0.8))
    l.append("CPU / request, 30-s mean (right axis; dotted = HPA target)" if desired is not None
             else "CPU / request, 30-s mean (right axis; context only, not this scaler's input)")
    lab, run = scaler_label(d)
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    fig.legend(h, l, loc="lower center", ncol=4, frameon=False, fontsize=7.5, bbox_to_anchor=(0.5, 0.9))
    fig.suptitle(f"Scaling decisions vs ready replicas\n{lab}\nrun {run}", fontsize=9, y=1.035)
    fig.savefig(os.path.join(FIG, f"{tag}_scaling.png"), bbox_inches="tight")
    plt.close(fig)
    g = pd.DataFrame(gap_rows)
    if len(g):
        g.round(1).to_csv(os.path.join(OUT, f"{tag}_actuation_gap.csv"), index=False)
    return g


def main(dirs):
    for d in dirs:
        d = d.rstrip("/")
        name = os.path.basename(d)
        tag = "-".join(name.split("-")[1:3])
        t = pd.read_csv(os.path.join(d, "timeline.csv"))
        t0 = t.timestamp_epoch.iloc[0] - t.elapsed_s.iloc[0]
        heatmap(d, tag, t, t0)
        g = scaling(d, tag, t, t0)
        print(tag, "heatmap", "scaling" if g is not None else "(no autoscaler)")
        if g is not None and len(g):
            print(g.round(0).to_string(index=False))


if __name__ == "__main__":
    main(sys.argv[1:])
