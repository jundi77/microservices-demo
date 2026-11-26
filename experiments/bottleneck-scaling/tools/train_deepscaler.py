"""Train DeepScaler (AdapGLA + graph learning) on teacher runs, CPU only (plan P3).

Runs INSIDE bottleneck/deepscaler. Upstream model, GraphLearn, AdapGLTrainer, StandardScaler,
optimiser/scheduler settings (config/train_config.yaml) are used unchanged. Replaced from
upstream main.py / prepareData.py, because they do not fit this data:
  * windows: x = 12 steps (T, N, F), y = next step's pod count (N) - paper y_t = x_{t+1};
    built per run so no window spans two runs; upstream's prepareData assumes one long trace
  * upstream main.py fits the scaler only when the file is named 'sum_r1ssj_train.npz', i.e.
    never for train.npz -> transform would fail; here it is fitted on train x, and its mean/std
    are saved (STATS_PATH) for run_deepscaler.py
  * zero std (a feature constant in training) -> 1, so transform is finite
  * split: 70/15/15 of shuffled windows, seed 2021 (train_config seed)

  python train_deepscaler.py <out_dir> <seq.npz> [<seq.npz> ...]
env: MODEL_CONFIG (deepscaler_model.yaml), TRAIN_CONFIG (upstream config/train_config.yaml),
     ADJ_INIT (adj_mx_init.npy), NUM_EPOCH (5), NUM_ITER (5), MAX_GRAPH_NUM (3)
writes <out_dir>/AdapGLA.pkl, best_adj_mx.npy, scaler_stats.npz, deepscaler_train_report.json
"""
import json
import os
import shutil
import sys
import time

import numpy as np
import torch
import yaml

SRC = os.environ.get("DEEPSCALER_SRC", "/upstream")
sys.path.insert(0, SRC)
import trainer  # noqa: E402  (upstream)
from models import AdapGL  # noqa: E402
from utils.scaler import StandardScaler  # noqa: E402
from dataset import TPDataset  # noqa: E402
from torch.utils.data import DataLoader  # noqa: E402

out = sys.argv[1]
seqs = sys.argv[2:]
E = os.environ
mcfg = yaml.safe_load(open(E["MODEL_CONFIG"]))
tcfg = yaml.safe_load(open(E.get("TRAIN_CONFIG", os.path.join(SRC, "config/train_config.yaml"))))
dcfg = mcfg["dataset"]
n_in, n_out = dcfg["step_num_in"], dcfg["step_num_out"]
torch.manual_seed(tcfg["seed"])
torch.set_num_threads(int(E.get("TORCH_THREADS", "4")))

xs, ys = [], []
for p in seqs:
    s = np.load(p)["arr_0"].astype(np.float32)  # (T, N, F); our own files, no pickle
    for t in range(n_in, s.shape[0] - n_out + 1):
        xs.append(s[t - n_in:t])
        ys.append(s[t:t + n_out, :, 0])
x, y = np.stack(xs), np.stack(ys)
idx = np.random.RandomState(tcfg["seed"]).permutation(len(x))
a, b = int(0.7 * len(x)), int(0.85 * len(x))
data_dir = os.path.join(out, "data")
os.makedirs(data_dir, exist_ok=True)
for name, sel in (("train", idx[:a]), ("valid", idx[a:b]), ("test", idx[b:])):
    np.savez(os.path.join(data_dir, f"{name}.npz"), x=x[sel], y=y[sel])

sc = StandardScaler(axis=(0, 1, 2))
sc.fit(x[idx[:a]])
sc.std = np.where(sc.std == 0, 1.0, sc.std).astype(np.float32)
sc.mean = sc.mean.astype(np.float32)
np.savez(os.path.join(out, "scaler_stats.npz"), mean=sc.mean, std=sc.std)

loaders = []
for name in ("train", "valid", "test"):
    ds = TPDataset(os.path.join(data_dir, f"{name}.npz"))
    ds.fit(sc)
    ds.data = {k: v.astype(np.float32) for k, v in ds.data.items()}
    loaders.append(DataLoader(ds, batch_size=dcfg["batch_size"]))

net_cfg = dict(mcfg["AdapGLA"])
net_cfg.update(dcfg)
net_cfg["adj_mx_path"] = E["ADJ_INIT"]
net_pred = AdapGL.AdapGLA(**net_cfg)
net_graph = AdapGL.GraphLearn(net_cfg["num_nodes"], net_cfg["init_feature_num"])
opt_p = torch.optim.Adam(net_pred.parameters(), lr=tcfg["learning_rate"], weight_decay=tcfg["weight_decay"])
opt_g = torch.optim.Adam(net_graph.parameters(), lr=tcfg["learning_rate"])
lr = dict(tcfg["lr_scheduler"])
sched = getattr(torch.optim.lr_scheduler, lr.pop("name"))(opt_p, **lr)

work = os.path.join(out, "work")
os.makedirs(work, exist_ok=True)
save = os.path.join(work, "AdapGLA.pkl")
t0 = time.time()
tr = trainer.AdapGLTrainer(net_cfg["adj_mx_path"], net_pred, net_graph, opt_p, opt_g, sched, None,
                           int(E.get("NUM_EPOCH", 5)), int(E.get("NUM_ITER", 5)),
                           int(E.get("MAX_GRAPH_NUM", 3)), sc, save)
tr.train(loaders[0], loaders[1])
train_s = time.time() - t0
test = tr.test(loaders[2])
shutil.copy(os.path.join(work, "AdapGLA", "AdapGLA.pkl"), os.path.join(out, "AdapGLA.pkl"))
shutil.copy(os.path.join(work, "AdapGLA", "best_adj_mx.npy"), os.path.join(out, "best_adj_mx.npy"))

# baseline for the report: "next replicas = current replicas" (persistence) on the test set
xt, yt = x[idx[b:]], y[idx[b:]]
persist_mae = float(np.abs(xt[:, -1, :, 0][:, None, :] - yt).mean())
rep = dict(windows=int(len(x)), runs=seqs, train_seconds=round(train_s, 1), test=str(test),
           persistence_mae_pods=persist_mae, epochs=E.get("NUM_EPOCH", "5"), iters=E.get("NUM_ITER", "5"))
json.dump(rep, open(os.path.join(out, "deepscaler_train_report.json"), "w"), indent=1)
print(json.dumps(rep))
