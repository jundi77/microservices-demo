"""Knee report for a calibration run (autoscale-stability result dir).

  python3 tools/knee_report.py <result_dir>

Per stage (first TRIM s dropped): users, achieved rps, rps per user, client p50/p95/p99,
error share, and per-service cpu_util / throttle_ratio (if present) / p95.
Knee rule (fixed before looking at the data):
  first stage where client p95 > 2x the first stage's p95, OR rps/user drops > 20 %
  below the first stage's. The knee in users = the LAST stage before that one.
Stdlib only.
"""
import csv
import statistics as st
import sys

SVCS = ["adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice", "frontend",
        "paymentservice", "productcatalogservice", "recommendationservice", "shippingservice"]


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def med(rows, col):
    v = [f(r.get(col)) for r in rows]
    v = [x for x in v if x is not None]
    return st.median(v) if v else None


def main(d):
    env = {}
    for line in open(f"{d}/scenario.env"):
        if "=" in line and not line.startswith("#"):
            k, v = line.strip().split("=", 1)
            env[k] = v.strip('"')
    trim = int(env.get("STAGE_TRIM_SECONDS", 30))
    stages = [s.split(":") for s in env["STAGES"].split()]
    rows = list(csv.DictReader(open(f"{d}/timeline.csv")))
    cols = rows[0].keys()
    t, out = 0, []
    for s in stages:
        dur, users = int(s[0]), int(s[1])
        sel = [r for r in rows if t + trim <= f(r["elapsed_s"]) < t + dur]
        t += dur
        if not sel:
            continue
        sent = sum(f(r["sent"]) or 0 for r in sel)
        fail = sum(f(r["failed"]) or 0 for r in sel)
        o = dict(users=users, rps=med(sel, "achieved_rps"), p50=med(sel, "p50_latency_ms"),
                 p95=med(sel, "p95_latency_ms"), p99=med(sel, "p99_latency_ms"),
                 err=fail / sent if sent else None)
        for svc in SVCS:
            for m in ("cpu_util", "throttle_ratio", "p95", "replicas"):
                c = f"{m}_{svc}"
                if c in cols:
                    o[c] = med(sel, c)
        out.append(o)

    print(f"{'users':>6} {'rps':>7} {'rps/u':>6} {'p50':>7} {'p95':>7} {'p99':>7} {'err%':>6}")
    for o in out:
        print(f"{o['users']:>6} {o['rps']:>7.1f} {o['rps'] / o['users']:>6.3f} {o['p50']:>7.0f} "
              f"{o['p95']:>7.0f} {o['p99']:>7.0f} {100 * (o['err'] or 0):>6.2f}")
    base = out[0]
    knee = None
    for prev, o in zip(out, out[1:]):
        if o["p95"] > 2 * base["p95"] or o["rps"] / o["users"] < 0.8 * base["rps"] / base["users"]:
            knee = prev["users"]
            print(f"\nknee rule hit at {o['users']} users -> KNEE_USERS = {knee}")
            break
    if knee is None:
        print("\nknee rule never hit: knee above the last stage")

    for m in ("cpu_util", "throttle_ratio", "p95"):
        if not any(f"{m}_{s}" in o for o in out for s in SVCS):
            print(f"\n({m}: not in timeline)")
            continue
        print(f"\n{m} per service (median per stage)")
        print(f"{'service':<22}" + "".join(f"{o['users']:>8}" for o in out))
        for s in SVCS:
            vals = [o.get(f"{m}_{s}") for o in out]
            print(f"{s:<22}" + "".join(f"{v:>8.2f}" if v is not None else f"{'-':>8}" for v in vals))


if __name__ == "__main__":
    main(sys.argv[1])
