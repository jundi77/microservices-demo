"""Analisis VM 100 (knee 850): gambar + tabel LaTeX untuk skenario yang sudah ada di runs.csv.
Jalankan dari folder analysis/ repo (butuh compare_runs.py):
    ~/deepscaler-venv/bin/python3 <data>/tools/analisis_knee850.py <folder data>
Butuh runs.csv dan by_mode.csv dari tools/ringkas_knee850.py. Hasil ke <folder data>/analisis/."""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, os.getcwd())
from compare_runs import SVCS, locust_windows  # noqa: E402

data = os.path.abspath(sys.argv[1])
out = os.path.join(data, "analisis")
os.makedirs(out, exist_ok=True)
MODES = ["none", "cpu", "pbscaler", "deepscaler2", "patternscaler"]
LABEL = {"none": "Tanpa scaler", "cpu": "HPA CPU", "pbscaler": "PBScaler",
         "deepscaler2": "DeepScaler2", "patternscaler": "PatternScaler"}
WARNA = {"none": "#888888", "cpu": "#1f77b4", "pbscaler": "#2ca02c",
         "deepscaler2": "#d62728", "patternscaler": "#9467bd"}
NAMA = {"black_sale_vm100": "black_sale", "knee_periodic_vm100": "knee_periodic",
        "knee_burst_vm100": "knee_burst"}
URUT = ["black_sale_vm100", "knee_periodic_vm100", "knee_burst_vm100"]
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                     "savefig.dpi": 300})

runs = pd.read_csv(os.path.join(data, "runs.csv"))
by = pd.read_csv(os.path.join(data, "by_mode.csv"))
prof = [p for p in URUT if p in set(runs.profile)]
modes = [m for m in MODES if m in set(runs["mode"])]

# (a) pelanggaran per mode, satu panel per skenario
fig, axs = plt.subplots(1, len(prof), figsize=(3.4 * len(prof), 3.0), sharey=True, squeeze=False)
for ax, p in zip(axs[0], prof):
    for i, m in enumerate(modes):
        g = runs[(runs.profile == p) & (runs["mode"] == m)]
        if g.empty:
            continue
        v = g.p90viol_req_total
        ax.bar(i, v.median(), color=WARNA[m], alpha=0.75, width=0.65)
        ax.scatter(np.full(len(v), i) + np.linspace(-0.12, 0.12, len(v)), v, color="k", s=10, zorder=3)
    ax.set_xticks(range(len(modes)), [LABEL[m] for m in modes], rotation=35, ha="right")
    ax.set_title(NAMA.get(p, p))
    ax.set_ylim(0, 1)
axs[0][0].set_ylabel("Share request di jendela\np90 > 200 ms (median, titik = ulangan)")
fig.tight_layout()
fig.savefig(os.path.join(out, "fig_pelanggaran.png"))
plt.close(fig)


def seri(d):
    """Per 1 menit: user, p90 jendela, total replika 10 layanan."""
    w, _ = locust_windows(d)
    env = dict(l.strip().split("=", 1) for l in open(os.path.join(d, "measurement-window.env")) if "=" in l)
    t = pd.read_csv(os.path.join(d, "timeline.csv")).copy()
    t["el"] = t.timestamp_epoch - int(env["MEASUREMENT_START_EPOCH"])
    t = t[t.el >= 0].copy()
    t["pods"] = t[[f"replicas_{v}" for v in SVCS if f"replicas_{v}" in t]].sum(axis=1)
    return w, t


# (b) timeline satu ulangan (yang pelanggarannya median) per mode, per skenario
pilih = []
for p in prof:
    fig, ax = plt.subplots(3, 1, figsize=(7.0, 6.2), sharex=True)
    for m in modes:
        g = runs[(runs.profile == p) & (runs["mode"] == m)].sort_values("p90viol_req_total")
        if g.empty:
            continue
        r = g.iloc[len(g) // 2]
        pilih.append(dict(profile=p, mode=m, rep=r.rep, run=r.run, p90viol_req_total=r.p90viol_req_total))
        w, t = seri(os.path.join(data, "runs", r.run))
        if m == modes[0]:
            ax[0].plot(t.el / 60, t.users, c="k", lw=1)
        ax[1].step(w.index, w.p90, where="post", c=WARNA[m], lw=1.2, label=f"{LABEL[m]} ({r.rep})")
        ax[2].plot(t.el / 60, t.pods, c=WARNA[m], lw=1.1)
    ax[0].set_ylabel("User Locust")
    ax[0].axhline(850, c="r", ls=":", lw=0.8)
    ax[0].text(0.2, 860, "knee 850", color="r", fontsize=7, va="bottom")
    ax[1].axhline(200, c="r", ls="--", lw=0.8)
    ax[1].set(yscale="log", ylabel="p90 klien (ms)\njendela 1 menit")
    h_, l_ = ax[1].get_legend_handles_labels()
    fig.legend(h_, l_, loc="lower center", ncol=5, fontsize=7, frameon=False)
    ax[2].set(ylabel="Total replika\n(10 layanan)", xlabel="Menit sejak mulai pengukuran")
    ax[0].set_title(f"{NAMA.get(p, p)}: satu ulangan per mode (pelanggaran = median)")
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(os.path.join(out, f"fig_timeline_{NAMA.get(p, p)}.png"))
    plt.close(fig)
pd.DataFrame(pilih).to_csv(os.path.join(out, "ulangan_timeline.csv"), index=False)

# (c) pod rata-rata vs pelanggaran, semua run
fig, axs = plt.subplots(1, len(prof), figsize=(3.4 * len(prof), 3.0), sharey=True, squeeze=False)
for ax, p in zip(axs[0], prof):
    for m in modes:
        g = runs[(runs.profile == p) & (runs["mode"] == m)]
        ax.scatter(g.pods_mean, g.p90viol_req_total, c=WARNA[m], s=22, label=LABEL[m])
    ax.set_title(NAMA.get(p, p))
    ax.set_xlabel("Pod rata-rata (10 layanan)")
    ax.set_ylim(-0.03, 1)
axs[0][0].set_ylabel("Share request melanggar")
axs[0][-1].legend(fontsize=7)
fig.tight_layout()
fig.savefig(os.path.join(out, "fig_pod_vs_slo.png"))
plt.close(fig)

# tabel LaTeX (Bahasa Inggris, untuk paper), angka langsung dari by_mode.csv dan runs.csv
LABEL_EN = {"none": "No scaling", "cpu": "HPA (CPU)", "pbscaler": "PBScaler",
            "deepscaler2": "DeepScaler2", "patternscaler": "PatternScaler"}
ps = runs.groupby(["profile", "mode"]).pod_seconds.median()
L = [r"\begin{tabular}{llrrrr}", r"\toprule",
     r"Workload & Mode & Violation, median (min--max) & Pods & Errors (\%) & Load VM \\",
     r"\midrule"]
for p in prof:
    s = by[by.profile == p]
    for i, (_, x) in enumerate(s.iterrows()):
        nm = NAMA.get(p, p).replace("_", r"\_") if i == 0 else ""
        L.append(f"{nm} & {LABEL_EN[x['mode']]} & {x.viol_req_median:.3f} ({x.viol_req_min:.3f}--{x.viol_req_max:.3f})"
                 f" & {x.pods_mean:.1f} & {x.errors_pct:.3f} & {x.host_load1_med:.2f} \\\\")
    L.append(r"\midrule" if p != prof[-1] else r"\bottomrule")
L.append(r"\end{tabular}")
open(os.path.join(out, "tabel_hasil.tex"), "w").write("\n".join(L) + "\n")

# ringkasan untuk slide
rk = by.copy()
rk["pod_seconds_med"] = [ps.get((a, b)) for a, b in zip(rk.profile, rk["mode"])]
rk.to_csv(os.path.join(out, "ringkasan.csv"), index=False)
print("skenario:", prof)
print(open(os.path.join(out, "tabel_hasil.tex")).read())
print(pd.DataFrame(pilih).to_string())
