"""Seasonal-naive forecaster with autocorrelation period detection (RQ1 method).

Shared by the controller (run_patternscaler.py) and the offline replay
(analysis/rq1_replay.py), so what is evaluated offline is exactly what runs online.
Stdlib only (no numpy), so it runs in the small controller image and can be tested anywhere.

Method, in two steps (see CONTROLLER_PLAN.md section 2):

1. Find the period.
   Keep the last HISTORY_S seconds of one signal (here: frontend requests/s), averaged into
   BIN_S-second bins. Compute the autocorrelation (ACF) of the mean-removed series for every lag
   between MIN_LAG_S and MAX_LAG_S. The period P is the lag with the highest ACF, accepted only
   if that ACF is above ACF_MIN and the history holds at least 2 periods. Otherwise: no pattern.

2. Forecast.
   Seasonal-naive: the value expected at time t + h is the value observed at t + h - P
   (exactly one period earlier). Without a pattern, fall back to persistence: the value now.
   Optional padding: add the p90 of the recent absolute forecast errors (CloudScale-style), so
   the margin grows when the forecaster has been wrong and shrinks when it has been right.

References for the method: PRESS (Gong et al., CNSM 2010) and CloudScale (Shen et al., SoCC 2011)
detect a repeating signature and pad by recent error; WAC (Ali-Eldin et al., 2013) uses
autocorrelation to detect periodicity; AHPA (Zhou et al., AAAI 2023) detects the period first.
"""
from collections import deque
import math

# ---- defaults (each one is a free constant; the replay reports a sensitivity range, LESSONS L-A6)
BIN_S = 5            # seconds per bin: the ACF runs on 5-s means (noise reduction, cheap)
HISTORY_S = 1200     # 20 min of history; with MAX_LAG_S = 600 this allows 2 full periods
MIN_LAG_S = 60       # shortest period considered (shorter "periods" are just noise/ramps)
MAX_LAG_S = 600      # longest period considered
ACF_MIN = 0.5        # minimum autocorrelation to accept a period (sensitivity: 0.3 / 0.5 / 0.7)
ERR_WINDOW = 60      # number of past forecast errors kept for the padding quantile
PAD_Q = 0.9          # padding = this quantile of recent absolute errors


def acf(x, lag):
    """Autocorrelation of list x at an integer lag (Pearson-style, mean removed once).

    Returns NaN if the series is too short or has no variance.
    """
    n = len(x)
    if lag <= 0 or lag >= n:
        return float("nan")
    m = sum(x) / n
    var = sum((v - m) ** 2 for v in x)
    if var == 0:
        return float("nan")
    cov = sum((x[i] - m) * (x[i + lag] - m) for i in range(n - lag))
    return cov / var


def detect_period(bins, bin_s=BIN_S, min_lag_s=MIN_LAG_S, max_lag_s=MAX_LAG_S, acf_min=ACF_MIN):
    """Return (period_seconds or None, best_acf) for a list of equally spaced bin means.

    Two rules keep false periods out (both found necessary in the offline replay, 2026-11-30):
      1. only lags for which the history holds at least two periods are considered, so a period
         is never claimed from a single repetition;
      2. the lag must be a LOCAL MAXIMUM of the ACF (not lower than its two neighbours). Without
         this rule, a load that simply stays high or low for a while (a step, a one-off sale)
         has an ACF that decays slowly from lag 0, so the shortest lag in the search range
         (MIN_LAG_S) looked "periodic" with ACF 0.5-0.8 although nothing repeats.
    """
    n = len(bins)
    lo = max(1, int(min_lag_s // bin_s))
    hi = min(int(max_lag_s // bin_s), n // 2)      # rule 1: at least 2 periods in the history
    # ACF for lo-1 .. hi+1 so every candidate has both neighbours (rule 2)
    r = {lag: acf(bins, lag) for lag in range(max(1, lo - 1), hi + 2)}
    best_lag, best = None, -1.0
    for lag in range(lo, hi + 1):
        v = r[lag]
        if math.isnan(v):
            continue
        left, right = r.get(lag - 1, float("nan")), r.get(lag + 1, float("nan"))
        if math.isnan(left) or math.isnan(right) or v < left or v < right:
            continue                                # rule 2: not a peak
        if v > best:
            best_lag, best = lag, v
    if best_lag is None or best < acf_min:
        return None, best
    return best_lag * bin_s, best


def quantile(values, q):
    """Simple empirical quantile (nearest rank), stdlib only."""
    if not values:
        return 0.0
    s = sorted(values)
    k = min(len(s) - 1, max(0, int(math.ceil(q * len(s))) - 1))
    return s[k]


class SeasonalNaive:
    """Online forecaster: call observe() once per second, forecast(h) whenever needed.

    Internally it keeps 1-s samples for the seasonal lookup and BIN_S-s means for the ACF.
    The period is re-detected by refresh_period(), which the caller runs every few seconds
    (the ACF over 240 bins costs a few ms in pure Python).
    """

    def __init__(self, horizon_s=45, bin_s=BIN_S, history_s=HISTORY_S, acf_min=ACF_MIN,
                 pad=True):
        self.h = horizon_s
        self.bin_s = bin_s
        self.acf_min = acf_min
        self.pad = pad
        self.samples = deque(maxlen=history_s)       # (t, value) at ~1 s spacing
        self.period = None                           # detected period in seconds, or None
        self.best_acf = float("nan")
        self.pending = deque()                       # (target_time, forecast) to score later
        self.errors = deque(maxlen=ERR_WINDOW)       # |forecast - actual| of past forecasts

    # -- input ------------------------------------------------------------------------------
    def observe(self, t, value):
        """Add one sample (time in s, value). Also scores forecasts whose target time arrived."""
        if value is None or math.isnan(value):
            return
        self.samples.append((t, value))
        while self.pending and self.pending[0][0] <= t:
            _, f = self.pending.popleft()
            self.errors.append(abs(f - value))

    # -- period -----------------------------------------------------------------------------
    def bins(self):
        """BIN_S-second means of the stored samples, oldest first."""
        if not self.samples:
            return []
        t0 = self.samples[0][0]
        acc = {}
        for t, v in self.samples:
            k = int((t - t0) // self.bin_s)
            s, c = acc.get(k, (0.0, 0))
            acc[k] = (s + v, c + 1)
        return [acc[k][0] / acc[k][1] for k in sorted(acc)]

    def refresh_period(self):
        """Re-run the ACF on the current history; updates self.period and self.best_acf."""
        self.period, self.best_acf = detect_period(self.bins(), self.bin_s, acf_min=self.acf_min)
        return self.period

    def set_period(self, best_lag_s, best_acf):
        """Apply an ACF result computed elsewhere (the offline replay computes the ACF once and
        shares it between forecasters that differ only in their threshold). Same acceptance
        rule as detect_period: the period is kept only if best_acf >= self.acf_min."""
        self.best_acf = best_acf
        self.period = best_lag_s if (best_lag_s and best_acf >= self.acf_min) else None

    # -- output -----------------------------------------------------------------------------
    def value_at(self, t_query):
        """Stored sample closest to t_query (within 2 s), or None."""
        best = None
        for t, v in reversed(self.samples):
            if abs(t - t_query) <= 2:
                best = v
                break
            if t < t_query - 2:
                break
        return best

    def forecast(self, now, register=True):
        """Forecast for now + horizon. Returns dict with the parts, for logging.

        base     = seasonal-naive value (one period earlier) or the current value (persistence)
        padding  = p90 of recent absolute errors (0 if pad=False or no history)
        value    = base + padding
        """
        current = self.samples[-1][1] if self.samples else 0.0
        base, kind = current, "persistence"
        if self.period:
            past = self.value_at(now + self.h - self.period)
            if past is not None:
                base, kind = past, "seasonal"
        padding = quantile(list(self.errors), PAD_Q) if self.pad else 0.0
        value = base + padding
        if register:
            self.pending.append((now + self.h, base))   # score the unpadded base forecast
        return {"value": value, "base": base, "padding": padding, "kind": kind,
                "period": self.period, "acf": self.best_acf, "current": current}
