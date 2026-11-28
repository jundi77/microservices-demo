# Data run Helmi (VM 100), Oktober–November 2026

Hasil run bundle `autoscale-stability` di VM 100. Kode yang menghasilkan data ini adalah isi
branch ini (`helmi/deepscaler-lite`, berbasis `main` 7b172251 ditambah perubahan lokal), bukan
versi `main` terbaru.

## Mesin
- Host: AMD Ryzen 5 9600X (6 core, SMT mati), 32 GB DDR5, Proxmox VE 9.2, disk NVMe.
- VM 100: 6 vCPU (`host`), 26 GB RAM, Ubuntu 24.04, kind v0.33 (Kubernetes 1.37, 1 control-plane
  + 3 worker), Linkerd edge-26.9.3, Prometheus 3.15, Locust 2.43 di VM yang sama.
- Online Boutique di namespace `boutique`, resource bawaan manifest (CPU 100m/200m, cart 200m/300m).
- Probe bawaan upstream (liveness/readiness timeout 1 s).

## Kampanye
| Prefix | Tanggal | Skenario | Mode (ulangan) |
|---|---|---|---|
| `boutique-flashsale-*` | 26 Okt, 2 Nov | `scenarios/flashsale.env`: 50 → 1200 user (40 user/s), turun ke 300, lalu 50 | none (3), cpu (3), cpu-prescale (3), memory (3), cpu-t30 (2), cpu-t80 (2), cpu-tuned (1), cpu-tuned-prescale (1); HPA maks 5 |
| `boutique-periodic_2000-*` | 17 Nov | `scenarios/periodic_2000.env`: 3 × (20 → 2000 user, 10 user/s), replikasi run Jundi 2 Nov | none, memory, fixed10 (1); cpu, deepscaler (3); HPA maks 10 |

Varian: `prescale` = HPA_MIN 3, `t30`/`t80` = target CPU 30%/80%, `tuned` = CPU limit 1000m dan HPA maks 10.

## Isi tiap folder run
Semua file dari `results/<run>/` kecuali yang besar dan bisa dibuat ulang: `locust_stats_history.csv`,
`locust-report.html`, `metrics/` (CSV mentah per query) dan `combined.csv`. `timeline.csv` (per detik,
semua metrik per deployment) sudah memuat isi `metrics/`. Run `deepscaler` juga menyertakan
`deepscaler-decisions.csv` (keputusan controller tiap 15 s), `deepscaler.log`, dan model yang dipakai.

## Ringkasan
- `ringkasan-periodic_2000.csv`: dibuat `tools/analysis-helmi/analyze_ds.py`. Restart recommendationservice
  diambil dari Prometheus (`kube_pod_container_status_restarts_total`) karena bundle ini belum merekam event.
- `ringkasan-flashsale-20261102.txt`, `campaign-summary.csv`: ringkasan kampanye flashsale.
- Deck laporan: "Laporan DeepScaler vs HPA" (artifact Claude, dibagikan terpisah).

## DeepScaler-lite
`tools/deepscaler/` adalah implementasi sederhana terinspirasi DeepScaler (ASE 2023): ST-GNN kecil
(temporal attention + graf adaptif + GCN) yang memprediksi RPS maksimum 30 s ke depan per service,
lalu dipetakan ke replika lewat CPU per request, ditambah jaring pengaman reaktif (rumus HPA) dan
aturan SLA. Ini BUKAN DeepScaler resmi; yang resmi (SYSU-Workflow-Lab) ada di
`experiments/bottleneck-scaling` di `main`.
