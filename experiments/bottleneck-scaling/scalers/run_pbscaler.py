"""Run PBScaler (or one of its bundled baselines) against Online Boutique on Linkerd.

Upstream code (WHU-AISE/PBScaler @ 83820c5) is imported unchanged from
$PBSCALER_SRC; this wrapper only patches the integration points:

  1. PrometheusClient.execute_prom  -> Istio queries translated to Linkerd (linkerd_promql)
  2. KubernetesClient service lists -> exclude loadgenerator. Upstream includes it in
     get_svcs_without_state() but not in get_svcs(), which (a) raises KeyError in
     execute_task and (b) shifts the alphabetical feature index the SLO predictor
     was trained on.
  3. GA model path                  -> hard-coded /home/ubuntu/... replaced by $PBS_MODEL
  4. patch_scale                    -> routed through replica_guard (per-service bounds
     + global pod budget, bottleneck order = PBScaler's TopoRank order)

Every scale action is appended to $PBS_ACTION_LOG (CSV) for the bottleneck analysis.

Env (all required unless defaulted):
  PBSCALER_SRC   path to the PBScaler checkout
  CONTROLLER     PBScaler | PBScalerFixCap | KHPA | MicroScaler | MicroScalerFixed |
                 MicroScalerFixScore | SHOWAR | random   (default PBScaler)
  NAMESPACE, PROM_URL, KUBECONFIG (empty -> in-cluster config)
  SLO_MS (200), MIN_REPLICAS (1), MAX_REPLICAS (4), GLOBAL_MAX_PODS (25), DURATION_S
  PBS_MODEL      RandomForest SLO-violation predictor trained on this cluster's data
  PBS_ACTION_LOG (default ./scale_actions.csv)
"""
import csv
import functools
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import linkerd_promql as lq  # noqa: E402
import replica_guard as rg   # noqa: E402

E = os.environ
SRC = E["PBSCALER_SRC"]
sys.path.insert(0, SRC)

from config.Config import Config  # noqa: E402  (upstream)
from util import PrometheusClient as upc  # noqa: E402
from util import KubernetesClient as ukc  # noqa: E402

NS = E.get("NAMESPACE", "boutique")
EXCLUDE = {"loadgenerator"}


def excluded(name: str) -> bool:
    # loadgenerator: upstream bug (see 2.); scaler-*: the controller's own Deployment
    return name in EXCLUDE or name.startswith("scaler-")
ACTION_LOG = E.get("PBS_ACTION_LOG", "scale_actions.csv")
CONTROLLER = E.get("CONTROLLER", "PBScaler")
LO, HI = int(E.get("MIN_REPLICAS", 1)), int(E.get("MAX_REPLICAS", 4))
BUDGET = int(E.get("GLOBAL_MAX_PODS", 25))


def make_config() -> Config:
    c = Config()
    c.namespace = NS
    c.SLO = float(E.get("SLO_MS", 200))
    c.max_pod, c.min_pod = HI, LO
    c.k8s_config = E.get("KUBECONFIG", "")
    c.k8s_yaml = ""  # update_yaml() must never re-apply manifests here
    c.duration = int(E["DURATION_S"])
    c.start = int(time.time())
    c.end = c.start + c.duration
    prom = E["PROM_URL"].rstrip("/")
    c.prom_range_url = prom + "/api/v1/query_range"
    c.prom_no_range_url = prom + "/api/v1/query"
    c.step = 5
    return c


# ---- 1. Prometheus: translate every query -------------------------------------------
_table = lq.pbscaler_translation_table(NS)
_orig_exec = upc.PrometheusClient.execute_prom


def _exec_linkerd(self, prom_url, prom_sql):
    return _orig_exec(self, prom_url, lq.translate_pbscaler_query(prom_sql, NS, _table))


upc.PrometheusClient.execute_prom = _exec_linkerd


# ---- 2 + 4. Kubernetes: service lists, kube config, guarded scaling ------------------
def _init_k8s(self, project_config):
    from kubernetes import client, config as kcfg
    self.namespace = project_config.namespace
    self.k8s_yaml = ""
    if project_config.k8s_config:
        kcfg.load_kube_config(config_file=project_config.k8s_config)
    else:
        kcfg.load_incluster_config()
    self.core_api = client.CoreV1Api()
    self.apps_api = client.AppsV1Api()


def _filter(fn):
    @functools.wraps(fn)
    def wrapped(self):
        return [s for s in fn(self) if not excluded(s)]
    return wrapped


def _counts_from_spec(self):
    # Upstream counts pods by substring match, which also counts Terminating pods.
    # Use deployment spec.replicas so the controller sees what it last asked for.
    out = {}
    for d in self.apps_api.list_namespaced_deployment(self.namespace).items:
        if not excluded(d.metadata.name):
            out[d.metadata.name] = d.spec.replicas or 0
    return out


_pending = {}  # one controller round: desired counts collected, applied once


def _log(rows):
    new = not os.path.exists(ACTION_LOG)
    with open(ACTION_LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "controller", "service", "from", "requested", "applied", "priority_rank"])
        w.writerows(rows)


def apply_round(k8s, desired: dict, priority: list):
    current = _counts_from_spec(k8s)
    stateless = [s for s in current if not any(x in s for x in ("redis", "mongo", "mysql", "rabbitmq"))]
    cur = {s: current[s] for s in stateless}
    new = rg.apply_budget(cur, desired, LO, HI, BUDGET, priority)
    ts = time.time()
    rows = []
    for s in stateless:
        if s in desired or new[s] != cur[s]:
            rank = priority.index(s) if s in priority else ""
            rows.append([f"{ts:.0f}", CONTROLLER, s, cur[s], desired.get(s, cur[s]), new[s], rank])
        if new[s] != cur[s]:
            k8s.apps_api.patch_namespaced_deployment_scale(s, k8s.namespace, {"spec": {"replicas": int(new[s])}})
    if rows:
        _log(rows)


ukc.KubernetesClient.__init__ = _init_k8s
ukc.KubernetesClient.get_svcs = _filter(ukc.KubernetesClient.get_svcs)
ukc.KubernetesClient.get_svcs_without_state = _filter(ukc.KubernetesClient.get_svcs_without_state)
ukc.KubernetesClient.get_svcs_counts = _counts_from_spec
ukc.KubernetesClient.update_yaml = lambda self: None


def _collecting_patch_scale(self, svc, count):
    _pending[svc] = int(count)


ukc.KubernetesClient.patch_scale = _collecting_patch_scale


def _flush(k8s, priority):
    if _pending:
        apply_round(k8s, dict(_pending), priority)
        _pending.clear()


def _fix_pbscaler_cap(pbs_mod):
    """DEVIATION (PLAN 2026-11-23, mode pbscaler-fixcap). Upstream root_analysis keeps a root
    only if `svc_counts[root] + 1 < max_num`, so a service at max_num-1 (3 of 4) can never get
    its last replica: effective cap 3. choose_action already bounds the GA by
    [r+1, max_num] for `r < max_num`, so the intended filter is `svc_counts[root] < max_num`.
    Only that comparison changes; the rest of root_analysis is upstream code verbatim."""
    import networkx as nx

    def root_analysis(self, ab_calls):
        ab_dg, personal_array = self.build_abnormal_subgraph(ab_calls)
        nodes = [node for node in ab_dg.nodes]
        if len(nodes) == 1:
            res = [(nodes[0], 1)]
        else:
            res = nx.pagerank(ab_dg, alpha=0.85, personalization=personal_array, max_iter=1000)
            res = sorted(res.items(), key=lambda x: x[1], reverse=True)
        res = [ms for ms, _ in res]
        self.roots = list(filter(lambda root: self.svc_counts[root] < self.max_num, res))[:pbs_mod.K]
        if len(self.roots) != 0:
            self.choose_action('add')

    pbs_mod.PBScaler.root_analysis = pbs_mod.coast_time(root_analysis)  # same decorator as upstream

    # Second half (found 2026-11-23, first black_sale run crashed): the `+1` also kept the GA from
    # ever seeing a root at max_num-1, whose range [max_num, max_num] has zero width; geatpy's
    # crtfld raises on it. A pinned root has exactly one feasible value, so it is set to max_num
    # directly and the GA (upstream class, same parameters) optimises the remaining roots. Its
    # fitness is upstream's formula evaluated on the FULL action (pinned values included in the
    # predictor input and in the cost term sum(action)/sum(ub)), i.e. what upstream would score
    # if the GA accepted zero-width dimensions. Scale-in ('reduce') is upstream code unchanged.
    from copy import deepcopy
    import numpy as np
    orig_choose = pbs_mod.PBScaler.choose_action

    def choose_action(self, option='add'):
        if option != 'add':
            return orig_choose(self, option)
        print('begin scale out')
        mss, r, mx = deepcopy(self.mss), deepcopy(self.svc_counts), self.max_num
        roots = list(self.roots)
        pinned = [t for t in roots if r[t] + 1 >= mx]
        free = [t for t in roots if t not in pinned]
        qps = self.prom_util.get_svc_qps()
        workloads = [qps.get(ms + '&qps', 0) for ms in mss]
        actions = deepcopy(self.svc_counts)
        for t in pinned:
            actions[t] = mx
        if free:
            lb, ub = [r[t] + 1 for t in free], [mx] * len(free)
            opter = pbs_mod.GA(None, len(free), lb, ub, 'max', size_pop=50, max_iter=5, prob_cross=0.9,
                               prob_mut=0.01, precision=1, encoding='BG', selectStyle='tour',
                               recStyle='xovdp', mutStyle='mutbin', seed=1)
            env_r = dict(r)
            env_r.update({t: mx for t in pinned})
            opter.set_env(workloads, mss, free, env_r)
            ub_sum, pinned_sum = float(mx * len(roots)), float(mx * len(pinned))

            def fitness(action, _o=opter):
                x, k = [], 0
                for i, svc in enumerate(_o.svcs):
                    if svc in _o.bottlenecks:
                        x.extend([i, _o.workloads[i], action[k]])
                        k += 1
                    else:
                        x.extend([i, _o.workloads[i], _o.r[svc]])
                r1 = _o.predictor.predict(np.array(x).reshape(1, -1)).tolist()[0]
                r2 = 1 - (np.sum(action) + pinned_sum) / ub_sum
                return [pbs_mod.LAMBDA * r1 + (1 - pbs_mod.LAMBDA) * r2]
            opter.fitness = fitness
            res = opter.evolve()
            for i, t in enumerate(free):
                actions[t] = res[i]
        print(f'fixcap: pinned to {mx}: {pinned}; GA over: {free}', flush=True)
        self.execute_task(actions)

    pbs_mod.PBScaler.choose_action = pbs_mod.coast_time(choose_action)
    print("PBScalerFixCap: root filter svc_counts < max_num (upstream: +1 < max_num); "
          "roots at max_num-1 pinned to max_num, GA over the rest", flush=True)


def build_controller(config):
    if CONTROLLER in ("PBScaler", "PBScalerFixCap"):
        import PBScaler as pbs_mod
        if CONTROLLER == "PBScalerFixCap":
            _fix_pbscaler_cap(pbs_mod)
        model = E["PBS_MODEL"]
        # ---- 3. GA model path: upstream hard-codes /home/ubuntu/...; bind ours
        pbs_mod.GA = functools.partial(_ga_with_model, pbs_mod.GA, model)
        ctl = pbs_mod.PBScaler(config, model)
        # execute_task patches every service; collect them and apply once, guarded,
        # with TopoRank order (self.roots) as the scale-up priority
        orig = ctl.execute_task

        def execute_task(actions, _ctl=ctl):
            orig(actions)
            _flush(_ctl.k8s_util, list(_ctl.roots or []))
        ctl.execute_task = execute_task
        return ctl
    if CONTROLLER == "KHPA":
        # upstream KHPA shells out to `kubectl autoscale` (plain Resource HPA, which
        # cannot compute utilisation with the request-less linkerd-proxy sidecar).
        # Use mode `cpu` of set-autoscale-ext.sh instead (ContainerResource HPA).
        raise SystemExit("KHPA: use mode cpu (ContainerResource HPA) instead")
    # bundled baselines (others/*.py) call patch_scale directly; a flusher thread
    # applies their queued requests through the replica guard
    from main import initController  # upstream main.py
    if CONTROLLER == "MicroScalerFixed":
        _fix_microscaler_bo()
        return initController("MicroScaler", config)
    if CONTROLLER == "MicroScalerFixScore":
        _fix_microscaler_bo()
        _fix_microscaler_score()
        return initController("MicroScaler", config)
    return initController(CONTROLLER, config)


def _fix_microscaler_bo():
    """DEVIATION (PLAN 2026-11-21, mode microscaler-fixed). Upstream auto_scale passes
    pbounds {'x': (lo, hi), 'index': [i, i]}; with the pinned bayes_opt 1.2.0 + scipy 1.8.1
    the zero-width 'index' dimension makes acq_max raise IndexError at the first model-based
    step, so only the 5 random probes ever run. Fix: optimise over x only and bind the service
    index in a closure. Everything else (detector, service power, score, cadence, n_iter,
    random_state, threads) is upstream code unchanged; plus a scipy-compat shim (below). Known upstream quirk NOT fixed: scale()
    returns the score of the first service in the counts dict, not of the scaled service."""
    import threading
    import numpy as np
    import bayes_opt.util as bou
    from others import MicroScaler as ms_mod

    # second, stacked crash (found offline 2026-11-21 once 'index' was removed): bayes_opt 1.2.0
    # acq_max reads res.fun[0], scipy 1.8.1 minimize returns a scalar fun -> TypeError.
    # Version-compatibility shim only: give bayes_opt the 1-element array it expects.
    _min = bou.minimize

    def _minimize_compat(*a, **kw):
        res = _min(*a, **kw)
        res.fun = np.atleast_1d(res.fun)
        return res
    bou.minimize = _minimize_compat

    def auto_scale(self):
        jobs = []
        for svc in self.so:  # scale up
            origin = self.k8s_util.get_svc_count(svc)
            if origin == self.pod_max:
                continue
            jobs.append((self.mss.index(svc), (origin, self.pod_max)))
        for svc in self.si:  # scale down
            origin = self.k8s_util.get_svc_count(svc)
            if origin == 1:
                continue
            jobs.append((self.mss.index(svc), (1, origin)))
        for index, bounds in jobs:
            f = (lambda i: (lambda x: self.scale(x, i)))(index)
            t = threading.Thread(target=self.BO, args=(f, {'x': bounds}))
            t.daemon = True
            t.start()
        self.so.clear()
        self.si.clear()

    ms_mod.MicroScaler.auto_scale = auto_scale
    print("MicroScalerFixed: BO over x only (zero-width index dimension removed)", flush=True)


def _fix_microscaler_score():
    """DEVIATION 2 (PLAN 2026-11-22, mode microscaler-fixscore; method-level, on top of the BO
    fix). Upstream scale() loops `for svc in svcs_counts` and returns inside the first
    iteration, so BO is scored on the first service of the dict (alphabetical: adservice), and
    the loop variable shadows the scaled service. Fix: score the service that was scaled, with
    upstream's own formula, P90 window, 30 s wait and readiness wait unchanged."""
    import time as _t
    from others import MicroScaler as ms_mod

    def scale(self, x, index):
        svc = self.mss[int(index)]
        self.k8s_util.patch_scale(svc, int(x))
        print('{} is scaled to {}'.format(svc, int(x)), flush=True)
        while not self.k8s_util.all_avaliable():
            _t.sleep(1)  # upstream busy-waits with no sleep; same condition, less CPU
        _t.sleep(30)
        count = self.k8s_util.get_svcs_counts()[svc]
        end = int(round(_t.time()))
        self.prom_util.set_time_range(end - 30, end)
        P90 = self.prom_util.p90(svc)
        if P90 > self.latency_max:
            return -P90 * self.price(count) - P90 * 10
        return -P90 * self.price(count) + P90 * 10

    ms_mod.MicroScaler.scale = scale
    print("MicroScalerFixScore: BO scores the scaled service", flush=True)


def _ga_with_model(GA, model, _ignored_path, *a, **kw):
    return GA(model, *a, **kw)


if __name__ == "__main__":
    cfg = make_config()
    ctl = build_controller(cfg)
    if CONTROLLER not in ("PBScaler", "PBScalerFixCap"):
        # baselines: apply whatever they queued every 5 s, no bottleneck order
        import threading
        k8s = ukc.KubernetesClient(cfg)

        def flusher():
            while True:
                time.sleep(5)
                _flush(k8s, [])
        threading.Thread(target=flusher, daemon=True).start()
    print(f"{CONTROLLER} on ns={NS} SLO={cfg.SLO}ms bounds=[{LO},{HI}] budget={BUDGET}", flush=True)
    ctl.start()
