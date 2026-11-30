"""RQ1 offline replay: does seasonal-naive + ACF period detection forecast the load better than
persistence, on the RPS that was actually recorded in the campaign?

No cluster. The recorded per-second frontend requests/s (Linkerd, column `rps_frontend` in each
run's timeline.csv) is fed second by second into the SAME forecaster code the controller will run
(scalers/pattern_forecast.py). Every 5 s the period is re-detected and a forecast for t + 45 s is
made, exactly as online. 45 s = measured decision -> ready time of a new pod (p90 47 s, median
30 s, CPU-HPA runs; CONTROLLER_PLAN.md section 2).

Forecasters compared (all share the same ACF result, so they differ only in the rule):
    persistence        value at t+45 = value now                       (naive baseline, L-C4)
    seasonal@0.3/0.5/0.7  seasonal-naive if ACF >= threshold, else persistence (L-A6: sensitivity)
    seasonal+pad@0.5   seasonal@0.5 plus p90 of its recent absolute errors

Scores per run (written per run, then summarised per scenario and forecaster):
    mae          mean |forecast - actual| over all forecasts (requests/s)
    under_share  share of forecasts below 90 % of the actual value (under-provisioning risk)
    peak_ratio_c forecast made 45 s before the end of rising ramp c, divided by the actual value at
                 the end of that ramp; 1.0 = the peak was foreseen 45 s ahead, < 1 = too low.
                 This is the number that matters for pre-scaling.
    first_period_s  elapsed time when a period was first accepted (seasonal@0.5)

Caveat: RPS is a closed-loop outcome (Locust users wait for responses), so the recorded RPS of a
saturated mode is lower than offered load. The controller sees the same signal, so this is the
realistic input, but it is mode-dependent.

Run:   cd analysis && ../.venv-report/bin/python rq1_replay.py
Writes out/rq1_replay/per_run.csv, out/rq1_replay/summary.csv, out/rq1_replay/peaks.csv
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scalers"))
from campaign_summary import runs                       # valid runs only (L-B3)
import pattern_forecast as pf                           # the controller's forecaster

OUT = os.path.join(HERE, "out", "rq1_replay")
H = 45            # forecast horizon (s)
STEP = 5          # forecast / period refresh every 5 s, as in the controller


def rising_ramp_ends(stages):
    """Elapsed seconds at which a stage with MORE users than the previous one ends.

    STAGES = "duration:users[:spawn_rate] ...". The end of a rising stage is when the new user
    level has been reached (for a linear ramp) or held (for a step).
    """
    t, prev, ends = 0, None, []
    for item in stages.split():
        dur, users = (int(float(x)) for x in item.split(":")[:2])
        t += dur
        if prev is not None and users > prev:
            ends.append(t)
        prev = users
    return ends


def make_forecasters():
    """Name -> SeasonalNaive instance. Persistence = threshold above any possible ACF."""
    return {
        "persistence": pf.SeasonalNaive(horizon_s=H, acf_min=2.0, pad=False),
        "seasonal@0.3": pf.SeasonalNaive(horizon_s=H, acf_min=0.3, pad=False),
        "seasonal@0.5": pf.SeasonalNaive(horizon_s=H, acf_min=0.5, pad=False),
        "seasonal@0.7": pf.SeasonalNaive(horizon_s=H, acf_min=0.7, pad=False),
        "seasonal+pad@0.5": pf.SeasonalNaive(horizon_s=H, acf_min=0.5, pad=True),
    }


def replay(d, stages):
    """Replay one run. Returns (per-forecaster score rows, per-ramp rows)."""
    t = pd.read_csv(os.path.join(d, "timeline.csv"), usecols=["elapsed_s", "rps_frontend"])
    t = t.dropna().drop_duplicates("elapsed_s")
    series = dict(zip(t.elapsed_s.astype(int), t.rps_frontend.astype(float)))
    end = max(series)
    fc = make_forecasters()
    probe = pf.SeasonalNaive(horizon_s=H, acf_min=-1.0, pad=False)   # only used to compute the ACF
    made = {k: {} for k in fc}          # name -> {target_time: forecast value}
    first_period = None

    for s in range(0, end + 1):
        v = series.get(s)
        if v is None:
            continue
        probe.observe(s, v)
        for f in fc.values():
            f.observe(s, v)
        if s % STEP:
            continue
        # one ACF per refresh, shared by all forecasters (they only differ in the threshold)
        lag, best = pf.detect_period(probe.bins(), probe.bin_s, acf_min=-1.0)
        for name, f in fc.items():
            f.set_period(lag, best)
            made[name][s + H] = f.forecast(s)["value"]
        if first_period is None and fc["seasonal@0.5"].period:
            first_period = s

    rows, peaks = [], []
    ramp_ends = rising_ramp_ends(stages)
    for name, m in made.items():
        pairs = [(fv, series[tt]) for tt, fv in m.items() if tt in series]
        f_arr = np.array([p[0] for p in pairs])
        a_arr = np.array([p[1] for p in pairs])
        rows.append(dict(forecaster=name, mae=float(np.mean(np.abs(f_arr - a_arr))),
                         under_share=float(np.mean(f_arr < 0.9 * a_arr)), n=len(pairs),
                         first_period_s=first_period))
        for c, e in enumerate(ramp_ends, start=1):
            tgt = e - (e % STEP)                     # nearest forecast target at or before ramp end
            if tgt in m and tgt in series and series[tgt] > 0:
                peaks.append(dict(forecaster=name, ramp=c, ramp_end_s=e,
                                  peak_ratio=float(m[tgt] / series[tgt])))
    return rows, peaks


def main():
    os.makedirs(OUT, exist_ok=True)
    all_rows, all_peaks = [], []
    for scen, mode, rep, d in runs():
        stages = [l.split("=", 1)[1].strip().strip('"') for l in open(os.path.join(d, "scenario.env"))
                  if l.startswith("STAGES=")][0]
        rows, peaks = replay(d, stages)
        for r in rows + peaks:
            r.update(scenario=scen, mode=mode, rep=rep, run=os.path.basename(d))
        all_rows += rows
        all_peaks += peaks
        print(f"{os.path.basename(d)}: done", flush=True)

    per_run = pd.DataFrame(all_rows)
    peaks = pd.DataFrame(all_peaks)
    per_run.to_csv(os.path.join(OUT, "per_run.csv"), index=False)
    peaks.to_csv(os.path.join(OUT, "peaks.csv"), index=False)

    # Summary: median over runs (and range), per scenario and forecaster.
    summ = per_run.groupby(["scenario", "forecaster"]).agg(
        runs=("run", "nunique"), mae_median=("mae", "median"),
        mae_min=("mae", "min"), mae_max=("mae", "max"),
        under_share_median=("under_share", "median"),
        first_period_s_median=("first_period_s", "median")).reset_index()
    pk = peaks.groupby(["scenario", "forecaster", "ramp"]).peak_ratio.median().unstack("ramp")
    pk.columns = [f"peak_ratio_ramp{c}" for c in pk.columns]
    summ = summ.merge(pk.reset_index(), on=["scenario", "forecaster"], how="left")
    summ.to_csv(os.path.join(OUT, "summary.csv"), index=False)
    print(summ.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
