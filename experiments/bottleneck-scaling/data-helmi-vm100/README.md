# Replikasi bottleneck-scaling di VM 100 (Helmi), 28–29 Nov 2026

Kode: `main` afcae17f tanpa perubahan. Hanya env mesin yang di-override saat run (caller env
menang atas config):

    HOST_IP=192.168.18.60 NAMESPACE=boutique CLOUD2023_RESEARCH=~/cloud2023/kubernetes/research

## Mesin
- Host: AMD Ryzen 5 9600X (6 core, SMT mati), 32 GB DDR5, Proxmox VE 9.2, NVMe.
- VM 100: 6 vCPU (`host`), 26 GB RAM, Ubuntu 24.04, kind v0.33 (Kubernetes 1.37, 1 control-plane
  + 3 worker), Linkerd edge-26.9.3, Prometheus 3.15, Locust 2.43 di VM yang sama.
- Online Boutique di namespace `boutique`. Studi aslinya memakai host 8 vCPU.

## Yang dijalankan
- `scenarios/black_sale.env`, budget 20 pod, replika 1–4, probe toleran (diterapkan runner).
- Mode none, cpu, alloc, pbscaler, deepscaler2; 3 ulangan; urutan diacak per ronde (seed
  20261121, 20261122, 20261123) lewat `tools/queue-jundi-20261128.sh`, tiap run memakai
  `scripts/run-batch.sh` (cek load host + Traceback controller).
- Image dibangun dengan `scripts/build-images.sh pbscaler` dan `deepscaler2` dari PBScaler
  @83820c5 dan DeepScaler @1dd4e33; model dari `models/` dan `models/v2` di repo.
- KEDA v2.21.0 dipasang dari `ops/keda-2.21.0.yaml` (script stop selalu menghapus ScaledObject).
- 15/15 run sukses, tanpa Traceback. `boutique-smoke-*`: smoke test pbscaler dan deepscaler2
  sebelum antrean.

## Hasil
`replika_runs.csv` (per run) dan `replika_by_mode.csv` (median per mode) dihitung dengan
`summarise()` dari `analysis/compare_runs.py` lewat `tools/ringkas_replika.py`, jadi definisi
SLO-nya sama (share request di jendela 1 menit dengan p90 klien > 200 ms).

| mode | pelanggaran SLO, median (min–maks) | p90 puncak stabil | p90 lonjakan 1 menit | pod rata-rata |
|---|---|---|---|---|
| alloc | 0,00 (0,00–0,00) | 31 ms | 30 ms | 20,0 |
| cpu | 0,00 (0,00–0,07) | 25 ms | 180 ms | 15,6 |
| pbscaler | 0,00 (0,00–0,00) | 39 ms | 180 ms | 11,8 |
| deepscaler2 | 0,00 (0,00–0,23) | 120 ms | 50 ms | 12,1 |
| none | 0,06 (0,00–0,06) | 100 ms | 100 ms | 10,0 |

## Catatan
- black_sale dikalibrasi untuk knee host 8 vCPU (330 user). Di VM ini bahkan `none` hampir tidak
  melanggar SLO, jadi skenario ini terlalu ringan untuk membedakan scaler di mesin ini. Langkah
  berikutnya: `knee_calib` di VM ini, lalu skalakan jumlah user black_sale/knee_* ke knee-nya.
- Query yang kosong di setup ini: HPA_* (tidak ada HPA di mode non-cpu), OOMKILLED_BY_DEPLOY,
  HOST_CPU_BUSY, HOST_CPU_PSI, HOST_MEM_PSI (node-exporter host tidak terpasang).
- Isi tiap folder run = `results/<run>/` tanpa `locust-report.html`, `metrics/` dan `combined.csv`
  (bisa dibuat ulang dari `timeline.csv`). `locust_stats_history.csv` disertakan karena skor SLO
  dihitung darinya.
- Sebelum antrean: Linkerd macet setelah VM boot dan pod boutique tanpa sidecar; diperbaiki dengan
  restart control plane Linkerd lalu `kubectl -n boutique rollout restart deploy`.
