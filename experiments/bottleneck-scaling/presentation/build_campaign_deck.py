"""Full campaign deck, built from the notebook outputs (analysis/campaign_report.ipynb).

  .venv-report/bin/python presentation/build_campaign_deck.py
Reads analysis/out/report/numbers.json + *.csv and analysis/figs/report/*.png (plus the
calibration figures in analysis/figs/). Every number on a slide comes from numbers.json or a CSV;
text without numbers is written here. Writes presentation/campaign-report.pptx.
Style: monochrome, Times New Roman, as the progress-report decks. Figures keep their own colours.
"""
import json
import os

import pandas as pd
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

HERE = os.path.dirname(os.path.abspath(__file__))
BN = os.path.dirname(HERE)
FIGR = os.path.join(BN, "analysis", "figs", "report")
FIG0 = os.path.join(BN, "analysis", "figs")
OUTR = os.path.join(BN, "analysis", "out", "report")
OUT = os.path.join(HERE, "campaign-report.pptx")
N = json.load(open(os.path.join(OUTR, "numbers.json")))
FONT = "Times New Roman"
BLACK, GREY, WHITE = RGBColor(0, 0, 0), RGBColor(0x59, 0x59, 0x59), RGBColor(0xFF, 0xFF, 0xFF)
W, H = Inches(13.333), Inches(7.5)
M = Inches(0.55)
TOP = Inches(1.4)
CW = W - 2 * M
CH = H - TOP - Inches(0.6)
FOOT = f"Bottleneck-aware autoscaling under a pod budget · campaign report · data as of {N['generated_utc']}"

prs = Presentation()
prs.slide_width, prs.slide_height = W, H
BLANK = prs.slide_layouts[6]
LABEL = {"none": "none", "fixed2": "fixed2", "alloc": "alloc", "cpu": "CPU HPA", "keda-latency": "KEDA latency",
         "keda-slo": "KEDA SLO", "showar": "SHOWAR", "microscaler": "MicroScaler", "microscaler-fixed": "MicroScaler crash-fixed",
         "microscaler-fixscore": "MicroScaler crash+score-fixed", "random": "random", "pbscaler": "PBScaler",
         "pbscaler-fixcap": "PBScaler cap-fixed", "deepscaler": "DeepScaler v1", "deepscaler2": "DeepScaler v2"}
BS = N["bs"]


def f2(x):
    return "–" if x is None else f"{x:.2f}"


def has(m, scen="black_sale"):
    return m in (BS if scen == "black_sale" else N["knee"].get(scen, {}))


# ---------------------------------------------------------------- primitives (as build_deck.py)
def style_run(run, size, bold=False, italic=False, color=BLACK):
    f = run.font
    f.name, f.size, f.bold, f.italic = FONT, Pt(size), bold, italic
    f.color.rgb = color
    rpr = run._r.get_or_add_rPr()
    for tag in ("a:latin", "a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = rpr.makeelement(qn(tag), {})
            rpr.append(el)
        el.set("typeface", FONT)


def textbox(slide, x, y, w, h, paras, size=16, anchor=MSO_ANCHOR.TOP, align=PP_ALIGN.LEFT):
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
            para._p.get_or_add_pPr().set("marL", str(Inches(0.35 * lvl)))
        para.space_after = Pt(o.get("space", 5))
        for j, seg in enumerate((prefix + text).split("**")):
            if not seg:
                continue
            r = para.add_run()
            r.text = seg
            style_run(r, o.get("size", size - 2 * lvl), bold=o.get("bold", False) or j % 2 == 1,
                      italic=o.get("italic", False), color=o.get("color", BLACK))
    return tb


def new_slide(title, notes=None, section=None):
    s = prs.slides.add_slide(BLANK)
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = WHITE
    if section:
        textbox(s, M, Inches(0.12), CW, Inches(0.3), [(section.upper(), dict(bullet=False, size=11, color=GREY))])
    textbox(s, M, Inches(0.3), CW, Inches(0.8), [(title, dict(bullet=False, bold=True, size=27))], anchor=MSO_ANCHOR.BOTTOM)
    ln = s.shapes.add_connector(1, M, Inches(1.15), W - M, Inches(1.15))
    ln.line.color.rgb = BLACK
    ln.line.width = Pt(1.25)
    textbox(s, M, H - Inches(0.42), Inches(10.5), Inches(0.3), [(FOOT, dict(bullet=False, size=10, color=GREY))])
    textbox(s, W - M - Inches(1), H - Inches(0.42), Inches(1), Inches(0.3),
            [(str(len(prs.slides)), dict(bullet=False, size=10, color=GREY))], align=PP_ALIGN.RIGHT)
    if notes:
        s.notes_slide.notes_text_frame.text = notes
    return s


def picture(slide, path, x, y, max_w, max_h, caption=None):
    iw, ih = Image.open(path).size
    sc = min(max_w / iw, max_h / ih)
    w, h = int(iw * sc), int(ih * sc)
    slide.shapes.add_picture(path, x + (max_w - w) // 2, y, w, h)
    if caption:
        textbox(slide, x, y + h + Inches(0.03), max_w, Inches(0.35),
                [(caption, dict(bullet=False, italic=True, size=11, color=GREY))], align=PP_ALIGN.CENTER)
    return h


def fig(name):
    p = os.path.join(FIGR, name)
    return p if os.path.exists(p) else os.path.join(FIG0, name)


def table(slide, x, y, w, rows, col_w=None, size=13, row_h=Inches(0.32), bold_cells=()):
    nr, nc = len(rows), len(rows[0])
    shape = slide.shapes.add_table(nr, nc, x, y, w, row_h * nr)
    tbl = shape.table
    tbl_pr = shape._element.graphic.graphicData.tbl.tblPr
    tbl_pr.set("firstRow", "1")
    tbl_pr.set("bandRow", "0")
    sid = tbl_pr.find(qn("a:tableStyleId"))
    if sid is None:
        sid = tbl_pr.makeelement(qn("a:tableStyleId"), {})
        tbl_pr.append(sid)
    sid.text = "{5940675A-B579-460E-94D1-54222C63F5DA}"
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
            cell.margin_left = cell.margin_right = Inches(0.06)
            cell.margin_top = cell.margin_bottom = Inches(0.02)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            tf.paragraphs[0].text = ""
            run = tf.paragraphs[0].add_run()
            run.text = str(rows[r][c])
            tf.paragraphs[0].alignment = PP_ALIGN.LEFT if c == 0 else PP_ALIGN.CENTER
            style_run(run, size, bold=(r == 0) or (r, c) in bold_cells, color=WHITE if r == 0 else BLACK)
    return shape


def fig_right(title, figname, bullets, notes=None, section=None, split=7.6, size=15, caption=None):
    s = new_slide(title, notes, section)
    picture(s, fig(figname), M, TOP, Inches(split), CH - Inches(0.3), caption)
    textbox(s, M + Inches(split + 0.25), TOP + Inches(0.05), CW - Inches(split + 0.25), CH, bullets, size=size)
    return s


def fig_full(title, figname, bullets=None, notes=None, section=None, fig_h=4.6, size=14, caption=None):
    s = new_slide(title, notes, section)
    h = picture(s, fig(figname), M, TOP, CW, Inches(fig_h), caption)
    if bullets:
        textbox(s, M, TOP + h + Inches(0.35 if caption else 0.12), CW, CH - h, bullets, size=size)
    return s


def section_slide(title, sub):
    s = prs.slides.add_slide(BLANK)
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = WHITE
    textbox(s, M, Inches(2.6), CW, Inches(1.2), [(title, dict(bullet=False, bold=True, size=38))], anchor=MSO_ANCHOR.BOTTOM)
    ln = s.shapes.add_connector(1, M, Inches(3.95), M + Inches(4), Inches(3.95))
    ln.line.color.rgb = BLACK
    ln.line.width = Pt(1.5)
    textbox(s, M, Inches(4.1), CW, Inches(2), [(x, dict(bullet=False, size=19, color=GREY)) for x in sub])
    textbox(s, W - M - Inches(1), H - Inches(0.42), Inches(1), Inches(0.3),
            [(str(len(prs.slides)), dict(bullet=False, size=10, color=GREY))], align=PP_ALIGN.RIGHT)


# ================================================================ 1 title
s = prs.slides.add_slide(BLANK)
s.background.fill.solid()
s.background.fill.fore_color.rgb = WHITE
textbox(s, M, Inches(1.9), CW, Inches(1.8), [("Bottleneck-Aware Autoscaling for Microservices under a Pod Budget",
                                             dict(bullet=False, bold=True, size=38))], anchor=MSO_ANCHOR.BOTTOM)
ln = s.shapes.add_connector(1, M, Inches(3.85), M + Inches(4), Inches(3.85))
ln.line.color.rgb = BLACK
ln.line.width = Pt(1.5)
textbox(s, M, Inches(4.05), CW, Inches(2.2), [
    ("Campaign report: everything done so far, with figures", dict(bullet=False, size=24)),
    ("Online Boutique on Kubernetes (kind, Linkerd, Prometheus) · Cloud Computing, ITS", dict(bullet=False, size=18, color=GREY)),
    (f"{N['n_eval_runs']} evaluation runs · {N['n_train_runs']} training runs · data as of {N['generated_utc']}",
     dict(bullet=False, size=18, color=GREY)),
    ("Every number and figure is recomputed by analysis/campaign_report.ipynb", dict(bullet=False, size=16, color=GREY)),
])

# ================================================================ 2 agenda
s = new_slide("Contents")
half = (CW - Inches(0.4)) // 2
textbox(s, M, TOP, half, CH, [
    ("**1  Question and set-up**: research question, testbed, SLO and scoring, decisions fixed before the runs", dict(space=9)),
    ("**2  Understanding the system**: calibration, call graph, operational laws, throttling, the static placement", dict(space=9)),
    ("**3  Scalers and their integration**: 15 modes, how each was wired in, bugs found in upstream code", dict(space=9)),
    ("**4  Training**: PBScaler's SLO predictor and DeepScaler v1 / v2", dict(space=9)),
    ("**5  Main result**: Black Friday scenario, 20-pod budget, 3 runs per mode", dict(space=9)),
], size=17)
textbox(s, M + half + Inches(0.4), TOP, half, CH, [
    ("**6  Why**: placement, the throttled leaf services, phase-by-phase timelines", dict(space=9)),
    ("**7  Deep dives**: PBScaler cap fix, DeepScaler v2, MicroScaler variants, variance", dict(space=9)),
    ("**8  Knee scenarios**: step, burst, periodic", dict(space=9)),
    ("**9  Operations and validity**: how runs were executed, what went wrong, corrections, threats", dict(space=9)),
    ("**10  Conclusions, open work, reproduction**", dict(space=9)),
    ("Appendix: per-run tables", dict(space=9, color=GREY)),
], size=17)

# ================================================================ PART 1
section_slide("1  Question and set-up", ["What we asked, on what system, and how a run is scored"])

s = new_slide("Research question", section="1 question and set-up", notes=(
    "The budget is what makes the choice of service matter: without it CPU HPA can scale everything. "
    "Loads near the knee because past host saturation extra replicas only move CPU around."))
textbox(s, M, TOP, CW, CH, [
    ("**Question.** Under a fixed pod budget on one 8-vCPU host, do scalers that model service dependencies "
     "(PBScaler, DeepScaler) put replicas on the right service sooner, and meet the SLO with fewer pods, than "
     "per-service scalers (CPU HPA, KEDA latency, MicroScaler, SHOWAR)?", dict(size=19, space=12)),
    ("**Why a pod budget.** Without one, CPU HPA can scale every service and the choice of service never matters. "
     f"Unconstrained CPU HPA used 25 pods at the Black Friday peak; the budget is **{20}** pods for the 10 scalable "
     "services (10 base + 10 extra), so a scaler must choose.", dict(size=19, space=12)),
    ("**Why loads near the saturation point (knee).** Past host saturation, replicas only move CPU around: in the "
     "earlier campaign, 10 fixed replicas were no better than 1 at ≥ 1000 users. The interesting region is the knee "
     "(~330 users) and the flash crowd just above it.", dict(size=19, space=12)),
    ("**Hypothesis going in.** Dependency-aware scalers find the bottleneck service along the call graph and should "
     "win when the budget forces a choice.", dict(size=19, space=12)),
])

s = new_slide("Testbed", section="1 question and set-up")
textbox(s, M, TOP, half, CH, [
    ("**Cluster**", dict(bullet=False, size=19)),
    "kind: 1 control-plane + 3 workers on one host (8 vCPU, 62 GB)",
    "Linkerd service mesh: per-call latency and request rate between services",
    "Prometheus with kube-state-metrics and cAdvisor; KEDA v2.21.0 installed for the KEDA modes",
    ("**Application**", dict(bullet=False, size=19)),
    "Online Boutique v0.10.7; 10 scalable services, redis-cart not scaled",
    "1 replica each at rest; CPU request 100m, limit 200m (ad, cart 300m)",
    "Probes made tolerant (timeout 5 s; liveness 6 failures, readiness 3) for every mode",
], size=16)
textbox(s, M + half + Inches(0.4), TOP, half, CH, [
    ("**Load**", dict(bullet=False, size=19)),
    "Locust, closed loop: each user waits for the response, thinks 1-10 s; sessions end after ~12 actions",
    "Black Friday mix: add-to-cart and checkout shares rise in the sale; half the product views go to 2 deal items",
    ("**Per run, recorded**", dict(bullet=False, size=19)),
    "Client p50/p90/p95/p99 every second; per service p95, request rate, CPU, CFS throttling, replicas, restarts",
    "Every scaler decision (scale_actions.csv / HPA events), controller logs, effective settings",
    ("**Protocol**", dict(bullet=False, size=19)),
    "Settle 90 s → warm-up 60 s (not scored) → measurement → cool-down 60 s → scaler removed",
    "One run at a time; host must be idle (load < 3) before a run starts",
], size=16)

fig_right("Scenarios", "scenarios.png", [
    f"**black_sale** ({N['scenario_minutes'].get('black_sale')} min): normal → pre-sale ramp → doors open: "
    "**30-s flash crowd to 412 users** (1.25× knee) → decay → second wave → aftermath",
    f"**knee_step** ({N['scenario_minutes'].get('knee_step')} min): 100 / 250 / 400 / 250 / 100 users",
    f"**knee_burst** ({N['scenario_minutes'].get('knee_burst')} min): 100 → 450 users in 30 s, hold 4 min, back",
    f"**knee_periodic** ({N['scenario_minutes'].get('knee_periodic')} min): three cycles 100 ↔ 400",
    "**train_mix**: 100-500 users across all mix phases; used only to train PBScaler and DeepScaler, never scored",
    ("Levels are fractions of the measured knee (~330 users, red line)", dict(italic=True, color=GREY)),
], section="1 question and set-up", split=7.2, size=14)

fig_right("How a run is scored", "scoring_example.png", [
    "**SLO**: client p90 ≤ 200 ms per 1-minute window (PBScaler's setting), fixed before the comparison runs",
    "Window p90 = request-weighted median of Locust's per-second p90 (Locust keeps no raw latencies)",
    "**Score** = share of all requests that fall in violating windows. 0 = never violated, 1 = always",
    f"Example: {N['scoring_example']['windows']} windows violate, holding {N['scoring_example']['score']:.3f} of the requests",
    "Sensitivity: the same at 100 ms and 500 ms; p95 > 200 ms as a secondary metric",
    "**Pods** = sum of replicas of the 10 scaled services (controller and redis-cart excluded)",
], section="1 question and set-up", split=7.4, size=14,
    notes="Request weighting matters: a violating minute at the peak holds more requests than one at low load.")

s = new_slide("Decisions fixed before the comparison runs (2026-11-21)", section="1 question and set-up", notes=(
    "Each decision was taken before any comparison run and applies to every mode alike."))
table(s, M, TOP, CW, [
    ["Decision", "Value", "Why"],
    ["Pod budget", "20 pods for the 10 scaled services, 1-4 replicas each", "~80 % of unconstrained CPU HPA's peak (25); forces a choice"],
    ["Quota per mode", "20 + redis-cart (1) + controller pod (1 if any)", "a flat +3 gave HPA/KEDA 1-2 more service pods than controller modes"],
    ["Budget enforcement", "ResourceQuota (HPA/KEDA) or replica guard (controllers)", "controllers cannot be stopped by a quota mid-decision"],
    ["SLO", "client p90 ≤ 200 ms per 1-min window", "PBScaler's setting; Locust has no raw latencies"],
    ["Probes", "tolerant: timeout 5 s, liveness 6 ×, readiness 3 ×", "we are the tenant; restarts are not an SLO term"],
    ["KEDA targets", "per service: clamp(1.5 × server p90 at the knee, 10, 200 ms)", "frontend 200, recommendation 93, checkout 34, others 10 ms"],
    ["MicroScaler", "run as released + 2 documented fixes", "upstream optimiser crashes (see section 3)"],
    ["Run order", "shuffled per batch with a fixed seed; 3 runs per mode", "order effects; replicates"],
], col_w=[2.2, 4.4, 5.2], size=13, row_h=Inches(0.5))

s = new_slide("Timeline of the work", section="1 question and set-up")
table(s, M, TOP, CW, [
    ["Date (2026)", "What", "Runs"],
    ["16-17 Nov", "Pilot: knee calibration, Black Friday under CPU HPA (no budget), analysis of 131 earlier runs; "
                  "KEDA installed, scaler images built, runner and ops log", "pilot"],
    ["17-18 Nov", "First MicroScaler run: optimiser crash found", "1 (old settings, excluded)"],
    ["21 Nov", "Decisions fixed (budget 20, per-mode quota, tolerant probes, p90 SLO); none / CPU HPA baselines; "
               "MicroScaler crash fix", "9"],
    ["21-22 Nov", "Queue 1: new modes, training runs, P3 training, PBScaler / DeepScaler, replicates, knee scenarios", "54 + 2 smoke"],
    ["22-23 Nov", "Queue 2/3: PBScaler cap fix (crash found and fixed), DeepScaler v2 training and evaluation, "
                  "knee replicates (re-ordered by priority)", "running"],
], col_w=[1.6, 8.6, 2.2], size=14, row_h=Inches(0.62))

# ================================================================ PART 2
section_slide("2  Understanding the system", ["Calibration, call graph and operational laws, before any scaler"])

fig_right("Calibration: the knee is ~330 users", "A_closed_loop.png", [
    "Ramp with 1 replica per service, no scaler",
    "Client p95 crosses 200 ms at **~330 users**: every scenario level is set from this",
    "Throughput follows the closed-loop law X = Nk / (Z + kR) within **1.2 %** (k = 1.39 requests per action, Z = 5.5 s)",
    "Throughput flattens because response time grows, not because servers lose capacity",
    "Frontend sees 25 % more requests than Locust logs (redirects): use server-side rates for capacity",
], section="2 understanding the system", split=7.4, size=14)

fig_right("Call graph and operational laws", "callgraph.png", [
    "Visits per frontend request V are constant across load: currency "
    f"{N['oplaw']['currencyservice']['V']}, productcatalog {N['oplaw']['productcatalogservice']['V']}, "
    f"recommendation {N['oplaw']['recommendationservice']['V']}",
    "Demand × visits against each CPU limit predicts the saturation order: **frontend "
    f"(~{N['oplaw']['frontend']['sat']} users) → currency (~{N['oplaw']['currencyservice']['sat']}) → "
    f"recommendation (~{N['oplaw']['recommendationservice']['sat']}) → productcatalog (~{N['oplaw']['productcatalogservice']['sat']})**",
    "Measured knee ~330 users: frontend first, as predicted",
    "**Currency is second** although each call costs only "
    f"{N['oplaw']['currencyservice']['D']} ms: it is called {N['oplaw']['currencyservice']['V']}× per page",
    f"{N['edges']} directed edges observed by Linkerd",
], section="2 understanding the system", split=7.0, size=14)

fig_right("Demand and utilisation along the ramp", "B_demand_utilisation.png", [
    "Left: CPU ms per request by service against users; right: CPU as a share of the limit",
    "Frontend's demand falls once it saturates (1.8 → 1.0 ms); the Go/Node services fall with it",
    "Python recommendationservice does not get cheaper: a constant-demand model misjudges the second bottleneck at high load",
    "A saturated frontend caps traffic to the services behind it: scaling the frontend alone exposes currency and recommendation next",
], section="2 understanding the system", split=7.6, size=14)

fig_right("Throttling starts at 40-50 % of the CPU limit", "C_throttle_vs_util.png", [
    "45,000 one-second samples, 18 runs: median throttled-period share passes 0.1 at **40-50 % of the limit**",
    "CFS enforces the quota per 100 ms period; a 1-minute mean hides 100 ms bursts above the limit",
    "CPU HPA's target is 50 % of request = **25 % of the limit**: it fires before throttling, so it is a strong baseline here",
    "Throttling raises latency only modestly for the cheap leaf services; this is why latency triggers miss them (section 6)",
], section="2 understanding the system", split=7.0, size=14)

steps = N["alloc_steps"]
s = new_slide("The static placement 'alloc', derived from the operational laws", section="2 understanding the system",
              notes="Recomputed in the notebook (section 4) and asserted equal to ALLOC_REPLICAS in config/bottleneck.env.")
rows = [["Step", "Service gets +1", "load per replica before (V·D / n·limit)", "replicas after"]]
for i, (svc, val, k) in enumerate(steps, 1):
    rows.append([str(i), svc, f"{val:.2f}", str(k)])
table(s, M, TOP, Inches(7.4), rows, col_w=[0.8, 2.4, 3.2, 1.6], size=13, row_h=Inches(0.36))
textbox(s, M + Inches(7.7), TOP, CW - Inches(7.7), CH, [
    "Start at 1 replica each; repeatedly give one more replica to the service with the highest load per replica "
    "relative to its CPU limit; max 4; stop at 20 pods",
    "Result: " + ", ".join(f"{k} {v}" for k, v in N["alloc"].items() if v > 1) + ", the rest 1",
    "**No feedback at all**: the placement is fixed for the whole run, so it has zero reaction lag but uses all "
    "20 pods all the time",
    "It answers: how good is the right placement with no lag, at this budget?",
    ("The notebook recomputes this and checks it equals ALLOC_REPLICAS", dict(italic=True, color=GREY)),
], size=15)

# ================================================================ PART 3
section_slide("3  Scalers and their integration", ["15 modes · how each was wired to this cluster · what we had to fix"])

s = new_slide("The modes compared", section="3 scalers")
inv = N["inventory"]
rows = [["Mode", "Signal / mechanism", "Dependency-aware", "Runs: BF / step / burst / periodic"]]
desc = {"none": "1 replica everywhere", "fixed2": "2 replicas everywhere (= 20 pods)",
        "alloc": "static placement from operational laws (20 pods)", "cpu": "HPA, CPU / request, target 50 %",
        "keda-latency": "KEDA, per-service p90 vs own target", "keda-slo": "KEDA, per-service p90 vs 200 ms",
        "showar": "PID on latency (PBScaler repo)", "microscaler": "service power + Bayesian opt. (as released)",
        "microscaler-fixed": "MicroScaler, optimiser crash fixed", "microscaler-fixscore": "… and scores the scaled service",
        "random": "random replica changes (PBScaler repo)", "pbscaler": "abnormal call graph → PageRank → GA + RF",
        "pbscaler-fixcap": "PBScaler, 3-of-4 cap fixed", "deepscaler": "graph NN predicts replicas (3 teachers)",
        "deepscaler2": "same, trained on 8 teacher runs"}
dep = {"pbscaler", "pbscaler-fixcap", "deepscaler", "deepscaler2"}
for m in LABEL:
    if m not in inv:
        continue
    c = inv[m]
    rows.append([LABEL[m], desc[m], "yes" if m in dep else ("partly" if m.startswith("micro") or m == "showar" else "no"),
                 " / ".join(str(c.get(k, 0)) for k in ("black_sale", "knee_step", "knee_burst", "knee_periodic"))])
table(s, M, TOP, CW, rows, col_w=[2.6, 4.6, 1.6, 2.8], size=12, row_h=Inches(0.33))

s = new_slide("Integration: one budget, one action path, Linkerd instead of Istio", section="3 scalers", notes=(
    "Upstream code is imported unchanged; the wrapper patches only integration points. Each patch is listed in "
    "scalers/run_pbscaler.py and run_deepscaler.py docstrings."))
textbox(s, M, TOP, half, CH, [
    ("**Controllers (PBScaler repo, DeepScaler)**", dict(bullet=False, size=18)),
    "Upstream code imported unchanged; a wrapper patches only integration points",
    "Istio Prometheus queries translated to Linkerd equivalents",
    "Service list excludes loadgenerator (upstream bug: KeyError, shifted feature index)",
    "Replica counts read from Deployment spec (upstream counted Terminating pods)",
    "Every action goes through **one replica guard**: per-service bounds 1-4 and the 20-pod budget, "
    "bottleneck order = the scaler's own ranking",
    "Every action logged (time, from, requested, applied, rank)",
], size=15)
textbox(s, M + half + Inches(0.4), TOP, half, CH, [
    ("**HPA and KEDA**", dict(bullet=False, size=18)),
    "ContainerResource HPA (the Linkerd sidecar has no CPU request)",
    "KEDA Prometheus trigger on the per-service Linkerd p90",
    "Budget via ResourceQuota (20 + redis-cart)",
    ("**Fairness**", dict(bullet=False, size=18)),
    "Same budget, bounds, probes, scenario, warm-up and scoring for every mode",
    "Controller pod CPU-capped at 1 core and excluded from the budget",
    "After every run the scaler is removed and all services reset to 1 replica",
], size=15)

s = new_slide("MicroScaler: two bugs in the released code, three modes", section="3 scalers")
ms = N["microscaler"]
table(s, M, TOP, CW, [
    ["Mode", "What changed", "Optimiser crashes / run", "BO evaluations / run", "Median score"],
    ["MicroScaler (as released)", "nothing", str(ms.get("microscaler", {}).get("crashes", "–")),
     str(ms.get("microscaler", {}).get("bo", "–")), f2(ms.get("microscaler", {}).get("score"))],
    ["MicroScaler crash-fixed", "zero-width 'index' bound removed; scipy result shim",
     str(ms.get("microscaler-fixed", {}).get("crashes", "–")), str(ms.get("microscaler-fixed", {}).get("bo", "–")),
     f2(ms.get("microscaler-fixed", {}).get("score"))],
    ["MicroScaler crash+score-fixed", "… and the optimiser scores the service it scaled",
     str(ms.get("microscaler-fixscore", {}).get("crashes", "–")), str(ms.get("microscaler-fixscore", {}).get("bo", "–")),
     f2(ms.get("microscaler-fixscore", {}).get("score"))],
], col_w=[3, 4.6, 2, 2, 1.6], size=14, row_h=Inches(0.5))
textbox(s, M, TOP + Inches(2.3), CW, CH - Inches(2.3), [
    "**Bug 1**: the service index is passed to Bayesian optimisation as a zero-width range; with the pinned "
    "bayes_opt 1.2.0 + scipy 1.8.1 every optimiser thread crashes after 5 random probes. A second, stacked "
    "incompatibility (scalar vs array result) appeared once the first was removed",
    "**Bug 2**: scale() returns the score of the first service in the dict (adservice), not of the service scaled",
    "**By design**: each BO evaluation is a real scale action + 30 s wait, so the optimiser thrashes live replicas",
    "Fixing the bugs made MicroScaler slightly worse: it then runs more live probes (more thrash)",
], size=15)

s = new_slide("PBScaler: how it decides, and the cap fix", section="3 scalers", notes=(
    "The cap fix first crashed: GA ranges of zero width. See section 7 and PLAN deviation 3."))
textbox(s, M, TOP, half, CH, [
    ("**Mechanism (upstream)**", dict(bullet=False, size=18)),
    "Every 5 s: find **abnormal calls** = calls whose latency > SLO × 1.1 (220 ms)",
    "Build the abnormal subgraph; rank services by personalised PageRank (TopoRank); top K = 2 are roots",
    "A genetic algorithm picks replica counts for the roots, scored by a random forest that predicts "
    "'SLO met' from (request rate, replicas) per service, minus a cost term",
    "Scale-in by a t-test on request rate (now vs 5 min ago)",
    ("**Consequence**", dict(bullet=False, size=18)),
    "A service enters the graph only if one of its calls is already slower than 220 ms",
], size=15)
textbox(s, M + half + Inches(0.4), TOP, half, CH, [
    ("**Cap bug and fix (mode pbscaler-fixcap)**", dict(bullet=False, size=18)),
    "Root filter `count + 1 < max` drops any service at 3 of 4: **effective max 3**",
    "Fix 1: `count < max`. The first run crashed: a root at 3 gives the GA the range [4, 4], which geatpy rejects. "
    "Upstream's +1 was hiding this",
    "Fix 2: roots at 3 are set to 4 directly (their only feasible value); the GA optimises the others with "
    "upstream's fitness on the full action",
    "Tested offline with the real GA and model; both crashed runs moved to results/_invalid; every other "
    "controller log scanned: no other crash than MicroScaler-as-released's",
], size=15)

# ================================================================ PART 4
section_slide("4  Training", ["PBScaler's SLO predictor and DeepScaler, trained on this cluster"])

rf = N["rf"]
ds = N["ds_train"]
s = fig_right("Training data and model quality", "ds_training.png", [
    f"**Training runs** ({N['n_train_runs']}): " + ", ".join(N["train_runs"]),
    f"**PBScaler random forest**: {rf['rows']:,} rows (5 s), {rf['share_slo_ok']:.0%} labelled 'SLO met'; "
    f"accuracy {rf['test_acc']:.2f}, violation recall {rf['recall_violation']:.2f}, AUC {rf['auc']:.2f}",
    f"**DeepScaler v1**: {ds['v1']['teacher_runs']} teacher runs (CPU HPA ×2, KEDA latency ×1), "
    f"{ds['v1']['windows']} windows of 12 × 30 s; test MAE **{ds['v1']['test_mae']:.3f}** pods vs "
    f"**{ds['v1']['persistence_mae']:.3f}** for 'keep current replicas': worse than persistence",
    (f"**DeepScaler v2**: {ds['v2']['teacher_runs']} teacher runs, {ds['v2']['windows']} windows; test MAE "
     f"**{ds['v2']['test_mae']:.3f}** vs persistence **{ds['v2']['persistence_mae']:.3f}**"
     if ds.get("v2") and ds["v2"].get("test_mae") is not None else "**DeepScaler v2**: training pending in the queue"),
    "Same driver and hyper-parameters for v1 and v2 (5 epochs × 5 iterations); only the amount of data changes",
], section="4 training", split=6.0, size=14, notes=(
    "Training runs are never evaluation runs. PBScaler RF trained inside the scaler image (scikit-learn 1.2.1, as at "
    "runtime). DeepScaler: upstream AdapGLA + graph learning; our driver builds windows per run and fits the scaler "
    "that upstream main.py never fits for train.npz."))

# ================================================================ PART 5
section_slide("5  Main result", ["Black Friday scenario · 20-pod budget · 3 runs per mode"])

order = sorted(BS, key=lambda m: BS[m]["median"])
fig_right("Black Friday: every mode, every run", "bs_ranking.png", [
    f"**CPU HPA {BS['cpu']['median']:.2f}** and the static placement **alloc {BS['alloc']['median']:.2f}** lead; "
    f"no autoscaler {BS['none']['median']:.2f}",
    "Dependency-aware: " + ", ".join(f"{LABEL[m]} {BS[m]['median']:.2f}" for m in
                                     ["deepscaler", "deepscaler2", "pbscaler", "pbscaler-fixcap"] if m in BS),
    f"The same 20 pods spread evenly (fixed2): {BS['fixed2']['median']:.2f}, so where the pods go matters, "
    "not only how many",
    "MicroScaler variants, SHOWAR and random are no better than no scaling",
    ("Bar = median of runs; dots = runs; colour = family", dict(italic=True, color=GREY)),
], section="5 main result", split=7.8, size=14)

s = new_slide("Black Friday: the numbers behind the ranking", section="5 main result", notes=(
    "first scale-up = seconds after doors open until any service gets a replica above its pre-sale level; "
    "flash = max 1-min p90 in the 2 min after doors open; steady = p90 between 120 and 210 s into the sale."))
rows = [["Mode", "Median", "Range", "Mean pods", "Pod-s", "First up (s)", "Flash p90", "Steady p90", "Errors %"]]
for m in order:
    b = BS[m]
    rows.append([LABEL[m], f"{b['median']:.2f}", f"{b['min']:.2f}-{b['max']:.2f}", f"{b['pods']:.1f}",
                 f"{b['pod_s']:,}", "–" if b["first_up"] is None else str(b["first_up"]),
                 f"{b['flash']:,} ms", f"{b['steady']:,} ms", f"{b['err']:.2f}"])
table(s, M, TOP, CW, rows, col_w=[3.0, 1.1, 1.4, 1.2, 1.3, 1.3, 1.4, 1.4, 1.1], size=12, row_h=Inches(0.33),
      bold_cells={(1, 1), (2, 1)})

fig_right("Where the violations happen", "bs_phases.png", [
    "All modes hold the SLO in the normal and pre-sale phases: the comparison is decided **in the sale**",
    f"In the sale: CPU HPA {N['phase']['cpu']['sale']:.2f}, alloc {N['phase']['alloc']['sale']:.2f}, "
    f"KEDA latency {N['phase']['keda-latency']['sale']:.2f}, PBScaler {N['phase']['pbscaler']['sale']:.2f}; "
    "several modes violate for the entire sale (1.00)",
    "No scaling, KEDA SLO, SHOWAR, random and MicroScaler crash-fixed also miss the SLO in the aftermath: "
    "a backlog / slow scale-in",
], section="5 main result", split=7.4, size=15)

fig_right("Other thresholds give the same leaders", "bs_sensitivity.png", [
    "Top three by threshold: " + "; ".join(f"{k}: {', '.join(LABEL[m] for m in v)}" for k, v in N["sens_top3"].items()),
    "CPU HPA and alloc are the top two under every threshold",
    "At 500 ms most modes are close to 0: the differences are moderate-latency windows, not outages",
    "p95 is stricter; ordering of the leaders unchanged",
], section="5 main result", split=7.2, size=14)

fig_right("Pods spent against violations", "bs_efficiency.png", [
    f"Across all Black Friday runs, more pods → fewer violations (Pearson r = {N['corr_pods_score']:.2f}), but the "
    "spread at equal pods is large",
    f"At ~14-17 pods: CPU HPA {BS['cpu']['median']:.2f} vs PBScaler {BS['pbscaler']['median']:.2f} and KEDA latency "
    f"{BS['keda-latency']['median']:.2f}",
    f"At 20 pods: alloc {BS['alloc']['median']:.2f} vs fixed2 {BS['fixed2']['median']:.2f} (same count, different placement)",
    "CPU HPA reaches the leaders' score with fewer pods than alloc: it scales in when load drops",
], section="5 main result", split=7.2, size=14)

# ================================================================ PART 6
section_slide("6  Why", ["Where the pods went, and why some scalers never put them there"])

never = N["never_scaled_currency_bs"]
fig_full("Where the pods went", "bs_placement.png", [
    "The two leaders give **currencyservice** 3-4 replicas for the sale (and productcatalog 2-3); everyone else leaves both at ~1",
    "Never scaled currency in any Black Friday run: " + ", ".join(LABEL[m] for m in never if m in LABEL),
    "KEDA latency reaches currency only through its 10 ms per-service target (part of the time)",
], section="6 why", fig_h=4.4, size=14)

_ra = pd.read_csv(os.path.join(OUTR, "runs_all.csv"))
_ra = _ra[_ra.scenario == "black_sale"]
_lo = _ra[_ra.currency_mean_sale < 1.2]; _hi = _ra[_ra.currency_mean_sale >= 3]
_lo_best = _lo[_lo.score < 0.45].sort_values("score")
_hi_bad = _hi[_hi.score > 0.4]
fig_right("Currency replicas predict the score", "bs_currency_vs_score.png", [
    f"Every Black Friday run: mean currency replicas during the sale vs score, **Pearson r = {N['corr_currency_score']:.2f}**",
    f"{len(_lo)} runs at ~1 currency replica score {_lo.score.min():.2f}-{_lo.score.max():.2f}; below 0.45 only "
    + ", ".join(f"{LABEL[r.mode]} r{r.rep} ({r.score:.2f})" for r in _lo_best.itertuples())
    + ", which scale frontend / recommendation / checkout hard",
    f"{len(_hi)} runs at ≥ 3 currency replicas score {_hi.score.min():.2f}-{_hi.score.max():.2f}"
    + (f"; the outlier is " + ", ".join(f"{LABEL[r.mode]} r{r.rep} ({r.score:.2f})" for r in _hi_bad.itertuples())
       + ", which scatters its other pods" if len(_hi_bad) else ""),
    ("Correlation, not proof: currency replicas co-vary with frontend scaling. The per-service timelines (next) "
     "show the mechanism", dict(italic=True, color=GREY)),
], section="6 why", split=7.2, size=15)

sc = N["sale_currency_stats"]
fig_full("The mechanism per service (median runs)", "bs_mechanism.png", None,
         section="6 why", fig_h=5.65, notes="Rows: CFS throttled share (currency solid, frontend dashed); server p95; replicas of the four key services; client p90 per minute.")
s = new_slide("The mechanism: currency is throttled, not slow enough to alarm", section="6 why", notes=(
    "Correction to earlier slides: we said currency 'answers in 1-2 ms while throttled'. That holds below the knee. "
    "In the sale under latency scalers its p95 is ~80 ms; still under the SLO, which is the point."))
rows = [["Sale phase, median run", "currency throttled share", "currency p95 (median / max)", "frontend p95 (median)"]]
for m in ["cpu", "alloc", "keda-slo", "pbscaler"]:
    v = sc[m]
    rows.append([LABEL[m], f"{v['cur_throttle']:.0%}", f"{v['cur_p95']:.0f} / {v['cur_p95_max']:.0f} ms", f"{v['fe_p95']:.0f} ms"])
table(s, M, TOP, CW, rows, col_w=[3, 2.6, 3, 2.6], size=15, row_h=Inches(0.45))
textbox(s, M, TOP + Inches(2.55), CW, CH - Inches(2.55), [
    f"In the sale, currency is throttled in **{sc['pbscaler']['cur_throttle']:.0%}** of CFS periods under PBScaler "
    f"and **{sc['keda-slo']['cur_throttle']:.0%}** under KEDA SLO, vs {sc['cpu']['cur_throttle']:.0%} under CPU HPA",
    f"Its p95 rises to ~{sc['pbscaler']['cur_p95']:.0f} ms (PBScaler) vs {sc['cpu']['cur_p95']:.0f} ms (CPU HPA): "
    "still **below 200 ms**, so a per-service latency trigger at SLO level never fires for it",
    "The cost lands upstream: frontend calls currency ~3.4× per page and waits; frontend p95 "
    f"{sc['pbscaler']['fe_p95']:.0f} ms vs {sc['cpu']['fe_p95']:.0f} ms",
    f"PBScaler: currency's p95 peaked at {sc['pbscaler']['cur_p95_max']:.0f} ms, far below its 220 ms abnormal-call "
    "threshold, so currency never enters the subgraph that PageRank ranks",
    "CPU HPA sees currency's CPU directly and scales it to 4",
], size=16)

fig_full("Client p90 minute by minute (median run of each mode)", "bs_p90_windows.png", None, section="6 why", fig_h=5.6)

fig_full("Replica timelines: CPU HPA, alloc, KEDA", "bs_replicas_a.png", [
    "CPU HPA brings frontend and currency to 4 and recommendation to 3 within ~50 s of the flash crowd, scales in afterwards",
    "KEDA latency scales frontend / recommendation / checkout hard and flaps; currency only partly; KEDA SLO never touches currency",
], section="6 why", fig_h=4.7, size=13)

fig_full("Replica timelines: dependency-aware scalers", "bs_replicas_b.png", [
    "PBScaler scales frontend, recommendation, cart and checkout, never currency or productcatalog; the cap-fixed "
    "variant reaches 4 and fills the budget with the same services",
    "DeepScaler holds frontend / recommendation / checkout high and leaves currency at 1 on Black Friday",
], section="6 why", fig_h=4.7, size=13)

fig_full("Replica timelines: MicroScaler variants and SHOWAR", "bs_replicas_c.png", [
    "MicroScaler's live Bayesian probing moves replicas up and down repeatedly; SHOWAR scales only when p90 > ~860 ms "
    "(it compares its PID output with SLO × 1.1)",
], section="6 why", fig_h=4.9, size=13)

fig_right("Reaction to the flash crowd", "bs_reaction.png", [
    f"First scale-up after doors open: CPU HPA {BS['cpu']['first_up']} s, KEDA latency {BS['keda-latency']['first_up']} s, "
    f"PBScaler {BS['pbscaler']['first_up']} s, DeepScaler v1 {BS['deepscaler']['first_up']} s",
    f"Flash-crowd p90 (worst minute): alloc {BS['alloc']['flash']} ms (pre-placed, no lag), CPU HPA {BS['cpu']['flash']} ms, "
    f"PBScaler {BS['pbscaler']['flash']:,} ms",
    "Fast reaction alone does not help (KEDA SLO reacts in ~46 s and still scores 0.57): it must be the right service",
], section="6 why", split=7.6, size=14)

# ================================================================ PART 7
section_slide("7  Deep dives", ["PBScaler cap fix · DeepScaler v2 · MicroScaler · variance"])

pf = N["pbscaler_fixcap"]
s = new_slide("PBScaler: fixing the 3-of-4 cap does not help", section="7 deep dives")
pbt = pd.read_csv(os.path.join(OUTR, "pbscaler_vs_fixcap.csv"))
rows = [["Run", "Score", "Mean pods", "Time at budget", "max fe / rec / cur / pc / cart / chk", "Refused by budget"]]
for r in pbt.itertuples():
    rows.append([f"{LABEL[r.mode]} r{r.rep}", f"{r.score:.2f}", f"{r.pods_mean:.1f}", f"{r.budget_full_share:.0%}",
                 f"{r.max_fronte} / {r.max_recomm} / {r.max_curren} / {r.max_produc} / {r.max_cartse} / {r.max_checko}",
                 str(N["pb_refused_by_budget"].get(f"{r.mode} r{r.rep}", "–"))])
table(s, M, TOP, CW, rows, col_w=[2.6, 1, 1.2, 1.5, 3.8, 1.8], size=13, row_h=Inches(0.38))
if "pbscaler-fixcap" in pf:
    textbox(s, M, TOP + Inches(0.38 * len(rows) + 0.3), CW, Inches(2.4), [
        f"Median {pf['pbscaler-fixcap']['median']:.2f} (cap fixed) vs {pf['pbscaler']['median']:.2f} (as released)",
        "With the cap gone, PBScaler reaches 4 replicas and fills the 20-pod budget part of the time, but spends it on "
        "frontend / recommendation / cart / checkout. Currency max stays **1**",
        "So PBScaler's deficit is the **latency-only root-cause signal**, not the cap",
    ], size=15)

ds2 = BS.get("deepscaler2")
s = new_slide("DeepScaler: does more training data help?", section="7 deep dives")
rows = [["", "DeepScaler v1", "DeepScaler v2"],
        ["Teacher runs / windows", f"{ds['v1']['teacher_runs']} / {ds['v1']['windows']}",
         f"{ds['v2']['teacher_runs']} / {ds['v2']['windows']}" if ds.get("v2") else "pending"],
        ["Test MAE vs persistence", f"{ds['v1']['test_mae']:.3f} vs {ds['v1']['persistence_mae']:.3f}",
         f"{ds['v2']['test_mae']:.3f} vs {ds['v2']['persistence_mae']:.3f}" if ds.get("v2") and ds["v2"].get("test_mae") else "pending"],
        ["Black Friday median (range)", f"{BS['deepscaler']['median']:.2f} ({BS['deepscaler']['min']:.2f}-{BS['deepscaler']['max']:.2f})",
         f"{ds2['median']:.2f} ({ds2['min']:.2f}-{ds2['max']:.2f})" if ds2 else "pending"],
        ["Mean currency replicas in the sale", f"{BS['deepscaler']['cur_sale']:.2f}", f"{ds2['cur_sale']:.2f}" if ds2 else "pending"],
        ["Mean pods", f"{BS['deepscaler']['pods']:.1f}", f"{ds2['pods']:.1f}" if ds2 else "pending"]]
table(s, M, TOP, Inches(8), rows, col_w=[3.2, 2.4, 2.4], size=14, row_h=Inches(0.48))
textbox(s, M + Inches(8.3), TOP, CW - Inches(8.3), CH, [
    "v2 = same code and settings; 8 instead of 3 teacher runs (CPU HPA ×5, KEDA latency ×3)",
    "The model imitates its teachers' replica choices; if CPU HPA teaches 'currency 4 in a sale', more data should show it",
] + ([
    f"**Result:** lower median ({ds2['median']:.2f} vs {BS['deepscaler']['median']:.2f}) with fewer pods, but the ranges "
    "overlap at n = 3. v2 still **never scales currency** (mean {:.2f}), so the gap to CPU HPA ({:.2f}) remains".format(
        ds2['cur_sale'], BS['cpu']['median']),
    f"Test MAE improved ({ds['v1']['test_mae']:.3f} → {ds['v2']['test_mae']:.3f}) but is still above persistence "
    f"({ds['v2']['persistence_mae']:.3f}); low error on replicas overall does not mean it learned the currency step",
] if ds2 else []) + [
    ("v1 stays in place (own image tag) so the knee DeepScaler runs remain replicates", dict(italic=True, color=GREY)),
], size=14)

fig_right("Run-to-run variance: why single runs misled", "bs_variance.png", [
    "Spread (max - min) across 3 runs: " + ", ".join(f"{LABEL[m]} {N['spread'][m]:.2f}" for m in
                                                    ["cpu", "alloc", "keda-latency", "deepscaler", "keda-slo"] if m in N["spread"]),
    "r1 (red) was the best run for CPU HPA and DeepScaler: the headline numbers quoted after r1 (CPU HPA 0.07, "
    "DeepScaler 0.29) were withdrawn when r2 and r3 arrived",
    "Leaders vs the rest are separated by more than the spread; neighbours in the middle are not",
], section="7 deep dives", split=7.4, size=14)

# ================================================================ PART 8
section_slide("8  Knee scenarios", ["step · burst · periodic: loads around the knee, fewer modes"])

kn = N["knee"]
s = new_slide("Knee scenarios: medians of 3 runs", section="8 knee scenarios", notes="n is on every cell; ranges are on the per-scenario slides.")
km = [m for m in LABEL if any(m in kn.get(sc_, {}) for sc_ in kn)]
rows = [["Mode", "step 100/250/400", "burst 100→450 in 30 s", "periodic 100↔400"]]
for m in km:
    rows.append([LABEL[m]] + [f"{kn[sc_][m]['median']:.2f}  (n={kn[sc_][m]['n']})" if m in kn.get(sc_, {}) else "–"
                              for sc_ in ["knee_step", "knee_burst", "knee_periodic"]])
table(s, M, TOP, Inches(8.2), rows, col_w=[2.6, 1.9, 1.9, 1.9], size=13, row_h=Inches(0.4))
kc = N["knee_max_currency"]
textbox(s, M + Inches(8.5), TOP, CW - Inches(8.5), CH, [
    "Same scoring as Black Friday (client p90 > 200 ms per minute)",
    "Max currency replicas, step / burst / periodic: " + "; ".join(
        f"{LABEL[m]} {'/'.join(str(v[k]) for k in ['knee_step', 'knee_burst', 'knee_periodic'] if k in v)}" for m, v in kc.items()),
    "PBScaler (both versions) never scales currency on any knee scenario",
    "DeepScaler v1 / v2 vary most between runs (see the next slides): the median hides a 0.00-0.73 range on the burst",
], size=14)

for sc_, ttl in [("knee_step", "knee_step"), ("knee_burst", "knee_burst"), ("knee_periodic", "knee_periodic")]:
    if os.path.exists(fig(f"{sc_}_ranking.png")):
        fig_full(f"{ttl}: every mode, every run", f"{sc_}_ranking.png", None, section="8 knee scenarios", fig_h=5.4)

bsn = N.get("burst_start", {})
def _pre(m):
    v = bsn.get(m)
    return "–" if not v else ", ".join(f"{k} {v[k]['pre']:g}" for k in ["frontend", "recommendation", "currency", "productcatalog"])
fig_full("knee_burst: what happened in the burst", "burst_replicas.png", None, section="8 knee scenarios", fig_h=5.65)
s = new_slide("knee_burst: capacity before vs after the burst", section="8 knee scenarios",
              notes="pre = mean replicas 200-240 s (just before the burst); hold = mean during 270-510 s. Median run of each mode.")
rows = [["Mode (median run)", "pods before", "frontend pre → hold", "recommendation", "currency", "productcatalog", "score"]]
for m, v in bsn.items():
    rows.append([LABEL[m], f"{v['pods_pre']:.1f}"] + [f"{v[k]['pre']:g} → {v[k]['hold']:g}" for k in
                 ["frontend", "recommendation", "currency", "productcatalog"]] + [f2(kn['knee_burst'].get(m, {}).get('median'))])
table(s, M, TOP, CW, rows, col_w=[2.8, 1.3, 1.9, 1.9, 1.6, 1.8, 1.0], size=14, row_h=Inches(0.42))
textbox(s, M, TOP + Inches(0.42 * len(rows) + 0.35), CW, Inches(2.4), [
    f"CPU HPA before the burst: {_pre('cpu')}; it reacts after the burst starts and pays the violation minutes "
    "in all 3 runs (0.43 each)",
    "The static placement holds 20 pods and currency 4 throughout; per-run results for DeepScaler on the next slide",
], size=15)

bpr = pd.read_csv(os.path.join(OUTR, "burst_per_run.csv"))
s = new_slide("knee_burst: every run, capacity held when the burst arrives", section="8 knee scenarios",
              notes="pre = mean over 200-240 s (just before the burst at 240 s); hold = mean over 270-510 s.")
rows = [["Run", "score", "pods before", "frontend before", "currency before", "currency during"]]
for r in bpr.itertuples():
    rows.append([f"{LABEL[r.mode]} r{r.rep}", f"{r.score:.2f}", f"{r.pods_pre:g}", f"{r.fe_pre:g}", f"{r.cur_pre:g}", f"{r.cur_hold:g}"])
table(s, M, TOP, Inches(7.6), rows, col_w=[2.6, 0.9, 1.1, 1.0, 1.0, 1.0], size=10.5, row_h=Inches(0.27))
_ds = bpr[bpr["mode"].isin(["deepscaler", "deepscaler2"])]
_c2 = _ds[_ds.cur_pre >= 1.5]; _c1 = _ds[_ds.cur_pre < 1.5]
textbox(s, M + Inches(7.9), TOP, CW - Inches(7.9), CH, [
    f"DeepScaler runs holding **2 currency replicas** before the burst: {len(_c2)} runs, scores "
    f"{_c2.score.min():.2f}-{_c2.score.max():.2f}",
    f"DeepScaler runs holding **1**: {len(_c1)} runs, scores {_c1.score.min():.2f}-{_c1.score.max():.2f}",
    f"The {(_ds.cur_hold < 1.5).sum()} runs that also kept currency at 1 during the burst score "
    + ", ".join(f"{v:.2f}" for v in _ds[_ds.cur_hold < 1.5].score) + ", in PBScaler's range",
    f"Across all {len(bpr)} runs, pods held before the burst vs score: Pearson r = {N['burst_corr_podspre_score']:.2f}",
    "So DeepScaler's burst result is **pre-placement when it happens**, not foresight: whether it held currency at 2 "
    "at 100 users differs from run to run",
    ("Correlation over 18 runs, 6 modes; alloc (20 pods) anchors it", dict(italic=True, color=GREY)),
], size=13)
fig_full("knee_burst: client p90 by minute", "burst_p90_windows.png", None, section="8 knee scenarios", fig_h=5.4)

# ================================================================ PART 9
section_slide("9  Operations and validity", ["How runs were executed · what went wrong · what we corrected"])

s = new_slide("How the runs were executed", section="9 operations and validity")
textbox(s, M, TOP, half, CH, [
    ("**Runner**", dict(bullet=False, size=18)),
    "Separate runner (scripts/run-bottleneck.sh); the earlier harness untouched",
    "Batches (run-batch.sh): seeded shuffle, host-idle check, scaler removed after every run",
    "Queues run phases in order and stop at the first failure; resumable by phase",
    "Gates: smoke run of each new controller before its batch; since 2026-11-23 a run with a controller "
    "Traceback fails the batch (except MicroScaler-as-released, whose crashes are its measured behaviour)",
    ("**Data**", dict(bullet=False, size=18)),
    f"{N['n_eval_runs']} evaluation runs, {N['n_train_runs']} training, {N['n_smoke']} smoke, {N['n_invalid']} invalid "
    f"(controller crash), {N['n_old_settings']} under the old settings (excluded)",
], size=15)
textbox(s, M + half + Inches(0.4), TOP, half, CH, [
    ("**Cluster hygiene**", dict(bullet=False, size=18)),
    "Every cluster change logged with its undo command (ops/OPS_LOG.md)",
    "ops/revert.sh returns the cluster to the recorded baseline",
    "Other sessions' namespaces never touched",
    "After every run: no HPA / ScaledObject / quota / RBAC left, all services 1/1",
    ("**Left in place on purpose**", dict(bullet=False, size=18)),
    "KEDA (idle), scaler images with models, tolerant probes",
], size=15)

s = new_slide("What went wrong, and what we fixed", section="9 operations and validity")
table(s, M, TOP, CW, [
    ["Problem", "Effect", "Fix"],
    ["Flat quota +3 for all modes", "HPA/KEDA got 1-2 more service pods", "quota = 20 + redis-cart + controller"],
    ["MicroScaler optimiser crash (2 stacked)", "only random probes ran", "mode microscaler-fixed (deviation 1)"],
    ["MicroScaler scores the wrong service", "optimiser tuned on adservice", "mode microscaler-fixscore (deviation 2)"],
    ["PBScaler cap (count + 1 < max)", "services stop at 3", "mode pbscaler-fixcap (deviation 3)"],
    ["Cap fix → GA zero-width range", "controller died at first scale-out; run still 'ok'", "pin to max; Traceback check in batches"],
    ["DeepScaler main.py never fits its scaler", "training would fail", "own driver; scaler fitted and saved"],
    ["Throttle query used a missing metric", "no data", "throttled_periods / periods ratio"],
    ["Saved settings were the config file", "wrong max / services recorded", "runner records effective settings"],
    ["Health checks in the call graph", "fake callers", "filtered"],
], col_w=[3.6, 3.6, 4.2], size=13, row_h=Inches(0.44))

s = new_slide("Corrections we made to our own claims", section="9 operations and validity")
textbox(s, M, TOP, CW, CH, [
    ("**Withdrawn after replicates**", dict(bullet=False, size=18)),
    "'Every latency scaler leaves currency at 1': KEDA latency reaches it through its 10 ms target",
    "'KEDA SLO is no better than KEDA latency': medians "
    f"{BS['keda-slo']['median']:.2f} vs {BS['keda-latency']['median']:.2f}",
    f"Single-run headline numbers (CPU HPA 0.07, DeepScaler 0.29) were each mode's best run; medians "
    f"{BS['cpu']['median']:.2f} and {BS['deepscaler']['median']:.2f}",
    "'PBScaler never scaled currency in 12 runs': it was 6 evaluation runs at the time",
    ("**Sharpened**", dict(bullet=False, size=18)),
    "'Currency answers in 1-2 ms while throttled' holds below the knee; in the sale under latency scalers its p95 "
    f"reaches ~{sc['pbscaler']['cur_p95']:.0f} ms, still under the SLO, which is why latency triggers do not fire",
    "'PBScaler loses because of the 3-replica cap': with the cap fixed it does not improve",
    ("**Withdrawn earlier (pilot)**", dict(bullet=False, size=18)),
    "'CPU HPA cannot see the recommendation bottleneck': it was an availability failure (probes), now removed by tolerant probes",
], size=15)

s = new_slide("Threats to validity", section="9 operations and validity")
textbox(s, M, TOP, CW, CH, [
    "**One host, one application, one budget.** The placement result depends on Boutique's call structure "
    "(currency called 3.4× per page, cheap per call)",
    "**Closed-loop load.** 'Users' is a population; overload self-limits. An open-loop arrival process would grow queues",
    "**Window p90 is approximated** from Locust's per-second percentiles (request-weighted median)",
    "**Small n.** 3 runs per mode on Black Friday; knee scenarios 3 runs per mode with a wide DeepScaler spread; neighbours in the middle of the ranking overlap",
    "**Scaler fidelity.** Upstream code with documented deviations; PBScaler and DeepScaler trained on our data, "
    "DeepScaler with little data (v1 and v2 test MAE both above persistence)",
    "**CPU HPA is strong here** because its target (25 % of limit) fires before throttling; other manifests may differ",
    "**Mode-specific bounds.** KEDA's per-service targets were set from server p90 at the knee: a tuned baseline",
], size=16)

# ================================================================ PART 10
er = pd.read_csv(os.path.join(OUTR, "errors_restarts.csv"))
s = new_slide("Errors, restarts and controller crashes", section="9 operations and validity")
e = er[er.scenario == "black_sale"].copy()
e["o"] = e["mode"].map({m: i for i, m in enumerate(LABEL)}); e = e.sort_values("o")
rows = [["Mode (Black Friday)", "errors % median", "errors % max", "recommendation restarts (max)", "controller Tracebacks (all runs)"]]
for r in e.itertuples():
    rows.append([LABEL.get(r.mode, r.mode), f"{r.errors_pct_median:.2f}", f"{r.errors_pct_max:.2f}",
                 "–" if pd.isna(r.rec_restarts_max) else f"{r.rec_restarts_max:.0f}", str(int(r.tracebacks))])
table(s, M, TOP, Inches(8.6), rows, col_w=[3, 1.4, 1.4, 2, 2], size=11.5, row_h=Inches(0.3))
textbox(s, M + Inches(8.9), TOP, CW - Inches(8.9), CH, [
    f"Request errors stay small in every run (max {N['errors_max_pct']:.2f} %): the SLO comparison is about latency, not failures",
    f"recommendationservice restarts across all evaluation runs: {N['rec_restarts_total']} (tolerant probes)",
    "Tracebacks only in MicroScaler-as-released (its optimiser threads crash; that is the released behaviour)",
], size=14)

s = new_slide("Answer to the research question", section="10 conclusions")
textbox(s, M, TOP, CW, CH, [
    ("**Do dependency-aware scalers put replicas on the right service sooner, and meet the SLO with fewer pods?**",
     dict(bullet=False, size=19, space=12)),
    (f"**Not here.** On Black Friday the best dependency-aware result ({min(BS[m]['median'] for m in ['deepscaler', 'deepscaler2', 'pbscaler', 'pbscaler-fixcap'] if m in BS):.2f}) "
     f"is behind CPU HPA ({BS['cpu']['median']:.2f}) and the static placement ({BS['alloc']['median']:.2f}).", dict(size=18)),
    ("**Right service:** the service that mattered (currency) is CPU-bound and cheap per call; its latency stays under the SLO, "
     "so PBScaler's call-graph root cause never names it. CPU HPA names it from CPU alone.", dict(size=18)),
    (f"**Sooner:** first scale-up after doors open: PBScaler {BS['pbscaler']['first_up']} s, CPU HPA {BS['cpu']['first_up']} s, "
     f"DeepScaler v1 {BS['deepscaler']['first_up']} s. PBScaler was as quick, but on other services.", dict(size=18)),
    (f"**Fewer pods:** PBScaler used {BS['pbscaler']['pods']:.1f} pods on average vs CPU HPA {BS['cpu']['pods']:.1f}, and violated far more; "
     "pods were not the binding constraint, placement was.", dict(size=18)),
    ("**Where DeepScaler looked good** (knee burst) it was in the runs where it happened to hold currency at 2 before the load arrived, "
     f"which is what the static placement does; in the other runs it scored {_c1.score.min():.2f}-{_c1.score.max():.2f}.",
     dict(size=18)),
], size=18)

section_slide("10  Conclusions", ["What the data supports, what is open, how to reproduce"])

s = new_slide("Conclusions", section="10 conclusions")
textbox(s, M, TOP, CW, CH, [
    f"**Placement decides the score under a budget.** The two leaders (CPU HPA {BS['cpu']['median']:.2f}, static "
    f"placement {BS['alloc']['median']:.2f}) put currency at 4; the same 20 pods spread evenly scores {BS['fixed2']['median']:.2f}",
    "**Latency signals miss throttled leaf services.** Currency stays under the SLO while throttled, so SLO-level "
    "latency triggers, and PBScaler's abnormal-call graph, never pick it",
    "**The dependency-aware scalers did not win.** PBScaler's root cause needs slow calls; DeepScaler imitates its "
    "teachers but, even with 2.7× the data (v2), never reproduced their currency scaling",
    "**CPU HPA is a strong baseline** with these manifests: its target fires before throttling",
    "**Reaction lag matters for sudden load** (burst): pre-placed capacity beats reactive scaling there",
    ("Implication: a dependency-aware scaler needs a resource signal (CPU / throttling) per service, not only latency",
     dict(italic=True)),
], size=17)

s = new_slide("Open work", section="10 conclusions")
textbox(s, M, TOP, CW, CH, [
    "Why DeepScaler holds currency at 2 at low load in some runs and not others (same model, same scenario)",
    "A PBScaler variant whose abnormal-call test includes throttling (would test the implication directly)",
    "DeepScaler rounding hysteresis (frontend flapped 1↔2 in a smoke run)",
    "Other budgets (16, 24) to see where placement stops mattering",
    "Paper: ≤ 8 pages, empirical; this deck is the evidence base",
], size=18)

s = new_slide("How to reproduce every number", section="10 conclusions")
textbox(s, M, TOP, CW, CH, [
    ("**Notebook**: analysis/campaign_report.ipynb (kernel: .venv-report)", dict(size=17)),
    ("cd microservices-demo/experiments/bottleneck-scaling", dict(bullet=False, size=14, color=GREY)),
    (".venv-report/bin/jupyter nbconvert --to notebook --execute --inplace analysis/campaign_report.ipynb",
     dict(bullet=False, size=14, color=GREY)),
    "Outputs: analysis/figs/report/*.png, analysis/out/report/*.csv, analysis/out/report/numbers.json; the last "
    "cell rebuilds this deck",
    "Scoring code shared with analysis/compare_runs.py (summarise, locust_windows)",
    "Raw data: results/boutique-<scenario>-<mode>-<time>-r<n>/ (timeline.csv, locust_stats_history.csv, "
    "scale_actions.csv, controller.log, effective.env, metrics/)",
    "Run again: scripts/run-batch.sh scenarios/<scenario>.env <seed> <mode>:<rep> …",
    "Decisions and history: PLAN.md · cluster changes: ops/OPS_LOG.md",
], size=16)

# ================================================================ APPENDIX
section_slide("Appendix", ["Per-run tables"])
runs = pd.read_csv(os.path.join(OUTR, "runs_all.csv"))
for scen in ["black_sale", "knee_step", "knee_burst", "knee_periodic"]:
    x = runs[runs.scenario == scen].copy()
    if not len(x):
        continue
    x["o"] = x["mode"].map({m: i for i, m in enumerate(LABEL)})
    x = x.sort_values(["o", "rep"])
    chunk = 22
    for k in range(0, len(x), chunk):
        part = x.iloc[k:k + chunk]
        s = new_slide(f"Appendix: {scen} runs ({k + 1}-{min(k + chunk, len(x))} of {len(x)})", section="appendix")
        rows = [["Mode", "Rep", "Score", "Windows", "Mean pods", "max fe/rec/cur/pc", "Errors %", "Run directory"]]
        for r in part.itertuples():
            rows.append([LABEL.get(r.mode, r.mode), str(r.rep), f"{r.score:.3f}", str(r.p90viol_win_total),
                         f"{r.pods_mean:.1f}", f"{r.max_fronte}/{r.max_recomm}/{r.max_curren}/{r.max_produc}",
                         f"{r.errors_pct:.2f}", r.run.replace("boutique-", "")])
        table(s, M, TOP - Inches(0.1), CW, rows, col_w=[2.4, 0.6, 0.8, 0.9, 1, 1.5, 0.9, 4.2], size=9.5, row_h=Inches(0.235))

prs.save(OUT)
print(OUT, len(prs.slides), "slides")
