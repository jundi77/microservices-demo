"""Offline checks (stdlib only, no cluster, no Prometheus): python3 -I test_offline.py"""
import ast
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import linkerd_promql as lq  # noqa: E402
import replica_guard as rg   # noqa: E402

PBS = os.environ.get("PBSCALER_SRC", os.path.join(HERE, "../../../../scalers/PBScaler"))
NS = "boutique"


def pbscaler_queries():
    """Every query PBScaler's PrometheusClient sends, rendered for NS (via AST)."""
    with open(os.path.join(PBS, "util/PrometheusClient.py")) as f:
        src = f.read()
    out = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) \
                and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
            tmpl = node.left.value
            out.append(tmpl % ((NS,) * tmpl.count("%s")))
    return out


def balanced(q):
    pairs, stack = {")": "(", "}": "{", "]": "["}, []
    in_str = False
    prev = ""
    for ch in q:
        if ch == '"' and prev != "\\":
            in_str = not in_str
        elif not in_str:
            if ch in "({[":
                stack.append(ch)
            elif ch in pairs:
                if not stack or stack.pop() != pairs[ch]:
                    return False
        prev = ch
    return not stack and not in_str


class Translation(unittest.TestCase):
    def test_every_pbscaler_query_translates(self):
        qs = pbscaler_queries()
        self.assertGreater(len(qs), 15)
        table = lq.pbscaler_translation_table(NS)
        for q in qs:
            out = lq.translate_pbscaler_query(q, NS, table)
            self.assertNotIn("istio", out, q)
            self.assertTrue(balanced(out), out)
            if "container_" in out:
                self.assertIn('metrics_path="/metrics/cadvisor"', out, out)

    def test_unknown_istio_query_fails_loudly(self):
        with self.assertRaises(KeyError):
            lq.translate_pbscaler_query('sum(istio_new_metric{})', NS)

    def test_edge_labels(self):
        q = lq.call_latency_quantile(NS, 0.9)
        self.assertIn('"source_workload", "unknown", "client_id", "^$"', q)
        self.assertIn('"([^.]+)\\\\..+"', q)  # PromQL string "([^.]+)\\..+" -> regex ([^.]+)\..+
        self.assertTrue(balanced(q))

    def test_deepscaler_feature_queries(self):
        for f in (lq.svc_pods(NS, "frontend"), lq.svc_cpu_util(NS, "frontend"),
                  lq.svc_mean_latency_s(NS, "frontend", "30s"), lq.svc_req_rate(NS, "frontend", "30s"),
                  lq.svc_mem_util(NS, "frontend")):
            self.assertTrue(balanced(f), f)
            self.assertNotIn("istio", f)


class Budget(unittest.TestCase):
    cur = {"a": 1, "b": 1, "c": 3}

    def test_within_budget_applies_all(self):
        self.assertEqual(rg.apply_budget(self.cur, {"a": 2, "b": 2}, 1, 4, 10), {"a": 2, "b": 2, "c": 3})

    def test_per_service_bounds(self):
        self.assertEqual(rg.apply_budget(self.cur, {"a": 9, "c": 0}, 1, 4, 99), {"a": 4, "b": 1, "c": 1})

    def test_budget_priority_and_round_robin(self):
        # 5 used, budget 7: two replicas to hand out, a and b both want +3, a first
        out = rg.apply_budget(self.cur, {"a": 4, "b": 4}, 1, 4, 7, priority=["a", "b"])
        self.assertEqual(out, {"a": 2, "b": 2, "c": 3})
        self.assertEqual(sum(out.values()), 7)

    def test_scale_down_frees_budget(self):
        out = rg.apply_budget(self.cur, {"a": 3, "c": 1}, 1, 4, 5, priority=["a"])
        self.assertEqual(out, {"a": 3, "b": 1, "c": 1})

    def test_never_exceeds_budget_when_already_over(self):
        out = rg.apply_budget({"a": 4, "b": 4}, {"a": 4, "b": 4}, 1, 4, 5)
        self.assertEqual(out, {"a": 4, "b": 4})  # no new pods; guard never evicts on its own


class Rounding(unittest.TestCase):
    def test_to_replicas(self):
        os.environ.setdefault("STEP_S", "30")
        import run_deepscaler as rd
        self.assertEqual([rd.to_replicas(x) for x in (1.2, 1.35, 1.9, 0.1)], [1, 2, 2, 0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
