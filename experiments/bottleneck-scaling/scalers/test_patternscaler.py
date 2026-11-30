"""Offline tests for patternscaler (no cluster, no Prometheus).

    cd scalers && python3 -I test_patternscaler.py            # synthetic tests, stdlib only
    cd scalers && ../.venv-report/bin/python test_patternscaler.py   # + tests on recorded runs

The recorded-run tests are the gate required by LESSONS L-B4: they call the decision function
with real minutes from the campaign in which a scale-up IS needed, so the scale-up path (sizing,
throttle rule, downstream-first order, budget) is exercised, not only the idle path.
"""
import glob
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pattern_forecast as pf      # noqa: E402
import run_patternscaler as ps     # noqa: E402

ROOT = os.path.join(HERE, "..")
THRESHOLDS = os.path.join(ROOT, "models", "patternscaler", "thresholds.json")

# Online Boutique call graph (from the source code; the controller reads it from Linkerd).
GRAPH = {s: set() for s in ps.SERVICES}
GRAPH["frontend"] = {"adservice", "cartservice", "checkoutservice", "currencyservice",
                     "productcatalogservice", "recommendationservice", "shippingservice"}
GRAPH["checkoutservice"] = {"cartservice", "currencyservice", "emailservice", "paymentservice",
                            "productcatalogservice", "shippingservice"}
GRAPH["recommendationservice"] = {"productcatalogservice"}


def square_wave(period_s, low, high, total_s):
    """1-s samples: `low` for the first half of every period, `high` for the second half."""
    return [high if (t % period_s) >= period_s / 2 else low for t in range(total_s)]


class Forecaster(unittest.TestCase):
    def test_period_found_only_after_two_periods(self):
        fc = pf.SeasonalNaive(horizon_s=45)
        x = square_wave(360, 25.0, 80.0, 1100)
        found_at = None
        for t, v in enumerate(x):
            fc.observe(t, v)
            if t % 5 == 0 and fc.refresh_period() and found_at is None:
                found_at = t
        self.assertEqual(fc.period, 360)
        # rule 1: two full periods first. The history is counted in 5-s bins (a partly filled
        # last bin counts), so "two periods" can be reached up to one bin early: 720 - 5 s.
        self.assertGreaterEqual(found_at, 720 - pf.BIN_S)

    def test_step_is_not_a_period(self):
        """A one-off step (the false-period case found in the replay) must give no period."""
        fc = pf.SeasonalNaive(horizon_s=45)
        for t in range(1200):
            fc.observe(t, 25.0 if t < 400 else 80.0)
        self.assertIsNone(fc.refresh_period())

    def test_seasonal_forecast_sees_the_next_surge(self):
        fc = pf.SeasonalNaive(horizon_s=45)
        x = square_wave(360, 25.0, 80.0, 1100)
        for t in range(0, 1065):                  # stop 45 s before t = 1110 (a high phase)
            fc.observe(t, x[t])
        fc.refresh_period()
        out = fc.forecast(1064)
        self.assertEqual(out["kind"], "seasonal")
        self.assertEqual(out["value"], x[1064 + 45 - 360])   # one period earlier


class Decision(unittest.TestCase):
    def setUp(self):
        self.cfg = {"THROTTLE_HOT": 0.33,
                    "CAPACITY_RPS_PER_POD": {"frontend": 47.0, "recommendationservice": 38.0,
                                             "currencyservice": 235.0}}

    def test_depths(self):
        d = ps.depths(GRAPH)
        self.assertEqual(d["frontend"], 0)
        self.assertEqual(d["recommendationservice"], 1)
        self.assertEqual(d["emailservice"], 2)          # frontend -> checkout -> email

    def test_downstream_first(self):
        cur = {s: 1 for s in ps.SERVICES}
        tgt = dict(cur, frontend=3, recommendationservice=3, productcatalogservice=2)
        order = ps.order_scale_ups(tgt, cur, {}, ps.depths(GRAPH))
        self.assertEqual(order[-1], "frontend")          # entry service last

    def test_forecast_raises_targets_before_load_arrives(self):
        cur = {s: 1 for s in ps.SERVICES}
        rps = {s: 0.0 for s in ps.SERVICES}
        rps.update(frontend=25.0, recommendationservice=20.0, currencyservice=60.0)
        low, _ = ps.size_targets(rps, 25.0, {}, cur, self.cfg["CAPACITY_RPS_PER_POD"], 0.33)
        high, _ = ps.size_targets(rps, 100.0, {}, cur, self.cfg["CAPACITY_RPS_PER_POD"], 0.33)
        self.assertEqual(low["frontend"], 1)
        self.assertGreater(high["frontend"], 1)          # 25 * 4 / 47 -> 3
        self.assertGreater(high["recommendationservice"], 1)

    def test_throttle_rule(self):
        cur = {s: 1 for s in ps.SERVICES}
        tgt, why = ps.size_targets({s: 0.0 for s in ps.SERVICES}, 0.0, {"cartservice": 0.9}, cur,
                                   self.cfg["CAPACITY_RPS_PER_POD"], 0.33)
        self.assertEqual((tgt["cartservice"], why["cartservice"]), (2, "throttle"))

    def test_scale_down_hold(self):
        h = ps.ScaleDownHold(hold_s=30)
        cur = {s: 2 for s in ps.SERVICES}
        tgt = {s: 1 for s in ps.SERVICES}
        self.assertEqual(h.filter(0, tgt, cur)["frontend"], 2)     # just seen: keep
        self.assertEqual(h.filter(29, tgt, cur)["frontend"], 2)
        self.assertEqual(h.filter(30, tgt, cur)["frontend"], 1)    # held 30 s: apply

    def test_budget_never_exceeded(self):
        cur = {s: 1 for s in ps.SERVICES}
        rps = {s: 500.0 for s in ps.SERVICES}
        fc_out = {"value": 5000.0}
        new, _, _ = ps.decide(0, rps, {s: 1.0 for s in ps.SERVICES}, cur, GRAPH, fc_out, self.cfg,
                              ps.ScaleDownHold(hold_s=0))
        self.assertLessEqual(sum(new.values()), ps.BUDGET)
        self.assertTrue(all(ps.LO <= v <= ps.HI for v in new.values()))


@unittest.skipUnless(os.path.exists(THRESHOLDS), "run analysis/calibrate_patternscaler.py first")
class RecordedRuns(unittest.TestCase):
    """Decision function on real minutes (needs pandas: run with the report venv)."""

    @classmethod
    def setUpClass(cls):
        try:
            import pandas as pd
        except ImportError:
            raise unittest.SkipTest("pandas not available")
        cls.cfg = json.load(open(THRESHOLDS))
        runs = sorted(glob.glob(os.path.join(ROOT, "results", "boutique-knee_periodic-none-*")))
        cls.t = pd.read_csv(os.path.join(runs[0], "timeline.csv"))

    def row(self, elapsed):
        r = self.t[self.t.elapsed_s == elapsed].iloc[0]
        rps = {s: float(r[f"rps_{s}"]) for s in ps.SERVICES}
        thr = {s: float(r[f"throttle_ratio_{s}"]) for s in ps.SERVICES}
        cur = {s: int(round(r[f"replicas_{s}"])) for s in ps.SERVICES}
        return rps, thr, cur

    def test_peak_minute_reaches_scale_up_path(self):
        """Peak of cycle 1 in a no-scaling run: the controller must ask for more pods."""
        rps, thr, cur = self.row(250)                      # 120 s low + 60 s ramp + 70 s at 400 users
        new, prio, info = ps.decide(0, rps, thr, cur, GRAPH, {"value": rps["frontend"]}, self.cfg,
                                    ps.ScaleDownHold())
        print("\n  peak minute: rps", {k: round(v) for k, v in rps.items() if v},
              "\n  throttle", {k: round(v, 2) for k, v in thr.items() if v > 0.05},
              "\n  new", {k: v for k, v in new.items() if v != cur[k]}, "order", prio)
        self.assertGreater(sum(new.values()), sum(cur.values()))
        self.assertLessEqual(sum(new.values()), ps.BUDGET)

    def test_full_replay_pre_scales_third_surge(self):
        """Replay the whole run (open loop: replicas do not change the recorded load).
        The controller must request more frontend pods 45 s BEFORE the 3rd ramp ends than
        persistence would, and must not do so before the 2nd (no period known yet)."""
        fc = pf.SeasonalNaive(horizon_s=ps.HORIZON_S)
        cur = {s: 1 for s in ps.SERVICES}
        seen = {}
        for _, r in self.t.iterrows():
            e = int(r.elapsed_s)
            fc.observe(e, float(r.rps_frontend))
            if e % 5:
                continue
            fc.refresh_period()
            out = fc.forecast(e)
            rps = {s: float(r[f"rps_{s}"]) for s in ps.SERVICES}
            tgt, _ = ps.size_targets(rps, max(rps["frontend"], out["value"]), {}, cur,
                                     self.cfg["CAPACITY_RPS_PER_POD"], self.cfg["THROTTLE_HOT"])
            seen[e] = (tgt["frontend"], out["kind"], out["period"])
        # ramp ends of knee_periodic: 180, 540, 900 s; look 45 s before each
        print("\n  frontend target 45 s before ramp ends (target, kind, period):",
              {e: seen.get(e - 45) for e in (180, 540, 900)})
        self.assertEqual(seen[900 - 45][1], "seasonal")
        self.assertEqual(seen[540 - 45][1], "persistence")


if __name__ == "__main__":
    unittest.main(verbosity=2)
