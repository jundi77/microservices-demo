"""DeepScaler online loop for Online Boutique on Linkerd.

Model code (AdapGLA + learned adjacency) is imported unchanged from
SYSU-Workflow-Lab/DeepScaler @ 1dd4e33 ($DEEPSCALER_SRC). The upstream online loop
(predict_scale.py) is replaced because it cannot be used as released:
  * adservice hard-coded to 1 replica; currencyservice uses checkoutservice's value
  * namespace "boutiquessj", model path "xxx.pkl", fetch dir "/dataForPredict/" hard-coded
  * the StandardScaler is re-fitted on the live window, so predictions are not in
    the units the model was trained on -> here the training mean/std are reused
  * first round waits for 81 minutes of history -> here bootstrapped by one range query
  * no upper bound, no global budget -> replica_guard

Kept from upstream: the model predicts the next-step replica count per service
(paper Sec. III-A, y_t = x_{t+1}^{pod}); features = [pod, cpu, res, req, mem];
fractional-part rounding threshold 0.35 (the value upstream uses for most services).

Env: DEEPSCALER_SRC, NAMESPACE, PROM_URL, KUBECONFIG (empty -> in-cluster),
     MODEL_PATH (state_dict), ADJ_PATH (best_adj_mx.npy), STATS_PATH (scaler .npz: mean,std),
     MODEL_CONFIG (yaml, see ../config/deepscaler_model.yaml), STEP_S (30),
     MIN_REPLICAS (1), MAX_REPLICAS (4), GLOBAL_MAX_PODS (25), DURATION_S,
     ACTION_LOG (default ./scale_actions.csv)
"""
import csv
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import linkerd_promql as lq  # noqa: E402
import replica_guard as rg   # noqa: E402

E = os.environ
NS = E.get("NAMESPACE", "boutique")
PROM = E.get("PROM_URL", "").rstrip("/")
STEP = int(E.get("STEP_S", 30))
LO, HI = int(E.get("MIN_REPLICAS", 1)), int(E.get("MAX_REPLICAS", 4))
BUDGET = int(E.get("GLOBAL_MAX_PODS", 25))
ACTION_LOG = E.get("ACTION_LOG", "scale_actions.csv")
ROUND_UP_FRAC = 0.35

# Node order is part of the trained model: never reorder without retraining.
SERVICES = ["adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice",
            "frontend", "paymentservice", "productcatalogservice", "recommendationservice",
            "shippingservice"]
FEATURES = ["pod", "cpu", "res", "req", "mem"]  # feature 0 is the prediction target


def feature_query(feature: str, svc: str, window: str = f"{STEP}s") -> str:
    return {
        "pod": lambda: lq.svc_pods(NS, svc),
        "cpu": lambda: lq.svc_cpu_util(NS, svc),
        "res": lambda: lq.svc_mean_latency_s(NS, svc, window),
        "req": lambda: lq.svc_req_rate(NS, svc, window),
        "mem": lambda: lq.svc_mem_util(NS, svc),
    }[feature]()


def _get(path: str, params: dict):
    url = f"{PROM}{path}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)["data"]["result"]


def _val(x) -> float:
    v = float(x)
    return 0.0 if math.isnan(v) or math.isinf(v) else v


def sample_now() -> list:
    """One time step: [svc][feature]."""
    row = []
    for s in SERVICES:
        vals = []
        for f in FEATURES:
            res = _get("/api/v1/query", {"query": feature_query(f, s)})
            vals.append(_val(res[0]["value"][1]) if res else 0.0)
        row.append(vals)
    return row


def bootstrap(n_steps: int) -> list:
    """Last n_steps samples via range queries, so control starts immediately."""
    end = int(time.time())
    start = end - (n_steps - 1) * STEP
    grid = [[[0.0] * len(FEATURES) for _ in SERVICES] for _ in range(n_steps)]
    for i, s in enumerate(SERVICES):
        for j, f in enumerate(FEATURES):
            res = _get("/api/v1/query_range", {"query": feature_query(f, s), "start": start,
                                               "end": end, "step": STEP})
            for ts, v in (res[0]["values"] if res else []):
                k = round((float(ts) - start) / STEP)
                if 0 <= k < n_steps:
                    grid[k][i][j] = _val(v)
    return grid


def to_replicas(pred: float) -> int:
    if math.isnan(pred):
        return LO
    frac = pred - math.floor(pred)
    return int(math.floor(pred) if frac < ROUND_UP_FRAC else math.ceil(pred))


def main():
    import numpy as np
    import torch
    import yaml
    from kubernetes import client, config as kcfg

    sys.path.insert(0, E["DEEPSCALER_SRC"])
    from models import AdapGL  # upstream

    with open(E["MODEL_CONFIG"]) as f:
        mcfg = yaml.safe_load(f)
    net_cfg = dict(mcfg["AdapGLA"])
    net_cfg.update(mcfg["dataset"])
    assert net_cfg["num_nodes"] == len(SERVICES) and net_cfg["input_size"] == len(FEATURES)
    n_in = net_cfg["step_num_in"]
    torch.set_num_threads(1)  # keep the controller's CPU footprint fixed
    net = AdapGL.AdapGLA(**net_cfg)
    net.load_state_dict(torch.load(E["MODEL_PATH"], map_location="cpu"))
    net.eval()
    adj = torch.from_numpy(np.load(E["ADJ_PATH"])).float()
    stats = np.load(E["STATS_PATH"])
    mean, std = stats["mean"], stats["std"]  # per feature, from training data

    if E.get("KUBECONFIG"):
        kcfg.load_kube_config(config_file=E["KUBECONFIG"])
    else:
        kcfg.load_incluster_config()
    apps = client.AppsV1Api()

    hist = bootstrap(n_in)
    deadline = time.time() + int(E["DURATION_S"])
    print(f"DeepScaler ns={NS} step={STEP}s bounds=[{LO},{HI}] budget={BUDGET}", flush=True)
    while time.time() < deadline:
        t0 = time.time()
        x = (np.asarray(hist[-n_in:], dtype=np.float32) - mean) / std
        with torch.no_grad():
            y = net(torch.from_numpy(x[None].astype(np.float32)), adj)  # (1, step_out, N)
        pred = y[0, 0].numpy() * std[0] + mean[0]

        current = {s: apps.read_namespaced_deployment_scale(s, NS).spec.replicas for s in SERVICES}
        desired = {s: to_replicas(float(pred[i])) for i, s in enumerate(SERVICES)}
        priority = sorted(SERVICES, key=lambda s: desired[s] - current[s], reverse=True)
        new = rg.apply_budget(current, desired, LO, HI, BUDGET, priority)
        rows = []
        for i, s in enumerate(SERVICES):
            if new[s] != current[s]:
                apps.patch_namespaced_deployment_scale(s, NS, {"spec": {"replicas": int(new[s])}})
            rows.append([f"{t0:.0f}", "DeepScaler", s, current[s], f"{float(pred[i]):.3f}", new[s],
                         priority.index(s)])
        _log(rows)

        hist.append(sample_now())
        del hist[:-n_in]
        time.sleep(max(0.0, STEP - (time.time() - t0)))


def _log(rows):
    new = not os.path.exists(ACTION_LOG)
    with open(ACTION_LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "controller", "service", "from", "requested", "applied", "priority_rank"])
        w.writerows(rows)


if __name__ == "__main__":
    main()
