"""Replica budget shared by every scaler in this study.

The host (8 vCPU) saturates before replicas stop helping: in autoscale-stability,
fixed10 was no better than 1 replica at 1000 users. So every mode runs under the
same limits:
  * per-service bounds [MIN_REPLICAS, MAX_REPLICAS]
  * a global pod budget GLOBAL_MAX_PODS over all scaled services

Scale-downs are always allowed. Scale-ups are granted in the order the scaler
ranks the services (bottleneck first) until the budget runs out. For HPA/KEDA
modes the same budget is enforced by a namespace ResourceQuota instead (see
k8s/quota.tmpl.yaml), because those controllers cannot call this function.
Stdlib only.
"""


def clamp(n: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(n)))


def apply_budget(current: dict, desired: dict, lo: int, hi: int, budget: int,
                 priority: list = None) -> dict:
    """Return the replica counts to apply.

    current/desired: {service: replicas}; services missing from desired keep current.
    priority: services in scale-up order (most important first); services not listed
    follow in descending order of requested increase.
    """
    out = {s: clamp(current[s], lo, hi) for s in current}
    target = {s: clamp(desired.get(s, current[s]), lo, hi) for s in current}

    # 1. scale-downs first: they free budget
    for s in current:
        if target[s] < out[s]:
            out[s] = target[s]

    # 2. scale-ups in priority order, one replica at a time round-robin so a
    #    single service cannot take the whole remaining budget
    ups = [s for s in current if target[s] > out[s]]
    prio = [s for s in (priority or []) if s in ups]
    prio += sorted((s for s in ups if s not in prio), key=lambda s: target[s] - out[s], reverse=True)
    free = budget - sum(out.values())
    while free > 0 and prio:
        for s in list(prio):
            if free <= 0:
                break
            out[s] += 1
            free -= 1
            if out[s] >= target[s]:
                prio.remove(s)
    return out
