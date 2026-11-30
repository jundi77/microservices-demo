# Pattern-aware, dependency-aware controller: RQ2 evidence, design, 30-minute plan

Status 2026-11-30: **controller built and tested offline; image `bottleneck/patternscaler:v1`
built locally, NOT loaded into the kind nodes; nothing run on the cluster.** Steps 4a.1–4a.4 done
(results in section 5). Next: the 30-minute cluster window (4b), only on the user's go.
Rules: `../../../LESSONS.md` (checklist), `PLAN.md` decisions of 2026-11-21 (20-pod budget,
tolerant probes, primary SLO = client p90 ≤ 200 ms per 1-min window) apply unchanged, so the new
mode is comparable with the 117 existing runs.

---

## 1. RQ2 on existing data (done)

Script: `analysis/rq2_features.py` (commented; re-run with
`cd analysis && ../.venv-report/bin/python rq2_features.py`). Outputs: `analysis/out/rq2/`
(`windows.csv`, `auc.csv`, `auc_service.csv`, `README.md`).

**Set-up.** 117 valid runs, 2168 one-minute windows, 538 violating (client p90 > 200 ms).
Each feature is something a controller can read at run time (client latency is the label, never a
feature). Score = single-feature ROC AUC (0.5 = no information) with a 95 % bootstrap interval
that resamples whole runs. Three settings:

- *concurrent*: features of minute t vs violation in minute t (does the signal see it?)
- *leading*: features of minute t vs violation in minute t+1
- *onset*: leading, restricted to minutes that are still OK now (warning **before** the first bad
  minute: the case a proactive scaler exists for). 1516 windows, 174 onsets.

Naive baseline (LESSONS L-C4): *persistence* = "next minute like this one".

| feature | concurrent | leading | onset |
|---|---|---|---|
| `rps_per_pod` (frontend RPS / ready pods) | 0.948 | **0.832** | **0.696** [0.665, 0.728] |
| `cpu_util_max` (max CPU / request) | 0.907 | 0.795 | 0.677 [0.638, 0.715] |
| `throttle_max` (max CFS throttle ratio) | 0.930 | 0.809 | 0.671 [0.628, 0.710] |
| `rps_trend` (RPS change vs previous minute) | 0.664 | 0.704 | 0.668 [0.630, 0.707] |
| `throttle_mean` | 0.952 | 0.821 | 0.664 |
| `p95_frontend_mesh` (Linkerd) | 0.970 | 0.813 | 0.629 |
| `rps_frontend` | 0.886 | 0.758 | 0.620 |
| `p95_backend_max` (Linkerd, max of 9 backends) | 0.948 | 0.797 | 0.617 |
| `host_cpu_busy` (/proc) | 0.831 | 0.718 | 0.604 |
| `host_load1` | 0.724 | 0.618 | 0.518 |
| `pods_total` | 0.456 | 0.402 | 0.395 |
| persistence (baseline) | – | 0.782 | 0.500 (by construction) |

What the data shows:

1. **Every signal sees a violation while it happens** (concurrent AUC 0.83–0.97), so detection
   is easy. Warning ahead is not: at onset the best single signal reaches AUC ≈ 0.70.
2. **Leading prediction barely beats persistence.** Persistence alone gives 0.782; the best feature
   0.832. Most of the "prediction" is "it is already bad".
3. **At onset, load per capacity and saturation beat latency.** `rps_per_pod`, `cpu_util_max`,
   `throttle_max` and `rps_trend` (0.67–0.70) rank above mesh latency (0.62–0.63). Latency moves
   only once the queue has built up. This matches the literature (Seer: utilisation and latency
   weaker than queue signals; Autothrottle: throttle counts track p99) and is one plausible reading
   of why PBScaler, which triggers on edge p90, never scaled currencyservice (a hypothesis, not
   tested here).
4. **Per service, at onset:** throttle ratio of frontend 0.654 and currencyservice 0.654, then
   recommendationservice 0.625. Throttle of adservice, emailservice, shippingservice, checkout,
   cart, payment ≈ 0.47–0.52 (no information). So only three services' throttle carries warning.
5. **On knee_periodic, levels warn poorly and only the trend warns** (48 onsets in 24 runs):
   RPS trend 0.770 [0.718, 0.830]; load per pod, throttle and CPU 0.58–0.61; mesh latency
   0.51–0.53; frontend RPS level 0.44. *Corrected 2026-11-30: an earlier version said "0.44–0.61
   for all pooled features", computed on a subset that left out RPS trend (LESSONS L-A3).* What
   warns is the load *starting to rise*; a period detector turns that into a warning one period
   ahead instead of one ramp ahead, i.e. RQ1.
6. Host CPU PSI exists in only 2 of 117 runs (metric missing, LESSONS L-D2), so it is not tested.

Limits: observational (modes that scale more have more pods and fewer violations, so features are
partly confounded with the mode); cAdvisor and kube-state-metrics are scraped every 30 s, so a
1-minute mean rests on about 2 samples; single host.

**Answer to RQ2 for the deck:** detection features: mesh p95 and throttle ratio; *early-warning*
features: load per pod, max CPU utilisation, max throttle ratio and RPS trend; latency is the
weakest early warning. The traversal should rank services by throttle ratio, and only frontend,
currencyservice and recommendationservice carry signal in this workload.

---

## 2. Forecaster choice (RQ1): seasonal-naive with autocorrelation period detection

Requirement from the user: easy to implement and to present, and works well first.

**Method (two steps, re-run every 5 s on the last 20 min of frontend RPS):**

1. *Find the period.* Autocorrelation of the (mean-removed) RPS series over lags 60–600 s. If the
   highest peak is above a threshold, period P = that lag; otherwise "no pattern".
2. *Forecast.* Seasonal-naive: expected RPS at t + L = RPS observed at t + L − P (one period ago).
   No pattern → persistence (RPS now). Pad the forecast by the recent forecast error (p90 of the
   last N absolute errors), as CloudScale does, so the margin calibrates itself.

L = lead time = time a new pod needs to become ready. Measured on the existing CPU-HPA runs
(83 scale-ups): decision → ready median **30 s**, p90 **47 s**, max 185 s (resolution limited by
the 30 s kube-state-metrics scrape). Use L = 45 s.

**Why this one:** it is the simplest method that literally "detects and identifies the pattern"
(the period is a number you can show), it has no training phase (so no offline/online drift
problem), and it is cheap enough for a 1 s loop.

Literature support (from `reports/Microservice autoscaling literature review.md`):
- PRESS (Gong et al., CNSM 2010) and CloudScale (Shen et al., SoCC 2011): FFT/repeating-signature
  detection with a fallback, online error padding, < 2 % CPU overhead.
- AHPA (Zhou et al., AAAI 2023): Alibaba's production HPA replacement detects the period first
  (RobustPeriod) and keeps a reactive path for spikes.
- Kim et al. (IEEE CLOUD 2016): no single forecaster wins on all patterns, so the claim must be
  limited to periodic workloads.
- WAC (Ali-Eldin 2013): autocorrelation for periodicity, used to pick the controller.

Research gaps to present (from the review; "not found in our search", not "does not exist"):
- No paper found that compares simple online period detection against offline-trained learners
  (e.g. DeepScaler) on microservice per-service RPS.
- No paper found that combines a period forecast with bottleneck-first placement under a hard
  shared pod budget (all evaluated clusters were 5–60× larger, with per-service caps).
- Our own data: the offline-trained DeepScaler's burst wins came from capacity it happened to
  hold before the burst (PLAN.md, L-A5), not from prediction. A model whose only job is "be ready
  one period later" targets exactly that.

Honest limits to state: seasonal-naive only helps when the load really repeats; a one-off sale
(black_sale) has no period, so there it falls back to persistence + reactive. In an 18-minute,
3-cycle knee_periodic run the period becomes detectable only after about 2 cycles, so **only the
3rd surge can be pre-scaled**.

Optional next step (only if the simple method is not enough): Holt-Winters additive (three
smoothing constants, still easy to present).

---

## 3. Controller design (`scalers/run_patternscaler.py`, mode `patternscaler`)

Fully commented Python, one file, stdlib + `kubernetes` + `requests` (already in the DeepScaler
image). Reuses `linkerd_promql.py` (Linkerd queries, edge filter for probes: L-D5) and
`replica_guard.py` (20-pod budget, priority order).

Loop every 1 s (forecast refresh every 5 s, cAdvisor values change every 30 s):

1. **Read** (Prometheus): frontend RPS (Linkerd inbound), per-service RPS, throttle ratio
   (throttled periods / periods, L-D2), ready replicas, call-graph edges `client → app`.
2. **Forecast** frontend RPS at t + 45 s (section 2). Demand D = max(RPS now, forecast + pad).
3. **Hot set.** A service is hot if its throttle ratio is above θ, or if it is one of the three
   services with signal (frontend, currency, recommendation) and its projected
   `rps_per_pod` at demand D is above its calibrated level. θ and the per-service level are
   calibrated from the existing runs (Youden point on the onset ROC) **before** the run and written
   to `models/patternscaler/thresholds.json` with their source (L-A6).
4. **Traversal (dependency-aware part).** Starting at frontend, walk the Linkerd call graph; when a
   hot service has a hot callee, the callee goes first (downstream before upstream). Reason: in the
   deck's run, frontend had 3 replicas at +45 s while recommendation was ready only at +75 s, so
   scaling the caller first just moved the queue downstream.
5. **Size.** Target replicas for hot service s = ceil(replicas_s × D / RPS_now), capped at
   MAX_REPLICAS; non-hot services drift back to MIN_REPLICAS after a cool-down.
6. **Apply** through `replica_guard` (budget 20, priority = traversal order). Log every decision
   (time, period P, forecast, D, hot set, order, granted/refused) to `controller.log` and a CSV,
   so pre-surge pod counts can be checked (L-A5).

Wiring: add `patternscaler` to `set-autoscale-ext.sh` exactly like `deepscaler` (same controller
template, same CPU cap, `CTRL_PODS=1` so the quota is identical to the other controller modes, L-B1).

Pre-run checks (no cluster): `RENDER_ONLY=1` render and budget check; offline replay of the
forecaster and traversal on recorded `timeline.csv` files (below), including a persistence
baseline (L-C4); a unit test that calls the decision function with a recorded minute where the
hot set is non-empty (L-B4: the smoke test must reach the scale-up code path).

---

## 4. Experiment plan and duration

### 4a. Before the cluster window (no cluster, no host load; my time, not yours)

| step | what | output |
|---|---|---|
| 1 | Offline replay on the 24 knee_periodic + 45 black_sale recorded RPS series: persistence vs seasonal-naive, horizon 45 s. MAE, and "was the 3rd surge predicted ≥ 45 s ahead". This answers RQ1 with data for the forecaster alone. | `analysis/out/rq1_replay/` |
| 2 | Calibrate θ and per-service levels from `out/rq2/windows.csv` | `models/patternscaler/thresholds.json` |
| 3 | Write controller + wiring, unit test of the decision path, `RENDER_ONLY=1` | code + test log |
| 4 | Build the image tag (only the `COPY scalers/` layer changes) | image |

### 4b. Your 30-minute cluster window: one run

Only when the host is idle and you say go.

| min | action |
|---|---|
| 0–3 | load the image into the nodes: `scripts/build-images.sh patternscaler` (without `NO_LOAD`); check host load < 3 (batch rule); `set-probes.sh` is applied by the runner |
| 3–25 | **1 × knee_periodic, mode `patternscaler`** via `scripts/run-batch.sh` (measured wall time of a knee_periodic run: 21.7 min, 15:33:14 → 15:54:55 on 2026-11-23). Watch `controller.log` in minute 1–3: Traceback → stop (L-B2) |
| 25–30 | Validity check (controller alive whole run, no Traceback, scaler removed, quota back), score with `campaign_summary.py` |

What this one run can and cannot show:
- **Can:** that the controller works end to end; the detected period; whether pods were placed
  before the 3rd surge (pre-surge pods vs CPU HPA / alloc / DeepScaler, L-A5); its score next to
  the existing 3 runs per mode on the same scenario.
- **Cannot:** any between-mode claim. n = 1 is a smoke result (L-A1); write "n = 1, indicative".

Not possible in 30 min: knee_burst (16 min) in addition, or any replicate.

### 4c. To make claims later (needs your go and host time)

- 5 runs of `patternscaler` on knee_periodic, and bring CPU HPA and alloc to 5 runs (with n = 3 an
  exact two-sided Mann–Whitney test cannot go below p = 0.10). 5 + 2 × 2 = 9 runs ≈ 3.3 h.
- 3 runs on knee_burst (no period: tests the fallback) ≈ 0.8 h.
- Metrics: campaign SLO (primary), per-cycle violation ratio (cycle 3 vs cycles 1–2 within run),
  pods held 45 s before each surge, pod-seconds.

---

## 5. Results of the offline steps (2026-11-30, no cluster)

### 5a. RQ1 replay (`analysis/rq1_replay.py`, outputs `analysis/out/rq1_replay/`)

The recorded per-second frontend RPS of all 117 valid runs was fed second by second into the
controller's own forecaster code (`scalers/pattern_forecast.py`), forecasting 45 s ahead every 5 s.
"Peak ratio" = forecast made 45 s before a rising ramp ends / actual RPS when it ends (1 = the
peak was foreseen; median over runs, range in brackets).

| scenario (runs) | forecaster | MAE req/s, median [range] | peak ratio, 3rd surge |
|---|---|---|---|
| knee_periodic (24) | persistence | 22.6 [22.0, 24.0] | 0.38 [0.34, 0.41] |
| knee_periodic (24) | **seasonal@0.5** | **17.9 [17.3, 18.9]** | **1.04 [0.96, 1.12]** |
| knee_periodic (24) | seasonal+pad@0.5 | 57.5 [54.5, 58.9] | 1.56 |
| black_sale (45), knee_burst (24), knee_step (24) | seasonal@0.5 | identical to persistence | – |

- On the periodic load, seasonal-naive beats persistence in every one of the 24 runs (the MAE
  ranges do not overlap) and foresees the 3rd surge at its full height 45 s ahead; persistence
  sees about 38 % of it. Surges 1 and 2 are not foreseen (no period yet): equal to persistence.
- The period (360 s) was accepted at a median of 745 s, i.e. right after 2 full periods; in all
  24 knee_periodic runs; in 1 of 45 black_sale runs and in none of the knee_burst/knee_step runs.
  Where a period is not real, the forecaster falls back to persistence and loses nothing.
- Threshold sensitivity: ACF_MIN 0.3 and 0.5 give the same result; 0.7 never accepts the period
  within an 18-min run (the ACF reaches about 0.65 by the end). 0.5 is used.
- Error padding (CloudScale-style) cut under-forecasts (32 % → 9 %) but tripled the error, i.e.
  it over-provisions all the time; not used under a fixed pod budget.
- **Fix found by the replay:** the first version accepted false periods in every scenario
  (seasonal was *worse* than persistence on black_sale/knee_burst/knee_step). Cause: a load that
  stays high for a while has an ACF that decays slowly, so the shortest lag searched (60 s) looked
  periodic. Rule added: the period must be a local maximum of the ACF. The table above is after the fix.
- Caveat: the replay is open-loop (the recorded load does not react to the forecaster's pods) and
  in-sample for the rule choice; the cluster run is the closed-loop check.

### 5b. Calibration (`analysis/calibrate_patternscaler.py` → `models/patternscaler/thresholds.json`)

- THROTTLE_HOT = 0.331: Youden point of the highest throttle ratio for SLO-violating minutes
  (TPR 0.92, FPR 0.20, AUC 0.930).
- Capacity per pod (Youden point of per-pod RPS for "throttle ratio > 0.331"):

| service | throttled minutes | capacity req/s per pod | AUC |
|---|---|---|---|
| frontend | 334 | 47.0 | 0.989 |
| recommendationservice | 290 | 38.2 | 0.942 |
| currencyservice | 526 | 235.0 | 0.932 |
| productcatalogservice | 23 | 685.0 | 0.977 |
| other 6 services | 0–1 | none (reactive throttle rule only) | – |

The same three services as in RQ2 (plus productcatalog, rarely) are the ones that saturate.

### 5c. Code and checks

| file | what |
|---|---|
| `scalers/pattern_forecast.py` | forecaster (stdlib only), shared by replay and controller |
| `scalers/run_patternscaler.py` | controller: read → forecast → size → downstream-first order → budget → apply |
| `scalers/test_patternscaler.py` | 11 tests: period only after 2 periods, step is not a period, forecast one period back, call-graph depth, downstream-first order, throttle rule, scale-down hold, budget never exceeded; on recorded runs: a peak minute reaches the scale-up path (frontend 1→3, recommendation 1→2, currency 1→2, order recommendation, currency, frontend), and the full replay is seasonal before the 3rd surge and persistence before the 2nd |
| `docker/Dockerfile.patternscaler`, `scripts/build-images.sh patternscaler` (`NO_LOAD=1` = build only) | image |
| `scripts/set-autoscale-ext.sh patternscaler` | same template, RBAC, CPU cap and quota (22 pods, identical to deepscaler) as the other controller modes |

Checks run: all 11 tests pass (report venv); the image imports the controller and the 9
stdlib tests pass inside it (Python 3.9); `RENDER_ONLY=1` render checked; host was idle (load 0.9).
Not checked: anything against the live Prometheus/API (the cluster window does that).

### 5d. Command for the 30-minute window (on your go)

```
cd experiments/bottleneck-scaling
scripts/build-images.sh patternscaler          # loads the image into the kind nodes (~1-2 min)
scripts/run-batch.sh scenarios/knee_periodic.env 20261130 patternscaler:1
```
`controller.log` is copied into the result folder only at the end of the run, so during the
run use `kubectl -n default logs deploy/scaler-patternscaler -f` (heartbeat every 30 s;
"READ ERROR" lines or no heartbeat → stop).

---

## 6. Cluster run 1 (2026-11-30, 06:25–06:47 UTC, knee_periodic, n = 1)

Run: `results/boutique-knee_periodic-patternscaler-20261130T062524Z-r1`. Batch "ok", controller
alive the whole measurement window (heartbeat every 30 s), no Traceback, no read errors in
`controller.log`. After the run the namespace was back to baseline (all 1 replica; no scaler,
RBAC, quota, HPA, ScaledObject). Score table: `analysis/out/patternscaler_r1_vs_knee_periodic.csv`.

| mode | n | SLO violation ratio, median [range] | cycle 1 / 2 / 3 (median) | pod-seconds (median) | pods 45 s before peak 3 |
|---|---|---|---|---|---|
| cpu | 3 | 0.084 [0.000, 0.170] | 0.00 / 0.00 / 0.00 | 17460 | 11 |
| alloc | 3 | 0.085 [0.000, 0.088] | 0.00 / 0.00 / 0.00 | 21520 | 20 |
| **patternscaler** | **1** | **0.087** | 0.00 / 0.26 / 0.00 | **14064** | **10** |
| deepscaler | 3 | 0.148 [0.000, 0.546] | 0.26 / 0.00 / 0.19 | 18316 | 20 |
| deepscaler2 | 3 | 0.169 [0.000, 0.171] | 0.51 / 0.00 / 0.00 | 18164 | 19 |
| pbscaler | 3 | 0.343 [0.223, 0.391] | 0.52 / 0.00 / 0.26 | 15532 | 13 |
| keda-latency | 3 | 0.426 [0.390, 0.533] | 0.52 / 0.51 / 0.25 | 14940 | 11 |
| pbscaler-fixcap | 3 | 0.485 [0.259, 0.530] | 0.41 / 0.26 / 0.52 | 16334 | 15 |
| none | 3 | 0.694 [0.566, 0.697] | 0.52 / 0.70 / 0.51 | 10760 | 10 |

What this one run shows (n = 1, indicative only, LESSONS L-A1):

- **The forecaster did not act.** The period was accepted only after the load had ended
  (370 s, ACF 0.54); during all three surges it ran on persistence, and it held 10 pods 45 s
  before each peak, so nothing was pre-scaled. The result is the reactive part only:
  capacity sizing + throttle rule + downstream-first order.
- **That reactive part scored like CPU HPA and alloc (0.087 vs medians 0.084 / 0.085) with fewer
  pod-seconds** (14064 vs 17460 for CPU HPA and 21520 for alloc). Its violations are all in
  cycle 2. It scaled frontend, recommendationservice and currencyservice to 4 each and peaked at
  18 pods.
- **Why the period came late (verified on this run's own data):** the controller starts about
  180 s before the measurement window (settle + warm-up), so its history began with minutes of
  near-zero traffic. Replaying this run's recorded RPS from the start of measurement accepts the
  360 s period at 740 s (as in the offline replay); adding 150 s or 300 s of near-zero history
  before it prevents detection for the whole run (best ACF 0.36). The offline replay had used
  measurement-window data only, so it did not see this (new LESSONS entry L-B7).
- Fix candidates (not applied, not tested yet): start the forecaster's history at the first
  non-idle sample, or compute the ACF for each lag only over the most recent 2 × lag seconds, so
  old, unlike history cannot dilute it. Either must be re-checked with the replay, now fed the
  full controller-side history.
- Teardown note: after the measurement window the runner removes the RBAC before the controller
  pod, so the controller logged 403/401 read errors for ~20 s before it was deleted. Harmless
  here (logs were copied first, data window unaffected), but a slower deletion would hit the
  30-error crash rule; worth ordering the teardown pod-first.
