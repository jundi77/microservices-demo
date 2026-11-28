"""Latih DeepScaler dari timeline.csv beberapa run.

  python train.py --out model.pt results/*/timeline.csv
"""
import argparse
import json

import numpy as np
import torch

from dsmodel import FEATS, TARGETS, DeepScaler, load_timeline, transform

p = argparse.ArgumentParser()
p.add_argument("timelines", nargs="+")
p.add_argument("--out", required=True)
p.add_argument("--step", type=int, default=5, help="detik per langkah")
p.add_argument("--tau", type=int, default=24, help="panjang jendela input (langkah)")
p.add_argument("--horizon", type=int, default=6, help="prediksi RPS maks dalam H langkah ke depan")
p.add_argument("--epochs", type=int, default=300)
p.add_argument("--edge-penalty", type=float, default=0.05)
a = p.parse_args()
torch.manual_seed(0)
np.random.seed(0)

RPS, CPU, THR, REP = (FEATS.index(f) for f in ("rps", "cpu", "throttle_ratio", "replicas"))
xs, ys, split = [], [], []
ratios = {s: [] for s in TARGETS}
for path in a.timelines:
    raw = load_timeline(path, a.step)
    tf = transform(raw)
    for t in range(a.tau, len(raw) - a.horizon):
        xs.append(tf[t - a.tau:t])
        # target residual: log RPS maks horizon dikurangi log RPS sekarang
        ys.append(np.log1p(raw[t:t + a.horizon, :, RPS].max(axis=0)) - tf[t - 1, :, RPS])
        split.append(t > 0.8 * len(raw))  # 20% akhir tiap run = validasi
    for i, s in enumerate(TARGETS):
        ok = (raw[:, i, RPS] > 2) & (raw[:, i, THR] < 0.3) & (raw[:, i, REP] > 0)
        ratios[s] += list(raw[ok, i, CPU] / raw[ok, i, RPS])

x = np.stack(xs).astype(np.float32)  # S, tau, N, C
y = np.stack(ys).astype(np.float32)  # S, N
split = np.array(split)
mean = x.reshape(-1, len(TARGETS), len(FEATS)).mean(0)
std = x.reshape(-1, len(TARGETS), len(FEATS)).std(0) + 1e-3
xn = ((x - mean) / std).transpose(0, 2, 3, 1)  # S, N, C, tau
xt, yt = torch.tensor(xn[~split]), torch.tensor(y[~split])
xv, yv = torch.tensor(xn[split]), torch.tensor(y[split])

model = DeepScaler(len(TARGETS), len(FEATS), a.tau)
opt = torch.optim.Adam(model.parameters(), lr=3e-3)
best, best_state = 1e9, None
for ep in range(a.epochs):
    model.train()
    perm = torch.randperm(len(xt))
    for k in range(0, len(xt), 64):
        idx = perm[k:k + 64]
        loss = (model(xt[idx]) - yt[idx]).abs().mean() + a.edge_penalty * model.graph.new_edge_penalty()
        opt.zero_grad()
        loss.backward()
        opt.step()
    model.eval()
    with torch.no_grad():
        vl = (model(xv) - yv).abs().mean().item()
    if vl < best:
        best, best_state = vl, {k: v.clone() for k, v in model.state_dict().items()}
    if ep % 50 == 0 or ep == a.epochs - 1:
        print(f"epoch {ep} train_l1 {loss.item():.4f} val_l1(log rps) {vl:.4f}")
model.load_state_dict(best_state)

last = xv[:, :, RPS, -1].numpy() * std[:, RPS] + mean[:, RPS]  # log RPS sekarang
with torch.no_grad():
    pv = np.expm1(last + model(xv).numpy())
tv = np.expm1(last + yv.numpy())
mae = np.abs(pv - tv).mean(0)
naive = np.abs(np.expm1(last) - tv).mean(0)
cpu_per_req = {s: float(np.median(v)) if v else 0.002 for s, v in ratios.items()}
adj = model.graph().detach().numpy()
report = {
    "target": "residual log1p(max RPS horizon) - log1p(RPS now)", "samples_train": int(len(xt)), "samples_val": int(len(xv)), "val_l1_log": best,
    "mae_rps": dict(zip(TARGETS, map(float, mae))),
    "mae_rps_naive_last_value": dict(zip(TARGETS, map(float, naive))),
    "cpu_per_req": cpu_per_req,
    "adjacency": adj.round(3).tolist(),
}
print(json.dumps(report, indent=1))
torch.save({"state": model.state_dict(), "mean": mean, "std": std, "cpu_per_req": cpu_per_req,
            "step": a.step, "tau": a.tau, "horizon": a.horizon, "report": report}, a.out)
