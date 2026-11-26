"""Progress-report deck (monochrome, Times New Roman). Figures keep their own colours.

  <python with python-pptx 1.0.2> presentation/build_deck.py
Writes presentation/progress-report-2026-11-23.pptx (17 Nov version kept as built then). Figures from analysis/figs/.
"""
import os

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt, Emu

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, "..", "analysis", "figs")
OUT = os.path.join(HERE, "progress-report-2026-11-23.pptx")
FONT = "Times New Roman"
BLACK, GREY, WHITE = RGBColor(0, 0, 0), RGBColor(0x59, 0x59, 0x59), RGBColor(0xFF, 0xFF, 0xFF)
W, H = Inches(13.333), Inches(7.5)
M = Inches(0.6)                      # side margin
TOP = Inches(1.45)                   # content top (below title rule)
FOOT = "Bottleneck-aware autoscaling · progress report · 23 November 2026"

prs = Presentation()
prs.slide_width, prs.slide_height = W, H
BLANK = prs.slide_layouts[6]


def style_run(run, size, bold=False, italic=False, color=BLACK):
    f = run.font
    f.name, f.size, f.bold, f.italic = FONT, Pt(size), bold, italic
    f.color.rgb = color
    # make East-Asian / complex-script fallbacks Times New Roman as well
    rpr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = rpr.makeelement(qn(tag), {})
            rpr.append(el)
        el.set("typeface", FONT)


def textbox(slide, x, y, w, h, paras, size=18, anchor=MSO_ANCHOR.TOP, align=PP_ALIGN.LEFT):
    """paras: list of str or (text, dict(level=, bold=, italic=, size=, color=, bullet=))."""
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.05)
    for i, p in enumerate(paras):
        text, o = (p, {}) if isinstance(p, str) else p
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.alignment = align
        lvl = o.get("level", 0)
        bullet = o.get("bullet", True)
        prefix = ("•  " if lvl == 0 else "–  ") if bullet else ""
        if lvl:
            para.level = 0
            pPr = para._p.get_or_add_pPr()
            pPr.set("marL", str(Inches(0.35 * lvl)))
        para.space_after = Pt(o.get("space", 6))
        # **bold** segments
        parts = (prefix + text).split("**")
        for j, seg in enumerate(parts):
            if not seg:
                continue
            r = para.add_run()
            r.text = seg
            style_run(r, o.get("size", size - 2 * lvl), bold=o.get("bold", False) or j % 2 == 1,
                      italic=o.get("italic", False), color=o.get("color", BLACK))
    return tb


def new_slide(title, notes=None):
    s = prs.slides.add_slide(BLANK)
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = WHITE
    textbox(s, M, Inches(0.35), W - 2 * M, Inches(0.8), [(title, dict(bullet=False, bold=True, size=30))],
            anchor=MSO_ANCHOR.BOTTOM)
    ln = s.shapes.add_connector(1, M, Inches(1.2), W - M, Inches(1.2))
    ln.line.color.rgb = BLACK
    ln.line.width = Pt(1.25)
    n = len(prs.slides)
    textbox(s, M, H - Inches(0.45), Inches(9), Inches(0.3), [(FOOT, dict(bullet=False, size=11, color=GREY))])
    textbox(s, W - M - Inches(1), H - Inches(0.45), Inches(1), Inches(0.3),
            [(str(n), dict(bullet=False, size=11, color=GREY))], align=PP_ALIGN.RIGHT)
    if notes:
        s.notes_slide.notes_text_frame.text = notes
    return s


def picture(slide, name, x, y, max_w, max_h, caption=None):
    path = os.path.join(FIG, name)
    iw, ih = Image.open(path).size
    scale = min(max_w / iw, max_h / ih)
    w, h = int(iw * scale), int(ih * scale)
    px = x + (max_w - w) // 2
    slide.shapes.add_picture(path, px, y, w, h)
    if caption:
        textbox(slide, x, y + h + Inches(0.05), max_w, Inches(0.4),
                [(caption, dict(bullet=False, italic=True, size=12, color=GREY))], align=PP_ALIGN.CENTER)
    return h


def table(slide, x, y, w, rows, col_w=None, size=14, row_h=Inches(0.36), bold_cells=()):
    nr, nc = len(rows), len(rows[0])
    shape = slide.shapes.add_table(nr, nc, x, y, w, row_h * nr)
    tbl = shape.table
    # plain grid style, then force black/white fills
    tbl_pr = shape._element.graphic.graphicData.tbl.tblPr
    tbl_pr.set("firstRow", "1")
    tbl_pr.set("bandRow", "0")
    sid = tbl_pr.find(qn("a:tableStyleId"))
    if sid is None:
        sid = tbl_pr.makeelement(qn("a:tableStyleId"), {})
        tbl_pr.append(sid)
    sid.text = "{5940675A-B579-460E-94D1-54222C63F5DA}"   # "No Style, Table Grid"
    if col_w:
        tot = sum(col_w)
        for i, cw in enumerate(col_w):
            tbl.columns[i].width = int(w * cw / tot)
    for r in range(nr):
        tbl.rows[r].height = row_h
        for c in range(nc):
            cell = tbl.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = BLACK if r == 0 else WHITE
            cell.margin_left = cell.margin_right = Inches(0.08)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            tf.paragraphs[0].text = ""
            run = tf.paragraphs[0].add_run()
            run.text = str(rows[r][c])
            tf.paragraphs[0].alignment = PP_ALIGN.LEFT if c == 0 else PP_ALIGN.CENTER
            style_run(run, size, bold=(r == 0) or (r, c) in bold_cells, color=WHITE if r == 0 else BLACK)
    return shape


CW = W - 2 * M  # content width
CH = H - TOP - Inches(0.6)

# 1 ---------------------------------------------------------------------------------- title
s = prs.slides.add_slide(BLANK)
s.background.fill.solid()
s.background.fill.fore_color.rgb = WHITE
textbox(s, M, Inches(2.2), CW, Inches(1.6),
        [("Bottleneck-Aware Autoscaling for Microservices under a Pod Budget",
          dict(bullet=False, bold=True, size=40))], anchor=MSO_ANCHOR.BOTTOM)
ln = s.shapes.add_connector(1, M, Inches(3.95), M + Inches(4), Inches(3.95))
ln.line.color.rgb = BLACK
ln.line.width = Pt(1.5)
textbox(s, M, Inches(4.15), CW, Inches(1.4), [
    ("Progress report", dict(bullet=False, size=24)),
    ("Online Boutique on Kubernetes (kind, Linkerd) · Cloud Computing, ITS", dict(bullet=False, size=18, color=GREY)),
    ("23 November 2026", dict(bullet=False, size=18, color=GREY)),
])
s.notes_slide.notes_text_frame.text = (
    "Since 17 Nov: budget fixed at 20 pods, tolerant probes, SLO re-scored on client p90, 13 modes x 3 runs on the "
    "Black Friday scenario, PBScaler and DeepScaler trained on this cluster, three knee scenarios (1 run each).")

# 2 ---------------------------------------------------------------------------------- question
s = new_slide("Research question", "The budget is what makes 'which service' matter. SLO fixed before any run.")
textbox(s, M, TOP, CW, CH, [
    ("**Question.** Under a fixed pod budget on one 8-vCPU host, do scalers that model service dependencies "
     "(PBScaler, DeepScaler) put replicas on the right service sooner, and meet the SLO with fewer pods, "
     "than per-service scalers (CPU HPA, KEDA latency)?", dict(size=20, space=14)),
    ("**Why a pod budget.** Without one, CPU HPA can scale every service and the choice of service never matters.",
     dict(size=20, space=14)),
    ("**Why loads near the saturation point.** Past host saturation, replicas only move CPU around: in the earlier "
     "campaign, 10 fixed replicas were no better than 1 at ≥ 1000 users.", dict(size=20, space=14)),
    ("**SLO, fixed in advance.** Client (Locust) p90 ≤ 200 ms per 1-min window (PBScaler's setting); score = share of "
     "requests in violating windows; sensitivity at 100 ms and 500 ms (ScalerEval's Online Boutique SLA).", dict(size=20, space=14)),
])

# 3 ---------------------------------------------------------------------------------- testbed
s = new_slide("Testbed and measurement")
half = (CW - Inches(0.4)) // 2
textbox(s, M, TOP, half, CH, [
    ("**Cluster**", dict(bullet=False, size=20)),
    "kind: 1 control-plane + 3 workers on one host (8 vCPU, 62 GB)",
    "Linkerd service mesh: per-call latency and request rates",
    "Prometheus, kube-state-metrics, cAdvisor",
    ("**Application**", dict(bullet=False, size=20)),
    "Online Boutique v0.10.7, 10 scalable services",
    "1 replica each; CPU request 100m, limit 200m (most services)",
    ("**Load**", dict(bullet=False, size=20)),
    "Locust, closed loop: each user waits for the response, then thinks 1–10 s",
], size=18)
textbox(s, M + half + Inches(0.4), TOP, half, CH, [
    ("**Collected per run**", dict(bullet=False, size=20)),
    "Client: throughput, p50 / p95 / p99 every second",
    "Per service: p95, request rate, CPU, CFS throttling, ready replicas, restarts",
    "Autoscaler: every scale decision and the desired replica count",
    ("**Protocol**", dict(bullet=False, size=20)),
    "Settle 90 s → warm-up 60 s (not recorded) → measurement → cool-down 60 s",
    "One run at a time on the host; nothing else running",
], size=18)

# 4 ---------------------------------------------------------------------------------- scalers
s = new_slide("Scalers under comparison",
              "Same budget for all: 20 pods over the 10 scalable services, 1-4 replicas each.")
table(s, M, TOP, CW, [
    ["Mode", "Signal", "Dependency-aware", "Runs (Black Friday)"],
    ["none / fixed2", "1 or 2 replicas everywhere", "–", "3 / 3"],
    ["alloc", "static placement from operational laws", "no (offline model)", "3"],
    ["CPU HPA", "CPU / request per service", "no", "3"],
    ["KEDA latency / KEDA SLO", "per-service p90 vs own target / vs 200 ms", "no", "3 / 3"],
    ["PBScaler", "abnormal call graph, PageRank + GA, trained RF", "yes", "3"],
    ["DeepScaler", "learned graph, predicts replicas, trained here", "yes", "3"],
    ["MicroScaler (as released, + 2 fixes)", "per-service p90 + Bayesian opt.", "partly", "3 + 3 + 3"],
    ["SHOWAR, random", "bundled with PBScaler", "partly / no", "3 / 3"],
], col_w=[3.2, 4.2, 2.2, 2.2], size=15, row_h=Inches(0.44))
textbox(s, M, TOP + Inches(4.2), CW, Inches(1.0), [
    ("Upstream code unchanged except documented deviations (MicroScaler crash and scoring fix). Every action goes "
     "through the same replica bounds and pod budget; quota = 20 + redis-cart + controller pod.",
     dict(bullet=False, size=16, color=GREY)),
])

# 5 ---------------------------------------------------------------------------------- workload
s = new_slide("Workload: a compressed Black Friday",
              "Profile is defined as fractions of the knee, so recalibration changes one number. Mix weights are assumptions.")
h = picture(s, "black_sale_profile_bw.png", M, TOP, CW, Inches(2.7))
textbox(s, M, TOP + h + Inches(0.15), CW, Inches(2.6), [
    "21 minutes; users as fractions of the knee: 0.30 → 0.55 → **1.25 (30-s flash crowd)** → 0.85 → 1.10 → 0.45",
    "Sale phase changes the mix: add-to-cart 16 % → 44 % of actions, checkout 5 % → 15 %",
    "Visitors leave after ~12 actions and new ones arrive (new session, empty cart); half of product views go to 2 deal items",
    ("Mix weights are modelling assumptions, not measured traffic", dict(italic=True, color=GREY)),
], size=17)

# 6 ---------------------------------------------------------------------------------- calibration
s = new_slide("Calibration: the knee is ~330 users",
              "Model uses measured mean response time; agreement validates instrumentation and shows the plateau is "
              "the closed loop, not lost capacity.")
h = picture(s, "A_closed_loop.png", M, TOP, CW, Inches(3.5))
textbox(s, M, TOP + h + Inches(0.15), CW, Inches(1.9), [
    "p95 crosses the 200 ms SLO at **~330 users** (one replica per service). This sets every scenario level.",
    "Throughput follows the closed-loop law X = Nk / (Z + kR) within **1.2 %** (k = 1.39 requests per action, Z = 5.5 s): "
    "it flattens because response time grows, not because servers lose capacity",
    "The frontend sees 25 % more requests than Locust logs (redirects). Use server-side rates for capacity",
], size=16)

# 7 ---------------------------------------------------------------------------------- bottleneck order
s = new_slide("Operational laws predict the bottleneck order",
              "Visits per frontend request are constant across load. Prediction uses loads <= 200 users only.")
table(s, M, TOP, CW, [
    ["Service", "Calls per frontend request", "CPU ms per request", "Predicted saturation", "Throttled ≥ 50 % at"],
    ["frontend", "1.00", "1.78", "352 users", "300 users"],
    ["currencyservice", "3.35", "0.45", "412 users", "never (max 19 %)"],
    ["recommendationservice", "0.62", "1.49", "682 users", "450 users"],
    ["productcatalogservice", "4.56", "0.16", "851 users", "never"],
], col_w=[2.8, 2.6, 2.2, 2.4, 2.4], size=16, row_h=Inches(0.45), bold_cells={(1, 3), (1, 4)})
textbox(s, M, TOP + Inches(2.55), CW, Inches(2.5), [
    "Demand × visits against each CPU limit predicts **frontend first at ~352 users**; measured knee ~330",
    "CPU per request falls once frontend saturates (1.8 → 1.0 ms), in the Go/Node services as well, but not in the "
    "Python recommendationservice. A constant-demand model misjudges the second bottleneck",
    "A saturated frontend caps traffic to the services behind it: scaling the frontend alone exposes the next bottleneck",
], size=17)

# 8 ---------------------------------------------------------------------------------- throttling
s = new_slide("Throttling starts at 40–50 % of the CPU limit",
              "CFS enforces the quota per 100 ms period; a 1-minute mean hides 100 ms bursts.")
h = picture(s, "C_throttle_vs_util.png", M, TOP, Inches(6.6), CH)
textbox(s, M + Inches(6.9), TOP + Inches(0.2), CW - Inches(6.9), CH, [
    "45,000 one-second samples, 18 runs",
    "Median throttled share passes 0.1 at **40–50 % of the limit**",
    "The CFS quota applies per 100 ms; minute averages hide bursts above the limit",
    "CPU HPA's target is 50 % of request = **25 % of the limit**: it fires before throttling",
    "So CPU HPA is a strong baseline with these manifests",
], size=18)

# 9 ---------------------------------------------------------------------------------- availability
s = new_slide("Correction: recommendationservice was down, not hidden",
              "Earlier claim 'CPU HPA cannot see the recommendation bottleneck' is withdrawn.")
h = picture(s, "D_rec_unavailable.png", M, TOP, Inches(6.2), Inches(4.3))
table(s, M + Inches(6.5), TOP, CW - Inches(6.5), [
    ["Mode", "Runs", "Seconds at 0 ready pods"],
    ["none", "44", "25 %"],
    ["memory HPA", "41", "29 %"],
    ["CPU HPA", "45", "5 %"],
    ["10 fixed replicas", "3", "0 %"],
], col_w=[2.2, 1, 2.2], size=16, row_h=Inches(0.42))
textbox(s, M + Inches(6.5), TOP + Inches(2.4), CW - Inches(6.5), Inches(2.8), [
    "Low CPU came from a dead pod, not an invisible bottleneck",
    "Likely mechanism: Python gRPC server with 10 threads; the liveness probe (1 s timeout) queues behind "
    "throttled requests → kill → CrashLoopBackOff",
    ("Inferred from code, probe settings and timing", dict(italic=True, color=GREY)),
], size=16)

# 10 --------------------------------------------------------------------------------- heatmap calib
s = new_slide("Where latency builds up (calibration, no autoscaler)")
h = picture(s, "knee_calib-none_heatmap.png", M, TOP, Inches(8.2), CH)
textbox(s, M + Inches(8.4), TOP + Inches(0.3), CW - Inches(8.4), CH, [
    "Frontend turns first, recommendation second",
    "Downstream Go services stay under 20 ms until frontend is past its limit",
    "**cartservice spikes > 200 ms with idle CPU**, even at 200 users",
    "Its store, redis-cart, was not instrumented. Now added to the metrics",
], size=17)

# 11 --------------------------------------------------------------------------------- black sale
s = new_slide("Black Friday under CPU HPA (17 Nov run, no budget)",
              "No pod budget in this run; HPA min 1 / max 4, target 50 % of request. Kept to motivate the budget.")
h = picture(s, "F_black_sale_cpu.png", M, TOP, Inches(7.4), CH)
table(s, M + Inches(7.6), TOP, CW - Inches(7.6), [
    ["Phase", "1-min windows > SLO", "Pods"],
    ["normal + pre-sale", "0 / 8", "12"],
    ["doors + peak", "2 / 4", "21"],
    ["decay + 2nd wave", "0 / 5", "25"],
    ["aftermath", "0 / 4", "22"],
], col_w=[2.2, 1.9, 0.9], size=15, row_h=Inches(0.42), bold_cells={(2, 1)})
textbox(s, M + Inches(7.6), TOP + Inches(2.4), CW - Inches(7.6), Inches(2.9), [
    "SLO misses only at the flash crowd",
    "Steady peak p95 150 ms vs ~364 ms with no autoscaler (interpolated)",
    "Peak used **25 pods**; a budget below that forces the scaler to choose a service",
], size=16)

# 12 --------------------------------------------------------------------------------- decisions vs ready
s = new_slide("Scale decisions vs ready replicas (CPU HPA)",
              "Triangles = HPA decisions, dashed = desired, solid = ready, shaded = actuation gap.")
h = picture(s, "black_sale-cpu_scaling.png", M, TOP, Inches(7.6), CH)
table(s, M + Inches(7.8), TOP, CW - Inches(7.8), [
    ["Scale-up", "Decision → ready"],
    ["frontend → 4", "20 s"],
    ["currency → 4", "20 s"],
    ["recommendation → 3", "50 s"],
    ["recommendation → 4", "65 s"],
], col_w=[2.6, 1.8], size=15, row_h=Inches(0.42), bold_cells={(4, 1)})
textbox(s, M + Inches(7.8), TOP + Inches(2.4), CW - Inches(7.8), Inches(2.9), [
    "HPA decided within 29–44 s of the flash crowd",
    "The lag is mostly **pod start-up** of the Python service; 4 restarts in the same window",
    "Look-ahead scalers (DeepScaler) have room to help here",
], size=16)

# 13 --------------------------------------------------------------------------------- sale heatmap
s = new_slide("Per-service p95 during the sale (CPU HPA)")
h = picture(s, "black_sale-cpu_heatmap.png", M, TOP, Inches(8.2), CH)
textbox(s, M + Inches(8.4), TOP + Inches(0.3), CW - Inches(8.4), CH, [
    "Frontend and recommendation exceed the SLO only around the flash crowd",
    "Checkout chain rises to ~100 ms in the sale mix but stays inside the SLO",
    "Cart spikes again in pre-sale (430–470 s), alongside two scale-ups",
], size=17)

# 14 --------------------------------------------------------------------------------- main result
s = new_slide("Black Friday, 20-pod budget: 13 modes × 3 runs",
              "Score = share of requests in 1-min windows with client p90 > 200 ms, whole run. Bar = median of 3.")
h = picture(s, "campaign_black_sale.png", M, TOP, Inches(7.4), CH)
textbox(s, M + Inches(7.6), TOP + Inches(0.1), CW - Inches(7.6), CH, [
    "**CPU HPA 0.16** and the static operational-law placement **0.17** lead; no autoscaler 0.73",
    "Both dependency-aware scalers trail CPU HPA: DeepScaler 0.47, PBScaler 0.60",
    "Same 20 pods spread evenly (fixed2): 0.39. **Where** the pods go matters, not how many",
    "Single runs misled: CPU HPA r1 was 0.07, DeepScaler r1 0.29; medians are 0.16 and 0.47",
    ("3 runs per mode, fixed seed per batch, run order shuffled", dict(italic=True, color=GREY)),
], size=16)

# 15 --------------------------------------------------------------------------------- placement
s = new_slide("Latency signals miss throttled leaf services",
              "Max replicas per service in the run with the median score. Currency/productcatalog answer in 1-2 ms while throttled.")
table(s, M, TOP, CW, [
    ["Mode", "frontend", "recommend.", "currency", "prod.catalog", "checkout", "cart", "Score"],
    ["CPU HPA", "4", "3", "4", "3", "1", "1", "0.16"],
    ["alloc (operational laws)", "4", "3", "4", "2", "1", "1", "0.17"],
    ["KEDA latency (per-service targets)", "4", "4", "4", "1", "4", "1", "0.36"],
    ["DeepScaler", "4", "3", "1", "2", "4", "1", "0.47"],
    ["KEDA SLO (200 ms for all)", "4", "4", "1", "1", "4", "1", "0.57"],
    ["PBScaler", "3", "3", "1", "1", "3", "3", "0.60"],
], col_w=[3.6, 1.3, 1.4, 1.3, 1.5, 1.3, 1, 1], size=15, row_h=Inches(0.44),
      bold_cells={(1, 3), (2, 3)})
textbox(s, M, TOP + Inches(3.3), CW, Inches(2.4), [
    "Winners give **currencyservice 4 replicas**: it is called 3.35× per page and throttles first after the frontend",
    "Latency-triggered scalers with SLO-level thresholds never scale currency or productcatalog: KEDA SLO, SHOWAR, "
    "all MicroScaler variants, and **PBScaler in all 6 runs**",
    "PBScaler builds its root-cause graph only from calls already slower than the SLO; a throttled 2 ms leaf never "
    "enters it. KEDA reaches currency only with a 10 ms target (2 of 3 runs)",
], size=16)

# 16 --------------------------------------------------------------------------------- knee scenarios
s = new_slide("Knee scenarios: step, burst, periodic (1 run each)",
              "Loads around the knee (~330 users): step 100/250/400, burst 100→450 in 30 s, periodic 100↔400. Single runs.")
table(s, M, TOP, Inches(7.2), [
    ["Mode", "Step", "Burst", "Periodic"],
    ["none", "0.36", "0.72", "0.70"],
    ["CPU HPA", "0.00", "0.43", "0.17"],
    ["KEDA latency", "0.33", "0.42", "0.43"],
    ["alloc", "0.00", "0.16", "0.09"],
    ["PBScaler", "0.24", "0.73", "0.34"],
    ["DeepScaler", "0.09", "0.00", "0.15"],
], col_w=[2.6, 1.4, 1.4, 1.6], size=16, row_h=Inches(0.46), bold_cells={(6, 2), (4, 3)})
textbox(s, M + Inches(7.5), TOP + Inches(0.1), CW - Inches(7.5), CH, [
    "On the burst, CPU HPA pays its reaction lag (0.43) vs the pre-placed allocation (0.16)",
    "DeepScaler scaled currency to 4 in all three knee scenarios (never on Black Friday) and had **0 %** on the burst",
    "PBScaler again never scaled currency",
    ("One run each: indicative only. Replicates running now", dict(italic=True, color=GREY)),
], size=16)

# 17 --------------------------------------------------------------------------------- training
s = new_slide("Training PBScaler and DeepScaler on this cluster",
              "Training runs (train_mix, 100-500 users) are never evaluation runs.")
half = (CW - Inches(0.4)) // 2
textbox(s, M, TOP, half, CH, [
    ("**PBScaler SLO predictor (random forest)**", dict(bullet=False, size=20)),
    "1,734 rows of (request rate, replicas) → SLO met, from 6 runs",
    "Accuracy 0.86, violation recall 0.75, AUC 0.83",
    "Upstream estimator and seed; only the data loader paths replaced",
    ("**PBScaler as released**", dict(bullet=False, size=20)),
    "Root filter `count + 1 < max` stops services at **3 of 4** replicas (off by one)",
], size=17)
textbox(s, M + half + Inches(0.4), TOP, half, CH, [
    ("**DeepScaler (graph model)**", dict(bullet=False, size=20)),
    "Teacher runs: CPU HPA ×2, KEDA latency ×1; 327 windows of 12 × 30 s",
    "Test error 0.124 pods vs **0.078** for 'keep current replicas'",
    "The model is worse than persistence: data-limited, so its results are a lower bound",
    "Frontend flapped 1↔2 in the smoke run (rounding)",
], size=17)

# 18 --------------------------------------------------------------------------------- corrections
s = new_slide("Corrections and limits", "Stated openly so the next phase does not inherit them.")
textbox(s, M, TOP, CW, CH, [
    ("**Withdrawn after replicates**", dict(bullet=False, size=20)),
    "'Every latency scaler leaves currency at 1': KEDA latency scaled it to 4 in 2 of 3 runs",
    "'KEDA SLO is no better than KEDA latency': medians 0.57 vs 0.36",
    "Single-run headline numbers (CPU HPA 7 %, DeepScaler 29 %) were each mode's best run",
    ("**Changed since 17 Nov (decided before the runs)**", dict(bullet=False, size=20)),
    "Probes made tolerant (timeout 5 s); we are the tenant. Restarts are no longer an SLO term",
    "SLO scored on client p90; per-mode quota so every mode gets exactly 20 service pods",
    "MicroScaler: run as released, plus two documented fixes (optimiser crash; score of the scaled service)",
    ("**Limits**", dict(bullet=False, size=20)),
    "Knee scenarios 1 run each; DeepScaler undertrained; one host, one application",
], size=16)

# 19 --------------------------------------------------------------------------------- next steps
s = new_slide("Next steps (running now)", "Queue started 23 Nov; ~65 runs, ~26 h machine time. Each phase gated.")
table(s, M, TOP, CW, [
    ["Phase", "Runs", "Question"],
    ["PBScaler with the 3-of-4 cap fixed, Black Friday", "3", "Is the cap or the signal the problem?"],
    ["More DeepScaler teacher runs → model v2", "5 + training", "Does more data beat persistence?"],
    ["DeepScaler v2: Black Friday + 3 knee scenarios", "12", "Does v2 place currency on Black Friday?"],
    ["Knee replicates (6 modes ×2) + fixed PBScaler (×3)", "45", "Do the knee single runs hold?"],
], col_w=[6, 1.6, 4.4], size=16, row_h=Inches(0.5))
textbox(s, M, TOP + Inches(2.9), CW, Inches(2.2), [
    "Old models and images are kept, so the knee DeepScaler runs are true replicates",
    "Every cluster change is logged with its undo command; the queue stops on the first failure",
], size=17)

prs.save(OUT)
print(OUT)
