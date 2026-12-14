# VM 100: skenario diskalakan ke knee 850 user (Helmi), 14 Des 2026

Lanjutan `data-helmi-vm100`. Di sana `black_sale` (knee host 8 vCPU, 330 user) terlalu ringan untuk VM
ini, jadi knee VM ini dikalibrasi ulang dan skenario diskalakan ke knee tersebut.

Kode: `main` 4484c414 tanpa perubahan (termasuk PatternScaler). Hanya env mesin yang di-override:

    HOST_IP=192.168.18.60 NAMESPACE=boutique CLOUD2023_RESEARCH=~/cloud2023/kubernetes/research

Mesin sama dengan `data-helmi-vm100`: VM 100, 6 vCPU, 26 GB RAM, kind (Kubernetes 1.37, 1 control-plane
+ 3 worker), Linkerd, Prometheus, KEDA dan Locust di VM yang sama. Budget 20 pod, replika 1–4.

## Kalibrasi knee (`kalibrasi/`)
- `knee_calib` bawaan memberi knee 345 user. `black_sale_vm100` yang diskalakan ke 345 (puncak 431)
  hanya melanggar SLO di 1 dari 21 jendela dengan mode `none`
  (`boutique-black_sale_vm100-none-20261214T032407Z-r1`), jadi masih terlalu ringan.
- `knee_calib2_vm100` (275–550 user, langkah 25) dan `knee_calib3_vm100` (550–1000, langkah 50), 120 s per
  langkah, 30 s awal tiap langkah dibuang. Median p90 per detik: 60–95 ms sampai 550 user, 180 ms di 800,
  200 ms di 850, 600 ms di 900. Throughput berhenti naik linear di atas 850 user. CPU host maksimal 31%.
- Knee = 850 user (median p90 per detik mencapai SLO 200 ms).

## Skenario (`scenarios/*_vm100.env`)
- `black_sale_vm100`: dibuat dengan `make_blacksale.py --knee 850`, puncak 1.062 user.
- `knee_periodic_vm100`: 259 ↔ 1.030 user, 3 siklus.
- `knee_burst_vm100`: 259 → 1.158 user dalam 30 s, bertahan 4 menit, lalu turun lagi.
- `*.knee345.bak` (versi knee 345) tidak disertakan.

## Yang dijalankan (`runs/`)
- Mode none, cpu, pbscaler, deepscaler2, patternscaler; skenario black_sale_vm100 dan knee_periodic_vm100;
  3 ulangan. Setelah itu knee_burst_vm100 dengan mode dan jumlah ulangan yang sama (`tools/run-burst.sh`,
  seed 20261215). Mode berjalan berurutan (`tools/run-main.sh`); urutan ulangan diacak `scripts/run-batch.sh`
  dengan seed 20261214. Image patternscaler dibangun dengan `scripts/build-images.sh patternscaler`
  tepat sebelum mode-nya.
- Folder ini diperbarui selama antrean berjalan (`tools/sync-hasil.sh`). Hanya run yang sudah punya
  `summary.json` yang disalin.

## Hasil
`HASIL.md`, `runs.csv` (per run) dan `by_mode.csv` (per skenario dan mode) dihitung dengan `summarise()`
dari `analysis/compare_runs.py` lewat `tools/ringkas_knee850.py`, jadi definisi SLO-nya sama dengan repo.

## Catatan
- PBScaler dan DeepScaler2 memakai model dari repo yang dilatih pada beban lebih rendah. Beban di sini
  berada di atas rentang latihnya.
- Scaler berjalan di VM yang sama dengan aplikasi dan ikut memakai CPU. Lihat kolom `host_load1_*` dan
  `host_cpu_busy_*` di `runs.csv`.
- Isi tiap folder run = `results/<run>/` tanpa `locust-report.html`, `metrics/` dan `combined.csv`, sama
  seperti `data-helmi-vm100`.
