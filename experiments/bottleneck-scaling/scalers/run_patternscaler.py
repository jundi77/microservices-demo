"""patternscaler: pattern-aware, dependency-aware controller for Online Boutique on Linkerd.

Design and evidence: ../CONTROLLER_PLAN.md. In one sentence: forecast the load one pod-start-up
time ahead with a seasonal-naive forecaster (period found by autocorrelation), size each service
from its calibrated per-pod capacity, and grant the scale-ups downstream-first along the Linkerd
call graph, inside the same 20-pod budget as every other mode.

Control loop (every LOOP_S = 1 s):

  1. READ     frontend + per-service requests/s (Linkerd inbound), throttle ratio per service
              (cAdvisor throttled periods / periods), current replicas (Kubernetes API).
              Call graph (Linkerd edges client -> server) is refreshed every EDGE_REFRESH_S.
  2. FORECAST frontend RPS at t + HORIZON_S (pattern_forecast.SeasonalNaive). The period is
              re-detected every FORECAST_EVERY_S. Demand D = max(RPS now, forecast).
  3. SIZE     load factor k = D / RPS now. For every service with a calibrated capacity c_s:
                  target_s = ceil(RPS_s * k / c_s)
              Reactive safety rule for every service: if its throttle ratio > THROTTLE_HOT and
              target_s <= current_s, ask for current_s + 1.
  4. ORDER    (dependency-aware part) services that need more pods are ordered by their depth in
              the call graph from frontend, deepest first, so a callee is ready before the caller
              sends it more traffic. Ties: higher throttle ratio first.
  5. APPLY    replica_guard.apply_budget (per-service [MIN, MAX], global budget, scale-downs first,
              scale-ups in the order of step 4). A scale-down is applied only after the lower target
              has held for SCALE_DOWN_HOLD_S, so a pod is not removed and re-created within the time
              it takes to start one.

Every decision is appended to ACTION_LOG (scale_actions.csv; the first 7 columns are the same as
the other controllers' logs, extra columns carry the forecast) so the pods held before each surge
can be checked afterwards (LESSONS L-A5).

Constants and their sources (LESSONS L-A6):
  HORIZON_S = 45          p90 of decision -> ready time of a new pod, 83 CPU-HPA scale-ups (median 30 s)
  SCALE_DOWN_HOLD_S = 30  median of the same decision -> ready time
  THROTTLE_HOT, CAPACITY_RPS_PER_POD   models/patternscaler/thresholds.json
                          (analysis/calibrate_patternscaler.py, Youden points on campaign data)
  ACF_MIN = 0.5 and the other forecaster constants: scalers/pattern_forecast.py, sensitivity
                          0.3 / 0.5 / 0.7 in analysis/out/rq1_replay/summary.csv
  padding OFF: in the replay, error padding cut under-forecasts but tripled the error (over-provisioning)

Env: NAMESPACE, PROM_URL, KUBECONFIG (empty -> in-cluster), MIN_REPLICAS (1), MAX_REPLICAS (4),
     GLOBAL_MAX_PODS (20), DURATION_S, THRESHOLDS_PATH (/model/thresholds.json),
     ACTION_LOG (scale_actions.csv), DRY_RUN (1 = decide and log, never patch)
"""
import csv
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import linkerd_promql as lq      # noqa: E402  Linkerd query helpers (probe-edge filter: L-D5)
import pattern_forecast as pf    # noqa: E402  the RQ1 forecaster, same code as the offline replay
import replica_guard as rg       # noqa: E402  shared 20-pod budget

# ---------------------------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------------------------
E = os.environ
NS = E.get("NAMESPACE", "boutique")
PROM = E.get("PROM_URL", "").rstrip("/")
LO, HI = int(E.get("MIN_REPLICAS", 1)), int(E.get("MAX_REPLICAS", 4))
BUDGET = int(E.get("GLOBAL_MAX_PODS", 20))
DURATION = int(E.get("DURATION_S", 86400))
THRESHOLDS_PATH = E.get("THRESHOLDS_PATH", "/model/thresholds.json")
ACTION_LOG = E.get("ACTION_LOG", "scale_actions.csv")
DRY_RUN = E.get("DRY_RUN", "0") == "1"

LOOP_S = 1               # control loop period
FORECAST_EVERY_S = 5     # period re-detection + forecast refresh (pattern_forecast.BIN_S)
EDGE_REFRESH_S = 60      # call graph refresh
HORIZON_S = 45           # see docstring: p90 decision -> ready
SCALE_DOWN_HOLD_S = 30   # see docstring: median decision -> ready
ENTRY = "frontend"

# The 10 scaled services (same list and order as the rest of the study).
SERVICES = ["frontend", "recommendationservice", "productcatalogservice", "currencyservice",
            "cartservice", "checkoutservice", "adservice", "shippingservice", "emailservice",
            "paymentservice"]


# ---------------------------------------------------------------------------------------------
# Prometheus I/O
# ---------------------------------------------------------------------------------------------
def prom(query):
    """Instant query; returns the list of result series (empty on no data)."""
    url = f"{PROM}/api/v1/query?{urllib.parse.urlencode({'query': query})}"
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)["data"]["result"]


def num(x):
    """Prometheus string value -> float; NaN/Inf become 0 (no traffic = no load)."""
    v = float(x)
    return 0.0 if math.isnan(v) or math.isinf(v) else v


def read_rps():
    """{service: inbound requests/s} from Linkerd, 30 s rate (same window as the campaign's
    RPS_BY_APP, which is what the RQ1 replay and the calibration were computed on)."""
    out = {s: 0.0 for s in SERVICES}
    for r in prom(lq.svc_qps(NS, window="30s")):
        s = r["metric"].get("destination_workload")
        if s in out:
            out[s] = num(r["value"][1])
    return out


def throttle_query():
    """Throttle ratio per deployment: throttled CFS periods / all periods, container "server".
    Same definition as the campaign's THROTTLE_RATIO_BY_DEPLOY (cfs_throttled_seconds does not
    exist in this cAdvisor: LESSONS L-D2)."""
    sel = f'{lq.CADVISOR},namespace="{NS}",container="server"'
    dep = '"deployment", "$1", "pod", "(.+)-[a-z0-9]+-[a-z0-9]+"'
    num_ = f"sum by (deployment) (label_replace(rate(container_cpu_cfs_throttled_periods_total{{{sel}}}[1m]), {dep}))"
    den_ = f"sum by (deployment) (label_replace(rate(container_cpu_cfs_periods_total{{{sel}}}[1m]), {dep}))"
    return f"{num_} / {den_}"


def read_throttle():
    """{service: throttle ratio in [0, 1]}; 0 when the service has no data."""
    out = {s: 0.0 for s in SERVICES}
    for r in prom(throttle_query()):
        s = r["metric"].get("deployment")
        if s in out:
            out[s] = num(r["value"][1])
    return out


def read_edges():
    """Observed call graph {caller: set(callees)} among the scaled services (Linkerd edges)."""
    g = {s: set() for s in SERVICES}
    for r in prom(lq.call_edges(NS)):
        src = r["metric"].get("source_workload")
        dst = r["metric"].get("destination_workload")
        if src in g and dst in g and src != dst and num(r["value"][1]) > 0:
            g[src].add(dst)
    return g


# ---------------------------------------------------------------------------------------------
# Decision logic (pure functions: no I/O, so they can be unit-tested offline: LESSONS L-B4)
# ---------------------------------------------------------------------------------------------
def depths(graph, entry=ENTRY):
    """Breadth-first depth of every service from the entry service; unreachable -> 0."""
    d = {s: 0 for s in graph}
    seen, frontier = {entry}, [entry]
    while frontier:
        nxt = []
        for s in frontier:
            for c in graph.get(s, ()):
                if c not in seen:
                    seen.add(c)
                    d[c] = d[s] + 1
                    nxt.append(c)
        frontier = nxt
    return d


def size_targets(rps, demand_front, throttle, current, capacity, throttle_hot):
    """Step 3: target replicas per service.

    rps:          {svc: requests/s now}
    demand_front: forecast-based demand at frontend, D = max(now, forecast)
    capacity:     {svc: requests/s one pod handles before throttling} (calibrated)
    Returns ({svc: target}, {svc: reason}).
    """
    now_front = rps.get(ENTRY, 0.0)
    k = demand_front / now_front if now_front > 1.0 else 1.0   # load factor; idle -> no change
    target, why = {}, {}
    for s in SERVICES:
        t = current[s]
        reason = "hold"
        if s in capacity and capacity[s] > 0:
            t = max(1, math.ceil(rps.get(s, 0.0) * k / capacity[s]))
            reason = "capacity"
        if throttle.get(s, 0.0) > throttle_hot and t <= current[s]:
            t = current[s] + 1                                   # reactive safety rule
            reason = "throttle"
        target[s], why[s] = t, reason
    return target, why


def order_scale_ups(target, current, throttle, depth):
    """Step 4: services that need more pods, deepest in the call graph first."""
    ups = [s for s in SERVICES if target[s] > current[s]]
    return sorted(ups, key=lambda s: (-depth.get(s, 0), -throttle.get(s, 0.0)))


class ScaleDownHold:
    """Step 5 helper: a lower target must persist SCALE_DOWN_HOLD_S before it is applied."""

    def __init__(self, hold_s=SCALE_DOWN_HOLD_S):
        self.hold = hold_s
        self.since = {}                  # svc -> time the lower target was first seen

    def filter(self, now, target, current):
        out = dict(target)
        for s in SERVICES:
            if target[s] < current[s]:
                first = self.since.setdefault(s, now)
                if now - first < self.hold:
                    out[s] = current[s]  # not yet: keep the pods
            else:
                self.since.pop(s, None)  # target back up: reset the clock
        return out


def decide(now, rps, throttle, current, graph, fc_out, cfg, hold):
    """One full decision (steps 3-5) from already-read inputs. Returns (new, priority, info)."""
    demand = max(rps.get(ENTRY, 0.0), fc_out["value"])
    target, why = size_targets(rps, demand, throttle, current, cfg["CAPACITY_RPS_PER_POD"],
                               cfg["THROTTLE_HOT"])
    target = hold.filter(now, target, current)
    prio = order_scale_ups(target, current, throttle, depths(graph))
    new = rg.apply_budget(current, target, LO, HI, BUDGET, prio)
    return new, prio, {"demand": demand, "target": target, "why": why}


# ---------------------------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------------------------
LOG_HEADER = ["ts", "controller", "service", "from", "requested", "applied", "priority_rank",
              # extra columns (not in the other controllers' logs)
              "reason", "rps", "throttle", "front_rps", "forecast", "forecast_kind", "period_s",
              "acf", "demand"]


def log_rows(rows):
    new = not os.path.exists(ACTION_LOG)
    with open(ACTION_LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(LOG_HEADER)
        w.writerows(rows)


def main():
    from kubernetes import client, config as kcfg
    cfg = json.load(open(THRESHOLDS_PATH))
    print(f"patternscaler ns={NS} bounds=[{LO},{HI}] budget={BUDGET} horizon={HORIZON_S}s "
          f"throttle_hot={cfg['THROTTLE_HOT']} capacity={cfg['CAPACITY_RPS_PER_POD']} dry_run={DRY_RUN}",
          flush=True)
    kcfg.load_incluster_config() if not E.get("KUBECONFIG") else kcfg.load_kube_config()
    apps = client.AppsV1Api()

    fc = pf.SeasonalNaive(horizon_s=HORIZON_S, pad=False)
    hold = ScaleDownHold()
    graph, last_edges = {s: set() for s in SERVICES}, 0.0
    fc_out, last_fc, last_beat = None, 0.0, 0.0
    io_errors = 0                     # consecutive failed reads
    MAX_IO_ERRORS = 30                # 30 s without data -> crash on purpose (visible Traceback, L-B2)
    io_exc = (OSError, TimeoutError, ValueError, client.exceptions.ApiException)
    deadline = time.time() + DURATION

    while time.time() < deadline:
        t0 = time.time()

        # 1. READ. Only I/O is guarded: a transient Prometheus/API error skips one loop, a
        #    lasting one stops the controller. Bugs in the decision code are NOT caught, so they
        #    crash with a Traceback that run-batch.sh detects.
        try:
            rps = read_rps()
            throttle = read_throttle()
            current = {s: apps.read_namespaced_deployment_scale(s, NS).spec.replicas for s in SERVICES}
            if t0 - last_edges >= EDGE_REFRESH_S:
                graph, last_edges = read_edges(), t0
            io_errors = 0
        except io_exc as exc:
            io_errors += 1
            print(f"{t0:.0f} READ ERROR {io_errors}/{MAX_IO_ERRORS} {type(exc).__name__}: {exc}", flush=True)
            if io_errors >= MAX_IO_ERRORS:
                raise
            time.sleep(LOOP_S)
            continue

        # 2. FORECAST: observe every second; refresh period + forecast every FORECAST_EVERY_S
        fc.observe(t0, rps[ENTRY])
        if fc_out is None or t0 - last_fc >= FORECAST_EVERY_S:
            fc.refresh_period()
            fc_out, last_fc = fc.forecast(t0), t0

        # 3-5. SIZE, ORDER, APPLY
        new, prio, info = decide(t0, rps, throttle, current, graph, fc_out, cfg, hold)
        rows = []
        for s in SERVICES:
            if new[s] != current[s] and not DRY_RUN:
                apps.patch_namespaced_deployment_scale(s, NS, {"spec": {"replicas": int(new[s])}})
            if new[s] != current[s] or info["target"][s] != current[s]:
                rows.append([f"{t0:.0f}", "patternscaler", s, current[s], info["target"][s], new[s],
                             prio.index(s) if s in prio else "", info["why"][s],
                             f"{rps[s]:.2f}", f"{throttle[s]:.3f}", f"{rps[ENTRY]:.2f}",
                             f"{fc_out['value']:.2f}", fc_out["kind"], fc_out["period"] or "",
                             f"{fc_out['acf']:.3f}", f"{info['demand']:.2f}"])
        if rows:
            log_rows(rows)

        # heartbeat every 30 s: shows in controller.log that the loop is alive (LESSONS L-B2)
        if t0 - last_beat >= 30:
            last_beat = t0
            print(f"{t0:.0f} front_rps={rps[ENTRY]:.1f} forecast={fc_out['value']:.1f} "
                  f"kind={fc_out['kind']} period={fc_out['period']} acf={fc_out['acf']:.2f} "
                  f"pods={sum(current.values())} order={prio}", flush=True)
        time.sleep(max(0.0, LOOP_S - (time.time() - t0)))


if __name__ == "__main__":
    main()
