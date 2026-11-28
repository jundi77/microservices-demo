"""DeepScaler (Meng et al., ASE 2023) versi ringkas untuk Online Boutique.

Bagian yang dipertahankan dari paper:
  - input spatio-temporal N service x C metrik x tau langkah waktu (metrik Linkerd + cAdvisor)
  - graf adaptif: prior = call graph, ditambah graf yang dipelajari dari embedding node
    (A1 = ReLU(M1 M2^T - M2 M1^T + diag(L)), gate S, penalti sparsity edge baru)
  - blok: temporal attention -> graph convolution (Chebyshev K=2) -> LayerNorm -> ReLU, lalu FC
  - loss L1
  - prediksi semua service sekaligus (holistik), lalu dipetakan ke replika

Yang disederhanakan: himpunan subgraf EM (Algorithm 2) diganti satu graf adaptif yang
dilatih bersama prediktor; target prediksi = permintaan (RPS maks horizon) per service,
bukan replika langsung, karena label "replika ideal" tidak tersedia di data kami.
"""
import csv
import math

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

TARGETS = ["frontend", "productcatalogservice", "currencyservice",
           "recommendationservice", "cartservice", "checkoutservice"]
FEATS = ["rps", "cpu", "replicas", "p95", "throttle_ratio"]
# kolom timeline.csv per fitur
COL = {"rps": "rps_{}", "cpu": "cpu_{}", "replicas": "replicas_{}",
       "p95": "p95_{}", "throttle_ratio": "throttle_ratio_{}"}

# Call graph Online Boutique di antara service target: CALLS[caller] = [callee...]
CALLS = {
    "frontend": ["productcatalogservice", "currencyservice", "recommendationservice",
                 "cartservice", "checkoutservice"],
    "recommendationservice": ["productcatalogservice"],
    "checkoutservice": ["productcatalogservice", "currencyservice", "cartservice"],
}


def prior_adjacency():
    n = len(TARGETS)
    a = np.zeros((n, n), dtype=np.float32)
    for caller, callees in CALLS.items():
        for callee in callees:
            # baris = penerima agregasi: callee mengumpulkan informasi dari caller
            a[TARGETS.index(callee), TARGETS.index(caller)] = 1.0
    return a


def transform(x):
    """x [..., N, C] mentah -> fitur ter-transform (log untuk rps/p95)."""
    y = x.copy()
    y[..., FEATS.index("rps")] = np.log1p(np.maximum(y[..., FEATS.index("rps")], 0))
    y[..., FEATS.index("p95")] = np.log1p(np.maximum(y[..., FEATS.index("p95")], 0))
    return y


def load_timeline(path, step):
    """timeline.csv (per detik) -> array [T, N, C] rata-rata per `step` detik."""
    with open(path) as f:
        rows = list(csv.DictReader(f))
    n, c = len(TARGETS), len(FEATS)
    raw = np.full((len(rows), n, c), np.nan, dtype=np.float32)
    for t, r in enumerate(rows):
        for i, s in enumerate(TARGETS):
            for j, feat in enumerate(FEATS):
                v = r.get(COL[feat].format(s), "")
                if feat == "throttle_ratio" and v == "":
                    v = r.get(f"throttled_{s}", "")  # nama kolom di bundle VM 100
                if v not in ("", "nan", "NaN"):
                    raw[t, i, j] = float(v)
    # forward fill lalu isi sisa NaN dengan 0 (p95 kosong = tidak ada traffic)
    for i in range(n):
        for j in range(c):
            col = raw[:, i, j]
            last = np.nan
            for t in range(len(col)):
                if np.isnan(col[t]):
                    col[t] = last
                else:
                    last = col[t]
    raw = np.nan_to_num(raw, nan=0.0)
    m = len(raw) // step
    return raw[: m * step].reshape(m, step, n, c).mean(axis=1)


class TemporalAttention(nn.Module):
    """Temporal attention (DeepScaler Eq. 11-12, mengikuti ASTGCN)."""

    def __init__(self, n, c, t):
        super().__init__()
        self.U1 = nn.Parameter(torch.randn(n) * 0.1)
        self.U2 = nn.Parameter(torch.randn(c, n) * 0.1)
        self.U3 = nn.Parameter(torch.randn(c) * 0.1)
        self.be = nn.Parameter(torch.zeros(1, t, t))
        self.Ve = nn.Parameter(torch.randn(t, t) * 0.1)

    def forward(self, x):  # x [B, N, C, T]
        b, n, c, t = x.shape
        lhs = torch.matmul(torch.matmul(x.permute(0, 3, 2, 1), self.U1), self.U2)  # B,T,N
        rhs = torch.matmul(self.U3, x)  # B,N,T
        e = torch.matmul(self.Ve, torch.sigmoid(torch.matmul(lhs, rhs) + self.be))  # B,T,T
        e = F.softmax(e, dim=1)
        return torch.matmul(x.reshape(b, -1, t), e).reshape(b, n, c, t)


class AdaptiveGraph(nn.Module):
    """Graf adaptif (DeepScaler Eq. 5-6): gabungan call graph prior dan graf yang dipelajari."""

    def __init__(self, prior, emb=8):
        super().__init__()
        n = prior.shape[0]
        self.register_buffer("prior", torch.tensor(prior))
        self.M1 = nn.Parameter(torch.randn(n, emb) * 0.3)
        self.M2 = nn.Parameter(torch.randn(n, emb) * 0.3)
        self.lam = nn.Parameter(torch.zeros(n))
        self.gate = nn.Conv2d(2, 1, kernel_size=1)

    def learned(self):
        return F.relu(self.M1 @ self.M2.T - self.M2 @ self.M1.T + torch.diag(self.lam))

    def forward(self):
        a1 = self.learned()
        s = torch.sigmoid(self.gate(torch.stack([a1, self.prior])[None]))[0, 0]
        a = s * a1 + (1 - s) * self.prior + torch.eye(a1.shape[0])
        d = a.sum(1).clamp(min=1e-6).pow(-0.5)
        return d[:, None] * a * d[None, :]

    def new_edge_penalty(self):
        # proporsi bobot edge baru (di luar call graph), versi kontinu dari Eq. 7-8
        return (self.learned() * (1 - self.prior)).mean()


class STBlock(nn.Module):
    def __init__(self, n, c_in, c_out, t):
        super().__init__()
        self.tatt = TemporalAttention(n, c_in, t)
        self.theta0 = nn.Linear(c_in, c_out)
        self.theta1 = nn.Linear(c_in, c_out)
        self.norm = nn.LayerNorm(c_out)

    def forward(self, x, adj):  # x [B, N, C, T]
        x = self.tatt(x)
        h = x.permute(0, 3, 1, 2)  # B,T,N,C
        h = self.theta0(h) + self.theta1(torch.matmul(adj, h))  # Chebyshev K=2
        return F.relu(self.norm(h)).permute(0, 2, 3, 1)  # B,N,C',T


class DeepScaler(nn.Module):
    def __init__(self, n, c, t, hidden=32, blocks=2):
        super().__init__()
        self.graph = AdaptiveGraph(prior_adjacency())
        dims = [c] + [hidden] * blocks
        self.blocks = nn.ModuleList(STBlock(n, dims[i], dims[i + 1], t) for i in range(blocks))
        self.fc = nn.Linear(hidden * t, 1)

    def forward(self, x):  # x [B, N, C, T] ternormalisasi
        adj = self.graph()
        for blk in self.blocks:
            x = blk(x, adj)
        b, n = x.shape[:2]
        return self.fc(x.reshape(b, n, -1)).squeeze(-1)  # B,N = log1p(rps) prediksi


def replicas_for(pred_rps, cpu_per_req, req_cores, util):
    return max(1, math.ceil(pred_rps * cpu_per_req / (req_cores * util)))
