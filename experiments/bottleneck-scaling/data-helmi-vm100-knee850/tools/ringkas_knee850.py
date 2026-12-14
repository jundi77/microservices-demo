"""Ringkas run VM 100 (knee 850) memakai summarise() milik compare_runs.py, jadi definisi SLO sama
dengan repo. Jalankan dari analysis/: python3 ringkas_knee850.py <folder data>.
Menulis runs.csv, by_mode.csv dan HASIL.md ke folder data."""
import glob, json, os, sys
from datetime import datetime, timezone
import pandas as pd
sys.path.insert(0, os.getcwd())
from compare_runs import summarise

out = sys.argv[1]
MODES = ["none", "cpu", "pbscaler", "deepscaler2", "patternscaler"]
PROFILES = ["black_sale_vm100", "knee_periodic_vm100", "knee_burst_vm100"]
rows = []
for d in sorted(glob.glob(os.path.join(out, "runs", "boutique-*"))):
    if not os.path.exists(os.path.join(d, "summary.json")):
        continue
    meta = json.load(open(os.path.join(d, "metadata.json")))
    r, _ = summarise(d)
    extra = {}
    hp = os.path.join(d, "host-monitor.csv")
    if os.path.exists(hp):
        hm = pd.read_csv(hp)
        for c in ["host_load1", "host_cpu_busy", "locust_cpu_cores"]:
            if c in hm:
                extra[c + "_med"] = round(float(hm[c].median()), 2)
                extra[c + "_p95"] = round(float(hm[c].quantile(0.95)), 2)
    rows.append(dict(profile=os.path.basename(d).split("-")[1], mode=meta["autoscale_mode"],
                     rep="r" + d.rsplit("-r", 1)[1],
                     **{k: v for k, v in r.items() if k != "scaler"}, **extra))
df = pd.DataFrame(rows)
df["_m"] = df["mode"].map({m: i for i, m in enumerate(MODES)})
df = df.sort_values(["profile", "_m", "rep"]).drop(columns="_m")
df.to_csv(os.path.join(out, "runs.csv"), index=False)

agg = []
for (p, m), g in df.groupby(["profile", "mode"], sort=False):
    v = g["p90viol_req_total"]
    agg.append(dict(profile=p, mode=m, n=len(g), viol_req_median=round(v.median(), 3),
                    viol_req_min=round(v.min(), 3), viol_req_max=round(v.max(), 3),
                    viol_windows=" ".join(f"{a}:{b}" for a, b in zip(g.rep, g.p90viol_win_total)),
                    p90_flash_max_1min=g["p90_flash_crowd_max_1min"].median() if "p90_flash_crowd_max_1min" in g else None,
                    pods_mean=round(g.pods_mean.median(), 1), errors_pct=round(float(g.errors_pct.median()), 3),
                    host_load1_med=round(g["host_load1_med"].median(), 2) if "host_load1_med" in g else None))
by = pd.DataFrame(agg)
by.to_csv(os.path.join(out, "by_mode.csv"), index=False)

now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
L = [f"# Hasil sementara VM 100 (knee 850)", "",
     f"Dibuat otomatis oleh `tools/ringkas_knee850.py`, {now}. Run selesai: {len(df)} dari 45 "
     "(black_sale_vm100, knee_periodic_vm100, knee_burst_vm100; 5 mode x 3 ulangan).", "",
     "Pelanggaran = share request di jendela 1 menit dengan p90 klien > 200 ms (`p90viol_req_total`); "
     "jendela = jumlah jendela melanggar per ulangan. Load = median `host_load1` VM (6 vCPU).", ""]
for p in PROFILES:
    s = by[by.profile == p]
    if s.empty:
        continue
    L += [f"## {p}", "", "| mode | n | pelanggaran, median (min–maks) | jendela melanggar | pod rata-rata | error % | load VM |",
          "|---|---|---|---|---|---|---|"]
    for _, x in s.iterrows():
        L.append(f"| {x['mode']} | {x.n} | {x.viol_req_median:.3f} ({x.viol_req_min:.3f}–{x.viol_req_max:.3f}) | "
                 f"{x.viol_windows} | {x.pods_mean} | {x.errors_pct} | {x.host_load1_med} |")
    L.append("")
open(os.path.join(out, "HASIL.md"), "w").write("\n".join(L))
print("\n".join(L))
