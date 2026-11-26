# Bottleneck-aware autoscaling on Online Boutique: plan and contract

Status 2026-11-21: **P0, P1 done; P2 steps 1-3 and 5 done** (checks, images, KEDA, knee
calibration); step 4 replaced by the separate runner `scripts/run-bottleneck.sh`. Runs so far:
calibration (none), black_sale cpu (old harness), black_sale microscaler (new runner).
**Next (needs idle host + go):** knee_* levels, then new baselines none/cpu on the new runner
with the decisions below. Cluster runs only when the host is idle and the user says go.

## Decisions fixed 2026-11-21 (apply to every run from now on)
| topic | decision | where |
|---|---|---|
| pod budget | **20 pods** for the 10 scaled services (10 base + 10 extra, ~80 % of CPU HPA's 24-25 peak), so the budget binds | `config/bottleneck.env` |
| quota | GLOBAL_MAX_PODS + redis-cart + controller pod (if the mode has one), so every mode gets exactly 20 service pods (the old flat +3 gave HPA/KEDA 1-2 extra) | `set-autoscale-ext.sh` |
| pod metrics | sum of replicas of the 10 scaled services; controller, KEDA operator and redis-cart excluded for every mode (controller CPU reported separately) | `analysis/compare_runs.py` |
| SLO | see "SLO" below: client p90 per 1-min window, request-weighted violation ratio | `compare_runs.py` |
| KEDA targets | per service clamp(1.5 x server p90 at the knee, 10 ms, 200 ms): frontend 200, recommendation 93, checkout 34, all others 10. p90 at 330 users interpolated from knee_calib stages 300/450. Floor: leaf services sit in Linkerd's first bucket (~1 ms); cap: never above the SLO | `config/bottleneck.env` `KEDA_P90_TARGET_MS_<svc>` |
| MicroScaler | run both: `microscaler` (as released) and `microscaler-fixed` (deviation, `run_pbscaler.py:_fix_microscaler_bo`). **Two stacked crashes**, found offline in the image: (1) zero-width `index` bound -> scipy `minimize` IndexError (seen in the 11-17 run); (2) with that removed, bayes_opt 1.2.0 reads `res.fun[0]` but scipy 1.8.1 returns a scalar -> TypeError. Fix = BO over x only (closure per service) + a 1-line compat shim (`res.fun` as 1-element array). Verified: 8 evaluations (5 random + 3 GP). Upstream quirk kept: `scale()` returns the score of the first service in the dict, not the scaled one | `scalers/run_pbscaler.py` |
| run order | seeded shuffle per batch (`scripts/run-batch.sh <scenario> <seed> mode:rep ...`), order logged; batch stops if host load stays >= 3 before a run | `scripts/run-batch.sh` |
| probe policy | **tolerant probes, restarts not an SLO term.** We are the tenant, so probes are ours to set; latency is already judged by p90/p95. liveness/readiness timeout 5 s (k8s default 1 s), liveness 6 failures, readiness 3. Applied by the runner before each run (idempotent) and recorded in `probes.txt`; revert `set-probes.sh upstream`. Deviation from upstream manifests; old-campaign availability numbers (EDA section D) are under upstream probes and are not comparable | `scripts/set-probes.sh` |

## Question
Under a fixed pod budget on one 8 vCPU host, do scalers that model service dependencies
(PBScaler: bottleneck localisation; DeepScaler: learned dependency graph) put replicas on
the right service sooner, and meet the SLO with fewer pods, than per-service scalers
(CPU HPA, KEDA latency)?

## Why a budget, and why loads near the knee
autoscale-stability (same host) shows replicas stop helping once the *host* saturates:

| load | none p95 | cpu p95 | fixed10 p95 | rps |
|---|---|---|---|---|
| 20 users | 19-24 ms | 19-32 ms | 41 ms | |
| 200 users | 64-74 ms | 40-51 ms | 97 ms | 44-63 |
| >= 1000 users | 1.3-4.3 s | 1.4-4.1 s | 3.0-3.7 s | ~140-230 (flat) |

Above the knee every scaler only moves CPU around, so we test around it. With an unlimited
budget, CPU HPA can scale everything and "which service" never matters; the budget is what
makes the question testable.

## Scalers
| mode | source | bottleneck-aware | notes |
|---|---|---|---|
| `none` | autoscale-stability | - | 1 replica each, lower bound |
| `cpu` | autoscale-stability | no | ContainerResource HPA. Replaces PBScaler's KHPA (plain HPA breaks with request-less linkerd-proxy) |
| `keda-latency` | new | no | per-service p90, `metricType: Value`. Needs KEDA install |
| `pbscaler` | WHU-AISE/PBScaler @83820c5 | **yes** (TopoRank + GA) | needs SLO predictor trained here |
| `showar`, `microscaler`, `random` | same repo, `others/` | partly / no | cheap extras: same wrapper |
| `deepscaler` | SYSU-Workflow-Lab/DeepScaler @1dd4e33 | **yes** (learned graph) | needs training data + CPU training |

ScalerEval (WHU-AISE) was read but is not used: it wraps the same PBScaler/SHOWAR/KHPA, needs
Istio, and would replace our harness instead of fitting into it.

## SLO (fixed now, before any run; measurement made precise 2026-11-21)
- **Primary: client (Locust) p90 <= 200 ms per 1-min window.** Window p90 = request-weighted
  median of Locust's per-second p90 (no raw latencies kept: an approximation). Violation ratio =
  share of requests in violating windows; violating-window count reported too. 200 ms =
  PBScaler's `config.SLO`. Client-side, so redirects and the frontend are inside the measurement.
  (Before 2026-11-21 the slides used median per-second p95 per window, unweighted.)
- **Sensitivity: 100 ms and 500 ms.** 500 ms is ScalerEval's Online Boutique SLA (ingress p90,
  violation = qps-weighted share of time over SLA).
- Your own data agrees: p95 is about 20-30 ms when idle, 40-75 ms at 200 users and > 1 s when saturated.
- Reported metric: the violation ratio above (ScalerEval style), plus p95 for continuity.
- Scalers' own inputs differ on purpose (MicroScaler/KEDA: per-service server p90; PBScaler:
  frontend p90); the evaluation metric is the same for all.
- DeepScaler paper: an SLA violation is the share of time the end-to-end response time violates
  the SLA. Its threshold was not in the parts of the paper we could read.

## What P0 found (upstream code vs. our cluster)
PBScaler
- Istio-only metrics (`istio_requests_total`, `istio_request_duration_milliseconds_*`, `istio_tcp_*`);
  call graph from `source_workload`/`destination_workload`.
- Includes `loadgenerator` in `get_svcs_without_state()` but not `get_svcs()`: KeyError in
  `execute_task`, and shifts the alphabetical feature index of the SLO predictor.
- GA model path hard-coded to `/home/ubuntu/...train_ticket...`; repo ships only Train-Ticket data.
- `requirements.txt` has a corrupted line (`~andas==1.4.3`); `geatpy==2.7.0` needs Python <= 3.10.
- Pod counting by substring includes Terminating pods.

DeepScaler
- Model predicts **next-step replica count** per service (paper Sec. III-A, verbatim:
  y_t = x_{t+1}). So it learns from whatever policy produced the training replicas
  -> the training "teacher" is a design decision (see P3).
- Released online loop is not usable as is: adservice fixed at 1; currencyservice uses
  checkoutservice's prediction; namespace/model path hard-coded; scaler re-fitted on the live
  window; first round waits 81 min; no max bound.
- Config left over from traffic forecasting (`num_nodes: 307`, `device: cuda:0`). Host has no GPU.
- Jaeger is used only for the initial adjacency / offline similarity evaluation, not for control.
- The paper's control interval is inconsistent in the parts we could read (30 s vs 1 min). We use 30 s.

## What P1 built (`experiments/bottleneck-scaling/`, nothing applied)
| file | purpose |
|---|---|
| `scalers/linkerd_promql.py` | Istio -> Linkerd PromQL. Synthesises `destination_workload` (from `app`) and `source_workload` (from `client_id`; empty = `unknown`) so upstream parsing runs unchanged |
| `scalers/replica_guard.py` | per-service bounds + global pod budget; scale-ups in scaler's priority order, round-robin |
| `scalers/run_pbscaler.py` | runs upstream PBScaler/baselines unchanged with patched integration points (queries, service list, model path, guarded scaling, action log) |
| `scalers/run_deepscaler.py` | upstream AdapGLA model, rewritten loop (bugs above fixed, training stats reused, range-query bootstrap) |
| `scalers/collect_training.py` | Prometheus history -> PBScaler CSV, DeepScaler (T,N,F) npz, initial adjacency from Linkerd edges |
| `scalers/test_offline.py` | 10 stdlib tests; parses PBScaler's source and checks **every** query it sends has a translation |
| `scripts/set-autoscale-ext.sh` | new modes; same signature as `set-autoscale.sh`; `RENDER_ONLY=1` touches nothing |
| `scripts/inject-bottleneck.sh` | P4 ground truth: CPU-limit cut (scalable) or `EXTRA_LATENCY` (not scalable, negative control) |
| `k8s/*.tmpl.yaml` | quota (same budget for all modes), RBAC, controller pod (CPU-capped, not mesh-injected), KEDA ScaledObject |
| `docker/Dockerfile.*` | python:3.9 images with upstream pins; CPU-only torch |
| `config/bottleneck.env`, `config/deepscaler_model.yaml` | parameters; overrides experiment.env |
| `scenarios/knee_*.env` | loads around the knee (placeholders until calibration) |

Checked offline: tests pass; all modes render with all 10 services reset and no unresolved variables.

## Black sale scenario (added 2026-11-16, offline)
Why the old spike scenarios are a poor model of a sale:
- **Load far past the host knee.** 1000-10000 users, with throughput flat at about 140-230 rps.
- **Instant spawns.** Spawn rate 400-10000/s, i.e. a square wave.
- **Fixed browse-heavy mix.** One mix throughout, one endless session per user, carts that only grow.

**recommendationservice throttling, checked against autoscale-stability timelines** (131 runs, median per second):

| mode | users | replicas | CFS throttled share | usage / request | rps |
|---|---|---|---|---|---|
| cpu | 201-600 | 1 | 0.38 | 0.30 | 52 |
| cpu | > 600 | 1 | 0.72 | 0.52 | 70 |
| none | > 600 | 1 | 0.80 | 0.58 | 61 |

- ~~Heavily throttled at its 200m limit, yet the CPU HPA never scaled it: a bottleneck that CPU
  HPA cannot see.~~ **Retracted 2026-11-17 (analysis/eda.py, section D):** the low usage was
  an availability failure, not a hidden signal. recommendationservice had **0 ready pods** for
  25 % (none) / 29 % (memory) / 5 % (cpu) / 0 % (fixed10) of loaded seconds. Mechanism
  (inference): Python gRPC server with a 10-thread pool; the gRPC liveness probe (1 s timeout)
  queues behind throttled requests -> kill -> CrashLoopBackOff. Throttling already starts at
  ~40-50 % of the limit, well above the HPA target (25 % of the limit), so the CPU signal is early enough.
- `fixed10` removed the throttling (all services < 0.02) but not the latency, so beyond the knee
  the host is the limit.

**New:** `scenarios/black_sale.env`, generated by `tools/make_blacksale.py --knee N`.

Profile (fractions of the calibrated knee, linear ramps):

| time (s) | users (× knee) | event |
|---|---|---|
| 0-180 | 0.30 | normal |
| 180-480 | ramps to 0.55, holds | presale |
| 480-510 | 0.55 → 1.25 in 30 s | doors open |
| 510-690 | 1.25 | peak |
| 690-870 | decays to 0.85 | |
| 870-900 | rises to 1.10 | flash-deal second wave |
| 900-1020 | 1.10 | |
| 1020-1260 | down to 0.45 | aftermath |

21 min of measurement. With the placeholder knee of 450, it peaks at 562 users.

`locust/blacksale_locustfile.py` (same endpoints and bodies as upstream):
- Phase-dependent mix: sale has cart writes at 44% of actions (normal 16%) and checkout at 14.6%
  (normal 5.3%); recommendation stays loaded at 84-93%.
- Session churn: a geometric session of mean ~12 actions, then a new visitor (new session and cart).
- 50% of product picks go to 2 "deal" products during the sale.

The mix weights are assumptions, not measured. It plugs into `run-experiment.sh` unchanged:
`LOCUSTFILE` and `STAGES` come from the scenario file.

## Session 2026-11-17 (user said go)
- Found Boutique Deployments deleted from `default` (Services + 6 stale memory HPAs left).
  With user approval: deleted the stale HPAs, re-applied `release/kubernetes-manifests.yaml`
  (v0.10.7) to `default` (namespace has `linkerd.io/inject: enabled`; all pods 2/2). `fairvpa*`
  not touched.
- Check 2 done: `client_id` present as `<sa>.default.serviceaccount.identity.linkerd.cluster.local`.
- Check 3 done: ingress not meshed (frontend <- empty client_id). **Kubelet probes also give
  empty client_id on every service** -> `linkerd_promql` now keeps empty client_id only for
  frontend in per-caller queries (deviation, verified live: edges = frontend fan-out,
  recommendation -> productcatalog, unknown -> frontend).
- Check 4 (Prometheus from pods) still open: needs a test pod, not done during the run.
- Calibration run `boutique-knee_calib-none-20261116T201457Z-r1` (mode none, 10 services,
  normal mix + churn). Report: `tools/knee_report.py <dir>`.

  | users | rps | p95 ms | frontend throttle | recommendation throttle |
  |---|---|---|---|---|
  | 100 | 26 | 18 | 0.01 | 0.00 |
  | 200 | 51 | 68 | 0.21 | 0.01 |
  | 300 | 75 | 120 | 0.62 | 0.08 |
  | 450 | 108 | 530 | 0.91 | 0.53 |
  | 600 | 138 | 970 | 0.92 | 0.88 |
  | 800 | 163 | 1400 | 1.00 | 1.00 |
  | 1000 | invalid: recommendationservice restarted 5x (liveness probe timeout under throttling) | | | |

  - Pre-set knee rule (p95 > 2x first stage) fired at 200 users -> 100. Rejected: the first
    stage's p95 (18 ms) is so low that 68 ms counts as a "knee" while it is far inside the SLO.
    **Used instead: SLO knee = users where p95 crosses 200 ms = ~330 (linear between 300 and
    450).** Capacity (rps/user drops) only starts at ~800 users, ~160 rps.
  - Bottleneck order: **frontend throttles first** (0.21 at 200, 0.62 at 300), then
    recommendationservice (0.53 at 450), then currencyservice (~0.18). All at the 200m limit, 1 replica.
  - `black_sale.env` regenerated with `--knee 330` (peak 412 users). `knee_*.env` still placeholders.
- Run `boutique-black_sale-cpu-20261116T210602Z-r1`: mode cpu, 10 services, HPA min 1 / max 4
  (bottleneck.env bounds passed by env: the scenario takes PRELOAD_ENV, so bottleneck.env is
  not loaded by run-experiment.sh). No ResourceQuota (plain set-autoscale.sh).
  - Errors 0.05 %. **Correction:** recommendationservice restarted 4x during the peak
    (559-589 s); the restarted pods were removed at scale-down, so a later `get pods` hid it. Stage p95: 17-23 ms before the sale, 520 ms doors-open,
    200 ms peak, 70-120 ms second wave, 26 ms after.
  - Share of seconds with p95 > 200 ms: 57 % in 480-690 s (doors + peak), 19 % overall.
  - CPU HPA DID scale recommendationservice here (2 already at presale, 4 by t=600), unlike
    the old 6-service runs. The old "blind spot" did not reproduce at this load. Its lag:
    the doors open at 480 s; frontend/currency reach max at 540, recommendation/productcatalog at 600.
    Ends at max 4 on four services, 24 pods. -> with a budget below 24, which service gets
    the pods becomes the question (good for P5).
  - Per-second p95 is noisy at low rps (10 % of pre-sale seconds > 200 ms with median 20 ms):
    compute the violation ratio over a 1-min window (ScalerEval style), not per second.

- 2026-11-17 offline analysis (`analysis/eda.py`, `analysis/viz_autoscale.py`, report artifact
  https://claude.ai/artifact/CsFMTpkvK1YG8v7KS4ycyS). ~~To-do: redis-cart not in the collected
  metrics~~ done: `queries/bottleneck-metrics.env` collects redis-cart (and scaler-*) containers.
- **Provenance gap:** a result's `experiment.env` is a copy of the config file, not the effective
  env (black_sale-cpu r1 says HPA_MAX=10 / 6 services; applied: max 4 / 10 services). Until the
  harness dumps the effective env, figures label the scaler from `hpa.yaml` /
  `scale_actions.csv` (`analysis/viz_autoscale.py:scaler_label`). Fix in P2 step 4.

- 2026-11-17 22:40-22:51Z (host idle, user said go; every change in `ops/OPS_LOG.md`, undo with
  `ops/revert.sh`):
  - Check 4 done: pods reach Prometheus via the sslip.io name and via
    `monitoring-kube-prometheus-prometheus.monitoring.svc:9090` (same server).
  - Images built (`scripts/build-images.sh`) and loaded into all nodes. Deviations from upstream
    pins: joblib 1.1.0 -> 1.1.1 (upstream pins unsatisfiable with scikit-learn 1.2.1);
    typing-extensions from PyPI + torch `--no-deps` (PyTorch index wheel metadata rejected);
    `libgomp1` added for geatpy. Models not baked in yet (P3).
  - KEDA v2.21.0 installed (ns `keda`, ~4m CPU idle).
  - Smoke tests passed: keda-latency (ScaledObjects Ready, query 0.9 ms vs 200 target, quota
    enforced) and controller `random` (wrapper -> guard -> RBAC scale patch -> action log).
  - Bug fixed: `set-autoscale-ext.sh stop` left RBAC and controller-chosen replicas.
  - Harness: user chose a **separate runner** (autoscale-stability untouched).
    `scripts/run-bottleneck.sh <scenario> <mode>`: env precedence caller > scenario >
    bottleneck.env > experiment.env; results in `bottleneck-scaling/results/`; writes
    `effective.env` (value + source of every setting); saves hpa.yaml, scaledobjects.yaml,
    resourcequota.yaml, controller `scale_actions.csv` + `controller.log`; metrics from
    `queries/bottleneck-metrics.env` (adds redis-cart and scaler-* containers); runs `stop` after
    cool-down. Smoke-tested 23:11Z with mode random (result in `results/_smoke/`, not data).
  - Known pre-existing gap: HOST_CPU_BUSY / HOST_*_PSI return no data (node-exporter query),
    same in the old campaign.

- Run `boutique-black_sale-microscaler-20261117T000315Z-r1` (MicroScaler as released, budget 25,
  replicas 1-4). vs CPU HPA run: 1-min SLO misses in sale 8/9 vs 2/9; steady-peak p95 1000 vs
  150 ms; first scale-up 216 vs 49 s after doors open; pod·s 16,682 vs 23,302; errors 0.24 vs 0.05 %.
  It scaled the services whose own p90 > SLO (frontend, recommendation, cart, checkout), never
  currency/productcatalog. **Caveat:** every BO thread crashed (9x) at its first model-based step:
  MicroScaler passes a zero-width `index` dimension; bayes_opt 1.2.0 + scipy 1.8.1 (upstream pins)
  raise IndexError in `acq_max`. So actuation = BO's 5 random initial probes per abnormal service,
  then nothing -> up/down thrash. A fair MicroScaler needs the fixed dimension removed (closure per
  service): a deviation to decide on. ~~Pod counts include the controller pod~~ (fixed: pods now
  = 10 scaled services only).
  Re-scored 2026-11-21 with the p90 SLO: violating requests in sale 22 % (cpu) vs 90 %
  (microscaler), whole run 15 % vs 58 %; steady-peak p90 110 vs 810 ms; service pod-s 22,051 vs
  14,180. Same conclusion. Both runs are pre-decision (upstream probes, budget 25 / none,
  different harnesses): indicative only, not P5 data.

- **2026-11-21 batch** (user: "go for all"), black_sale, seed 20261121, order cpu:2 microscaler:1
  none:2 cpu:3 keda-latency:1 microscaler-fixed:1 none:3 (`results/_batch-20261121-all.log`).
  The 11-17 microscaler run (budget 25, upstream probes) is pre-decision, not P5 data.
- **2026-11-21 baselines on the new runner** (tolerant probes, budget 20, quota 21; first runs
  under the fixed decisions = P2 step 7, black_sale only, r1):
  | | none | cpu (budget 20) |
  |---|---|---|
  | sale: violating requests (windows) | 100 % (9/9) | 10 % (1/9) |
  | whole run | 73 % | 6.9 % |
  | steady-peak p90 / p95 | 430 / 500 ms | 100 / 120 ms |
  | service pods mean / max, pod-s | 10 / 10, 12,560 | 16.2 / 20, 20,283 |
  | rec restarts / zero-ready s | 0 / 0 | 0 / 0 |
  | errors | 0.026 % | 0.026 % |
  - **The budget binds:** cpu sat at 20 pods for 566 s (from t=558 s, 78 s after doors open),
    30 `exceeded quota` events. Reached frontend 4, currency 4, recommendation 3,
    productcatalog 3, cart 2 (old unbudgeted run: 4/4/4/4/3).
  - **Tolerant probes removed the restarts** (old cpu run: 4 recommendation restarts). cpu with
    budget 20 did better than the old unbudgeted run (6.9 % vs 15.2 %), so the old run's misses
    were partly probe kills, not capacity. Old runs stay out of the comparison.
  - Pre-existing empty query: FRONTEND_CPU_THROTTLED (all runs) - fix the query before P5.

- **2026-11-21 batch results** (black_sale, budget 20, tolerant probes; `analysis/out/batch_20261121_black_sale.csv`):
  | mode | n | sale viol. (median, range) | whole run | steady-peak p90 | pods mean | pod-s |
  |---|---|---|---|---|---|---|
  | none | 3 | 100 % | 73 % (70-73) | 580 ms (430-1500) | 10 | 12,560 |
  | cpu | 3 | 24 % (10-24) | 16 % (7-16) | 200 ms (100-220) | 16.4 | 20,476 |
  | keda-latency | 1 | 89 % | 59 % | 220 ms (flash 1.2 s) | 14.2 | 17,785 |
  | microscaler (as released) | 1 | 90 % | 59 % | 910 ms | 12.0 | 15,044 |
  | microscaler-fixed | 1 | 100 % | 72 % | 390 ms | 13.3 | 16,640 |
  - cpu r1 (7 %) was the best of three; r2/r3 16 %. Report the median, not r1.
  - none spread at peak (430-1500 ms): 412 users is past frontend's 1-replica saturation
    (~352 users, operational laws), where p90 is steep; host load was the same in all three.
  - No recommendationservice restarts in any run (tolerant probes).
  - cpu r2 "first scale-up 1 s": already scaling at the end of presale; metric counts the first
    increase above the last-30-s pre-sale max.

## Additions 2026-11-22 (implemented offline; runs need go)
Why: the 11-21 batch shows the budget binds and the scalers differ mainly in **where** pods go
(KEDA put 8 of 10 extra pods on cart/checkout; CPU HPA on frontend/currency/rec/productcatalog)
and **when** (MicroScaler probes by live actuation). These additions separate placement from
timing and check the threshold choices, so the comparison is interpretable before P3/P5.

| # | mode | what it answers | status |
|---|---|---|---|
| A1 | `microscaler-fixscore` | MicroScaler with BO crash fix **and** score fix (deviation 2: score the scaled service; upstream returns the first service in the dict, adservice). Does BO help once it optimises the right thing? Also: upstream busy-wait replaced by a 1 s sleep (same condition) | code done, image rebuild after the batch |
| A2 | `alloc` | static operational-law placement, 20 pods all the time (fe 4, currency 4, rec 3, productcatalog 2, ad 2, rest 1; greedy on V*D/(n*limit)). Reference: how good is the *right placement with zero lag*? Upper bound on latency at this budget, worst case for pod-s | done |
| A3 | `fixed2` | uniform static 2 per service = 20 pods. With A2: value of placement at equal pod count and zero lag | exists (autoscale-stability mode) |
| A4 | `keda-slo` | KEDA with every target = SLO 200 ms (MicroScaler's detector rule). Is KEDA's poor result the target rule (cart/checkout 10/34 ms) or the method? | done |
| A5 | `showar` | PBScaler repo's SHOWAR, as released: PID on per-service p90, 15 s, parents before children. Quirk kept: compares the PID *output* to SLO x 1.1, so scale-up needs p90 > ~860 ms until the integral builds | ready (image as is); not run yet |
| A6 | `random` | random placement under the same budget: dynamic, placement-agnostic control | ready |
| A7 | replicates | r2, r3 of keda-latency, microscaler (3 variants), alloc, fixed2, keda-slo, showar, random -> 3 per mode on black_sale | |
| A8 | other scenarios | knee_step / knee_burst / knee_periodic: **levels still placeholders**, proposal step 100/250/400/250/100, burst 100->450, periodic 100<->400 (needs user OK) | open |
| A9 | P3 critical path | PBScaler RandomForest + DeepScaler need training runs (mode `random` under the knee scenarios; never reused for evaluation). The study question is about these two; everything above is context | open |
| A10 | query fix | `FRONTEND_CPU_THROTTLED` empty in every run: this cAdvisor has no `..._throttled_seconds_total`; now the throttled-period share (same as THROTTLE_RATIO_BY_DEPLOY), verified live 0.16 | done |

Cost: one black_sale run ~25 min. A1-A6 once = 6 runs ~2.5 h; A7 to 3 replicates for all
11 modes = ~22 more runs ~9 h; A8 x 11 modes x 3 ~ 99 runs ~ 35 h (choose a subset).

## Phase 1 result (black_sale r1, 2026-11-22; `analysis/out/black_sale_all_runs.csv`)
Whole-run violating-request share (median where n>1): cpu 16 % (n=3), alloc 16.5 %, fixed2 40 %,
random 57 %, showar 59 %, microscaler 59 %, keda-latency 59 %, keda-slo 66 %, microscaler-fixscore
68 %, microscaler-fixed 72 %, none 73 % (n=3).
- **Every per-service-latency scaler (keda x2, showar, microscaler x3) leaves currencyservice and
  productcatalogservice at 1 replica.** Their own server p90 stays ~1-2 ms while they are CPU-
  throttled (operational laws: currency is the 2nd bottleneck), so a latency trigger never fires;
  their slowness shows up in the callers' (frontend's) latency. CPU HPA scales them.
- keda-slo (all targets 200 ms) is no better than keda-latency: the target rule is not the cause.
- alloc = cpu with 18 % more pods; best flash-crowd p90 (130 ms, zero lag) but worse steady peak.
- Fixing MicroScaler's BO crash / score did not help: probing by live actuation is the problem.
- Implication for PBScaler/DeepScaler: the test is whether dependency-aware scalers find the
  throttled callees that per-service latency misses.

## Phase 6 result: knee scenarios, r1 each (2026-11-22)
Whole-run violating-request share (n=1 per cell, indicative only):
| mode | knee_step | knee_burst | knee_periodic |
|---|---|---|---|
| none | 0.36 | 0.72 | 0.70 |
| cpu | 0.00 | 0.43 | 0.17 |
| keda-latency | 0.33 | 0.42 | 0.43 |
| alloc | 0.00 | 0.16 | 0.09 |
| pbscaler | 0.24 | 0.73 | 0.34 |
| deepscaler | 0.09 | 0.00 | 0.15 |
- pbscaler never scaled currency/productcatalog in any scenario (same mechanism as black_sale).
- deepscaler scaled currency to 4 in all three knee scenarios (never on black_sale): the normal
  mix resembles its teachers' training data more than the sale mix does.
- Sudden load (burst) is where reaction lag shows: cpu 0.43 vs pre-placed alloc 0.16.

## Phase 5 result: 3 replicates per mode on black_sale (2026-11-22; CORRECTS phase 1/4 notes)
Whole-run violating-request share, median (min-max), n=3 each:
cpu 0.16 (0.07-0.16) | alloc 0.17 (0.14-0.31) | keda-latency 0.36 (0.35-0.59) | fixed2 0.39 |
deepscaler 0.47 (0.29-0.49) | keda-slo 0.57 | microscaler 0.59 | pbscaler 0.60 | microscaler-fixscore
0.65 | random 0.70 | showar 0.71 | microscaler-fixed 0.71 | none 0.73.
Corrections to single-run notes above:
- **keda-latency r1 (59 %) was its worst run.** r2/r3 scaled currencyservice to 4 (its 10 ms target
  was crossed) and scored 35-36 %. So "every per-service-latency scaler leaves currency at 1" is
  wrong as stated: it holds for keda-slo, showar, microscaler x3 and pbscaler (all 3 runs each),
  not for keda-latency with low leaf targets. Revised claim: a latency trigger reaches a throttled
  leaf only if its threshold is near the leaf's own ms-scale latency; with SLO-level thresholds
  (keda-slo, showar, microscaler, pbscaler's abnormal-call rule) it never does.
- **"keda-slo no better than keda-latency" was wrong**: medians 0.57 vs 0.36. The target rule
  matters, through exactly that mechanism.
- **deepscaler r1 (29.5 %) was its best run**; median 0.47. Placement varies run to run
  (productcatalog 1/2/4), currency 1 in all three.
- Placement of the two best (cpu, alloc) is the same shape: currency 4, frontend 4, rec 3,
  productcatalog 2-3, cart/checkout 1.

## Phases 3-4 result (2026-11-22)
- P3 models: PBScaler RF 1,734 rows (62 % SLO-ok), test acc 0.86, violation recall 0.75, AUC 0.83.
  DeepScaler 327 windows, 10 s CPU training; test MAE 0.124 pods **vs persistence 0.078**: the
  model is worse than "keep current replicas" -> data-limited (3 teacher runs).
- pbscaler black_sale r1: whole run 60 %, sale 90 %, pods 13.8. Same blind spot (currency,
  productcatalog = 1). Mechanism (code, PBScaler.py `get_abnormal_calls`/`root_analysis`): the
  abnormal subgraph is built only from calls with latency > SLO x (1 + ALPHA/2); calls into the
  throttled leaves are 1-2 ms, so they never enter the PageRank graph. Upstream quirk kept:
  `svc_counts[root] + 1 < max_num` -> PBScaler's effective max is 3, not 4.
- deepscaler black_sale r1: whole run 29.5 %, sale 44 %, steady-peak p90 200 ms, pods 15.6, only 9
  replica changes. 2nd-best dynamic scaler. Placement frontend 4 / rec 4 / checkout 4 (teacher
  mix: cpu + keda), currency/productcatalog 1. Smoke run at 30-60 users flapped frontend 1<->2
  (our rounding threshold in run_deepscaler.py); not seen at sale load.
- Candidate follow-ups (not queued): more DeepScaler teacher runs; DeepScaler rounding hysteresis
  variant; PBScaler variant with the max-1 off-by-one fixed.

## Queue 2026-11-22 (user: "go for all", P3 and the other autoscalers included)
`scripts/run-queue.sh` (log `results/_queue-20261122.log`; resume `run-queue.sh <phase>`):
| phase | content | runs |
|---|---|---|
| 1 | microscaler-fixscore, alloc, fixed2, keda-slo, showar, random on black_sale r1 | 6 |
| 2 | **P3 training runs** on `scenarios/train_mix.env` (100-500 users, all 4 mix phases, 24 min): random x3 (PBScaler-style random configs), cpu x2 + keda-latency x1 (DeepScaler teachers) | 6 |
| 3 | `scripts/p3-train.sh`: PBScaler RF on all 6 training runs (5 s rows; upstream data_loader, RandomForestClassifier defaults, seed 20; trained in the image = runtime scikit-learn); DeepScaler on the 3 teacher runs (30 s steps, 3 phase-shifted samplings per run at 0/10/20 s, 12-step windows, 70/15/15 split, upstream AdapGLTrainer, 5 epochs x 5 iters, CPU); build-images.sh all; offline load test; **gate**: smoke run of pbscaler and deepscaler on the cluster (fails on any Traceback) | 2 smoke |
| 4 | pbscaler, deepscaler on black_sale r1 | 2 |
| 5 | r2, r3 for keda-latency, microscaler x3, alloc, fixed2, keda-slo, showar, random, pbscaler, deepscaler | 22 |
| 6 | knee_step / knee_burst / knee_periodic x {none, cpu, keda-latency, alloc, pbscaler, deepscaler} r1 | 18 |
Training drivers (`tools/train_pbscaler.py`, `tools/train_deepscaler.py`) replace only upstream
`__main__` / data preparation; deviations listed in their docstrings (DeepScaler: upstream
main.py never fits its scaler for `train.npz`; windows built per run). Both pipelines smoke-tested
offline on one evaluation run's data (models discarded). **Known limitation:** DeepScaler data
is small (3 teacher runs ~ 3 x 3 x 36 windows); the report compares against the persistence
baseline (next replicas = current).
Knee scenario levels fixed (were placeholders and used the old default locustfile): step
100/250/400/250/100, burst 100->450 in 30 s, periodic 100<->400 (6-min period); blacksale
locustfile, normal mix, session churn.

## Queue 2026-11-23 (user: "go" on the follow-ups)
`scripts/run-queue2.sh` (log `results/_queue2-20261123.log`; resume `run-queue2.sh <phase>`; OPS #12):
| phase | content | runs |
|---|---|---|
| 1 | rebuild pbscaler image (wrapper only) + smoke `pbscaler-fixcap` (gate) | 1 smoke |
| 2 | pbscaler-fixcap on black_sale r1-r3 | 3 |
| 3 | DeepScaler teacher runs on train_mix: cpu r3-r5, keda-latency r2-r3 (8 teacher runs in total) | 5 |
| 4 | `P3_ONLY=deepscaler P3_MODELS=models/v2 P3_BUILD=deepscaler2 p3-train.sh`: same driver and hyper-parameters (5 epochs x 5 iters), only more data; image `bottleneck/deepscaler:1dd4e33-m2`; smoke `deepscaler2` (gate) | 1 smoke |
| 5 | deepscaler2 on black_sale + knee_step/burst/periodic, r1-r3 each | 12 |
| 6 | knee replicates: none, cpu, keda-latency, alloc, pbscaler, deepscaler r2-r3 + pbscaler-fixcap r1-r3, per knee scenario | 45 |
**Re-ordered into `scripts/run-queue3.sh` (OPS #14), finished 2026-11-23T19:12:35Z.** Results (all n = 3,
medians; full tables in analysis/out/report/, deck presentation/campaign-report.pptx):
- DeepScaler v2 (872 windows, test MAE 0.094 vs persistence 0.085): black_sale 0.38 (0.22-0.39) vs v1 0.47;
  never scales currency on black_sale.
- knee_step: cpu 0.00, alloc 0.00, deepscaler 0.09, deepscaler2 0.09, pbscaler 0.24, keda-latency 0.27,
  pbscaler-fixcap 0.42, none 0.48.
- knee_burst: alloc 0.15, deepscaler2 0.27, deepscaler 0.28, keda-latency 0.42, cpu 0.43, pbscaler /
  pbscaler-fixcap / none 0.72-0.73. DeepScaler runs holding currency 2 before the burst: 0.00-0.27;
  holding 1: 0.28-0.73 (analysis/out/report/burst_per_run.csv). Pre-placement, varying run to run.
- knee_periodic: cpu 0.08, alloc 0.09, deepscaler 0.15, deepscaler2 0.17, pbscaler 0.34, keda-latency 0.43,
  pbscaler-fixcap 0.48, none 0.69.
- PBScaler (both versions) never scales currency on any scenario.
**Deviation 3 (mode `pbscaler-fixcap`, `run_pbscaler._fix_pbscaler_cap`):** upstream
`root_analysis` keeps a root only if `svc_counts[root] + 1 < max_num`, so no service ever gets its
4th replica (choose_action already bounds the GA by [r+1, max_num] for r < max_num). Fixed to
`svc_counts[root] < max_num`; nothing else changed (same RF model, same TopoRank, same GA). Offline
check: counts {a:3, b:4, c:1} -> roots [a, c] (upstream: [c]). Question it answers: is PBScaler's
deficit the cap, or the latency-only signal that never sees currency/productcatalog?
**Deviation 3, second half (2026-11-23):** the first fixcap black_sale run crashed at its first
scale-out: a root at max_num-1 gives the GA a zero-width range [4, 4], which geatpy rejects. So the
upstream `+1` also hid a GA limitation. Fix: such roots have one feasible value and are set to
max_num directly; the GA optimises the remaining roots with upstream's fitness evaluated on the full
action (pinned values in the predictor input and in the cost term). Scale-in unchanged. Offline test
with the real GA + RF: {fe:3, cur:1} -> {fe:4, cur:2}; {fe:3} -> {fe:4}; reduce unchanged. Both
crashed runs moved to `results/_invalid/`. A scan of every earlier controller.log found no other
crash than MicroScaler-as-released's known BO-thread crashes, so earlier results stand.
`run-batch.sh` now fails a run whose controller.log has a Traceback (except mode microscaler).

### Result: pbscaler-fixcap, black_sale r1-r3 (2026-11-22 UTC, no controller crash)
| run | score | mean pods | max fe / rec / cur / pc / cart / checkout |
|---|---|---|---|
| r1 | 0.668 | 15.5 | 4 / 3 / 1 / 1 / 3 / 4 |
| r2 | 0.668 | 16.4 | 4 / 3 / 1 / 1 / 3 / 4 |
| r3 | 0.604 | 15.5 | 4 / 4 / 1 / 1 / 3 / 3 |
Median 0.67 vs PBScaler as released 0.60 (0.53-0.61): fixing the cap does not help. With the cap
gone PBScaler reaches 4 replicas and hits the 20-pod budget (r3: checkout 3->4 refused 17x by the
guard), but spends it on frontend / recommendation / cart / checkout and never on currency or
productcatalog. The deficit is the latency-only root-cause signal, not the cap.
**DeepScaler v2:** v1 model, v1 image and `deepscaler` mode untouched, so phase 6 deepscaler runs
are true replicates of 2026-11-22 r1. `deepscaler2` = same code, model trained on 8 teacher runs.
Scoring for all finished runs: `analysis/campaign_summary.py` -> `analysis/out/campaign_by_mode.csv`,
`analysis/figs/campaign_<scenario>.png` (excludes runs before the 2026-11-21 settings). Deck
refreshed: `presentation/progress-report-2026-11-23.pptx` (17 Nov deck kept).
Correction (2026-11-23): PBScaler never scaled currency in its **6** evaluation runs (3 black_sale + 3
knee), not 12 as said in chat; it did take cartservice to 3.

## Open checks
1. **Namespace: resolved** - `default`, which holds only Boutique (the other session uses
   `fairvpa*` / `fairrec`), so the ResourceQuota affects nobody else. Re-check before each block.
2-4. Done 2026-11-17 (client_id present; ingress not meshed; Prometheus reachable from pods).

## Phases
- **P2 - setup + calibration (cluster, needs go):**
  1. open checks 1-4
  2. create the venv / build images (heavy CPU, only when the host is idle) and run `kind load`
  3. install KEDA
  4. ~~hook in `run-experiment.sh`~~ replaced by `scripts/run-bottleneck.sh` (done)
  5. calibrate the knee with mode `none` on all 10 services (done: SLO knee ~330 users)
  6. fix the user levels (**open**: knee_* still placeholders; proposal step 100/250/400/250/100,
     burst 100->450, periodic 100<->400), `GLOBAL_MAX_PODS` (done: 20), KEDA targets (done
     2026-11-21, see Decisions)
  7. run new baselines (`none`, `cpu`) on the new runner with tolerant probes + budget 20, not
     mixed with the old runs (**next**)
- **MicroScaler decision: done 2026-11-21** (both variants, see Decisions).
- **P3 - training data:**
  - PBScaler: random replica configs under the knee scenarios -> `collect_training.py pbscaler`
    -> train the RandomForest (upstream script).
  - DeepScaler: the teacher run. Proposal: `keda-latency` and `cpu` runs over all scenarios, so it
    learns an SLO-respecting policy and adds look-ahead. Train on CPU with
    `deepscaler_model.yaml` and log the training time.
  - Training runs are never reused as evaluation runs.
  - **Limit to state in the paper:** DeepScaler learns y_t = x_{t+1} from its teacher, so with a
    cpu/keda teacher it can at best add look-ahead, not better placement. Alternative teacher:
    the best placements found in P4 (oracle-like). Decide before collecting.
- **P4 - bottleneck ground truth:**
  - `inject-bottleneck.sh cpu <svc> <m>` for 2-3 services: did the scaler scale `<svc>` first,
    and how long did that take? Replicas added elsewhere count as waste.
  - `inject-bottleneck.sh latency`: a good scaler adds nothing.
- **P5 - main comparison:**
  - modes {cpu, keda-latency, pbscaler, deepscaler} plus extras, across the knee scenarios,
    3-5 replicates in random order
  - metrics: SLO violation ratio at 100/200/500 ms, p95, throughput CV, replica-seconds,
    time at the budget limit, controller CPU
  - reporting: median and range over replicates per (mode, scenario); run order randomised and
    logged; each run's `host-monitor.csv` checked for co-tenant load (reject the run if the host
    was not idle)
- **Time budget:** one black_sale run ~30 min with settle/warm-up/cool-down; knee_* ~20-25 min.
  P5 at 6 modes x 4 scenarios x 3 = 72 runs ~ 30-36 h of idle host, plus P3 training runs
  (PBScaler random configs, DeepScaler teacher) and P4. Schedule in blocks the host owner approves.

## Rules
- Mistakes and wrong assumptions from this study are recorded in `../../../LESSONS.md` (ITS/CC root); read it before new runs or claims, and add to it (or bump `Recurrences`) when one happens again.
- No run while another experiment is running on this host (check `ListAgents`, ask the user).
- One machine per comparison (autoscale-stability README rule).
- Never edit `cloud2023/`. autoscale-stability files stay untouched (user chose a separate
  runner; it has uncommitted user changes); its tools are reused read-only.
- Never touch `fairvpa*` / `fairrec`. Every cluster change goes into `ops/OPS_LOG.md`;
  `ops/revert.sh` undoes all of them.
- Every deviation from upstream is listed above. New deviations go into this file.
