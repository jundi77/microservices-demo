"""Istio -> Linkerd PromQL translation for PBScaler and DeepScaler.

Both upstream scalers read Istio metrics (istio_requests_total,
istio_request_duration_milliseconds_*) and parse the result labels
`source_workload` / `destination_workload`. This cluster runs Linkerd, so every
query is rewritten to Linkerd proxy metrics and the labels are synthesised with
label_replace(), letting the upstream parsing code run unchanged.

Label mapping (Online Boutique on Linkerd, PodMonitor relabels pod label `app`):
  destination_workload <- app           (inbound proxy of the callee)
  source_workload      <- client_id     ("<serviceaccount>.<ns>.serviceaccount.identity..."),
                                         each Boutique service has SA == service name;
                                         empty client_id (nginx ingress, not meshed) -> "unknown"

cAdvisor in this cluster is scraped twice (see autoscale-stability/queries); every
cAdvisor selector pins job="kubelet",metrics_path="/metrics/cadvisor".

VERIFIED 2026-11-17 on the live cluster: inbound request_total carries `client_id` in the
full identity form above; ingress is not meshed (frontend <- empty); kubelet probes give
empty client_id on every service, so per-caller queries keep empty only for frontend.
Stdlib only, so it can be checked without the cluster or a venv.
"""
import re

CADVISOR = 'job="kubelet",metrics_path="/metrics/cadvisor"'
# Linkerd inbound traffic, admin port excluded (same as autoscale-stability queries)
INBOUND = 'namespace="{ns}",direction="inbound",srv_port!="4191"'
# Sidecars and pause containers excluded from resource metrics
APP_CONTAINER = 'container!~"POD|linkerd-proxy|linkerd-init|"'


def _with_workload_labels(expr: str, with_source: bool) -> str:
    """Add destination_workload (and source_workload) labels to a Linkerd series."""
    out = f'label_replace({expr}, "destination_workload", "$1", "app", "(.+)")'
    if with_source:
        out = f'label_replace({out}, "source_workload", "unknown", "client_id", "^$")'
        out = f'label_replace({out}, "source_workload", "$1", "client_id", "([^.]+)\\\\..+")'
    return out


ENTRY_SVC = "frontend"


def _edge_series(metric: str, ns: str, wrap: str = "{}") -> str:
    """Inbound series with a real caller: meshed clients, plus empty client_id on the entry
    service only. Verified 2026-11-17: empty client_id appears on EVERY service (kubelet
    probes, not meshed) and on frontend (nginx ingress, not meshed). Without this filter
    every service gets a fake unknown->svc edge."""
    sel = INBOUND.format(ns=ns)
    meshed = wrap.format(f'{metric}{{{sel},client_id!=""}}')
    entry = wrap.format(f'{metric}{{{sel},client_id="",app="{ENTRY_SVC}"}}')
    return f"({meshed} or {entry})"


def call_latency_quantile(ns: str, q: float, window: str = "1m", by_source: bool = True) -> str:
    """Per-call (source->dest) or per-service latency quantile in ms."""
    sel = INBOUND.format(ns=ns)
    if by_source:
        rate = _edge_series("response_latency_ms_bucket", ns, "irate({}[" + window + "])")
    else:
        rate = f"irate(response_latency_ms_bucket{{{sel}}}[{window}])"
    by = "destination_workload, source_workload, le" if by_source else "destination_workload, le"
    return f"histogram_quantile({q}, sum by ({by}) ({_with_workload_labels(rate, by_source)}))"


def svc_qps(ns: str, window: str = "1m") -> str:
    sel = INBOUND.format(ns=ns)
    rate = f"rate(request_total{{{sel}}}[{window}])"
    return f"sum by (destination_workload) ({_with_workload_labels(rate, False)})"


def call_edges(ns: str) -> str:
    """Observed call graph: one series per (source_workload, destination_workload)."""
    return f"sum by (source_workload, destination_workload) ({_with_workload_labels(_edge_series('request_total', ns), True)})"


def svc_success_rate(ns: str, window: str = "1m") -> str:
    sel = INBOUND.format(ns=ns)
    ok = _with_workload_labels(f'rate(response_total{{{sel},classification="success"}}[{window}])', False)
    allr = _with_workload_labels(f"rate(response_total{{{sel}}}[{window}])", False)
    return f"sum by (destination_workload) ({ok}) / sum by (destination_workload) ({allr})"


def svc_mean_latency_s(ns: str, svc: str, window: str) -> str:
    """DeepScaler 'res': mean response time in seconds."""
    sel = INBOUND.format(ns=ns) + f',app="{svc}"'
    return (f"sum(rate(response_latency_ms_sum{{{sel}}}[{window}])) / "
            f"sum(rate(response_latency_ms_count{{{sel}}}[{window}])) / 1000")


def svc_req_rate(ns: str, svc: str, window: str) -> str:
    sel = INBOUND.format(ns=ns) + f',app="{svc}"'
    return f"sum(rate(request_total{{{sel}}}[{window}]))"


def svc_cpu_util(ns: str, svc: str) -> str:
    """DeepScaler 'cpu': usage / limit for the `server` container of svc's pods."""
    sel = f'{CADVISOR},namespace="{ns}",pod=~"{svc}-[a-z0-9]+-[a-z0-9]+",container="server"'
    return (f"sum(irate(container_cpu_usage_seconds_total{{{sel}}}[1m])) / "
            f"sum(container_spec_cpu_quota{{{sel}}} / container_spec_cpu_period{{{sel}}})")


def svc_mem_util(ns: str, svc: str) -> str:
    sel = f'{CADVISOR},namespace="{ns}",pod=~"{svc}-[a-z0-9]+-[a-z0-9]+",container="server"'
    return f"sum(container_memory_working_set_bytes{{{sel}}}) / sum(container_spec_memory_limit_bytes{{{sel}}})"


def svc_pods(ns: str, svc: str) -> str:
    """Available replicas from kube-state-metrics (single scrape copy)."""
    return (f'sum(kube_deployment_status_replicas_available{{service="monitoring-kube-state-metrics",'
            f'namespace="{ns}",deployment="{svc}"}})')


def pbscaler_translation_table(ns: str) -> dict:
    """Exact PBScaler Istio query string -> Linkerd query.

    Keys are copied verbatim from PBScaler util/PrometheusClient.py (commit 83820c5)
    with the namespace substituted, so an upstream change surfaces as a KeyError
    instead of a silently wrong metric.
    """
    t = {}
    for q in ("0.50", "0.90", "0.99"):
        t[('histogram_quantile(%s, sum(irate(istio_request_duration_milliseconds_bucket{reporter="destination", '
           'destination_workload_namespace="%s"}[1m])) by (destination_workload, le))') % (q, ns)] = \
            call_latency_quantile(ns, float(q), by_source=False)
    t[('histogram_quantile(0.90, sum(irate(istio_request_duration_milliseconds_bucket{reporter="destination", '
       'destination_workload_namespace="%s"}[1m])) by (destination_workload, source_workload, le))') % ns] = \
        call_latency_quantile(ns, 0.90, by_source=True)
    t[('histogram_quantile(0.90, sum(irate(istio_request_duration_milliseconds_bucket{reporter="destination", '
       'destination_workload_namespace="%s"}[1m])) by (destination_workload, destination_workload_namespace, '
       'source_workload, le))') % ns] = call_latency_quantile(ns, 0.90, by_source=True)
    t[('histogram_quantile(0.90, sum(irate(istio_request_duration_milliseconds_bucket{reporter="destination", '
       'destination_workload_namespace="%s"}[1m])) by (destination_workload, destination_workload_namespace, le))') % ns] = \
        call_latency_quantile(ns, 0.90, by_source=False)
    t['sum(rate(istio_requests_total{reporter="destination",namespace="%s"}[1m])) by (destination_workload)' % ns] = svc_qps(ns)
    # get_call(): TCP bytes + request totals; Linkerd request_total covers both edge sources
    t['sum(istio_tcp_received_bytes_total{destination_workload_namespace="%s"}) by (source_workload, destination_workload)' % ns] = call_edges(ns)
    t['sum(istio_requests_total{destination_workload_namespace="%s"}) by (source_workload, destination_workload)' % ns] = call_edges(ns)
    t[('(sum(rate(istio_requests_total{reporter="destination", response_code!~"5.*",namespace="%s"}[1m])) '
       'by (destination_workload, destination_workload_namespace) / sum(rate(istio_requests_total{reporter="destination",'
       'namespace="%s"}[1m])) by (destination_workload, destination_workload_namespace))') % (ns, ns)] = svc_success_rate(ns)
    return t


_PER_SVC_QUANTILE = re.compile(
    r'histogram_quantile\((0\.\d+), sum\(irate\(istio_request_duration_milliseconds_bucket\{reporter="destination", '
    r'destination_workload="([a-z0-9-]+)"\}\[1m\]\)\) by \(destination_workload, le\)\)')


def translate_pbscaler_query(query: str, ns: str, table: dict = None) -> str:
    """Return the Linkerd query for a PBScaler query.

    Istio queries must be in the table (KeyError otherwise). cAdvisor queries are
    rewritten in place: sidecar filter istio-proxy -> linkerd-proxy, and the
    job="kubernetes-cadvisor" selector -> this cluster's single cAdvisor copy.
    """
    if "istio_" in query:
        table = table if table is not None else pbscaler_translation_table(ns)
        if query in table:
            return table[query]
        # p50(svc) / p90(svc): the only templates parameterised by service, not namespace
        m = _PER_SVC_QUANTILE.fullmatch(query)
        if m:
            q, svc = m.groups()
            sel = INBOUND.format(ns=ns) + f',app="{svc}"'
            rate = f"irate(response_latency_ms_bucket{{{sel}}}[1m])"
            return (f"histogram_quantile({q}, sum by (destination_workload, le) "
                    f"({_with_workload_labels(rate, False)}))")
        raise KeyError(f"no Linkerd translation for PBScaler query: {query}")
    out = query.replace("istio-proxy", "linkerd-proxy|linkerd-init")
    out = out.replace('job="kubernetes-cadvisor",', "")
    if "container_" in out and "metrics_path" not in out:
        out = out.replace(f'namespace="{ns}"', f'{CADVISOR},namespace="{ns}"', 1)
    return out
