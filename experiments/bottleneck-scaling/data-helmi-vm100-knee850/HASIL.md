# Hasil sementara VM 100 (knee 850)

Dibuat otomatis oleh `tools/ringkas_knee850.py`, 2026-12-14 21:25 UTC. Run selesai: 45 dari 45 (black_sale_vm100, knee_periodic_vm100, knee_burst_vm100; 5 mode x 3 ulangan).

Pelanggaran = share request di jendela 1 menit dengan p90 klien > 200 ms (`p90viol_req_total`); jendela = jumlah jendela melanggar per ulangan. Load = median `host_load1` VM (6 vCPU).

## black_sale_vm100

| mode | n | pelanggaran, median (min–maks) | jendela melanggar | pod rata-rata | error % | load VM |
|---|---|---|---|---|---|---|
| none | 3 | 0.689 (0.687–0.717) | r1:10/21 r2:11/21 r3:10/21 | 10.0 | 0.034 | 1.42 |
| cpu | 3 | 0.606 (0.463–0.736) | r1:10/21 r2:8/21 r3:6/21 | 18.5 | 0.033 | 9.38 |
| pbscaler | 3 | 0.543 (0.543–0.544) | r1:7/21 r2:7/21 r3:7/21 | 15.4 | 0.039 | 9.1 |
| deepscaler2 | 3 | 0.218 (0.166–0.529) | r1:3/21 r2:7/21 r3:3/21 | 15.8 | 0.033 | 4.38 |
| patternscaler | 3 | 0.469 (0.393–0.539) | r1:7/21 r2:6/21 r3:5/21 | 17.2 | 0.038 | 9.7 |

## knee_periodic_vm100

| mode | n | pelanggaran, median (min–maks) | jendela melanggar | pod rata-rata | error % | load VM |
|---|---|---|---|---|---|---|
| none | 3 | 0.684 (0.681–0.692) | r1:9/18 r2:9/18 r3:9/18 | 10.0 | 0.015 | 1.62 |
| cpu | 3 | 0.141 (0.000–0.235) | r1:2/18 r2:0/18 r3:3/18 | 18.3 | 0.019 | 8.07 |
| pbscaler | 3 | 0.087 (0.053–0.138) | r1:2/18 r2:1/18 r3:1/18 | 13.3 | 0.019 | 6.37 |
| deepscaler2 | 3 | 0.136 (0.087–0.221) | r1:3/18 r2:2/18 r3:1/18 | 17.9 | 0.017 | 5.56 |
| patternscaler | 3 | 0.085 (0.000–0.150) | r1:0/18 r2:1/18 r3:2/18 | 17.0 | 0.024 | 8.92 |

## knee_burst_vm100

| mode | n | pelanggaran, median (min–maks) | jendela melanggar | pod rata-rata | error % | load VM |
|---|---|---|---|---|---|---|
| none | 3 | 0.708 (0.704–0.708) | r1:5/13 r2:5/13 r3:5/13 | 10.0 | 0.016 | 1.73 |
| cpu | 3 | 0.297 (0.294–0.420) | r1:2/13 r2:2/13 r3:3/13 | 17.2 | 0.022 | 4.28 |
| pbscaler | 3 | 0.125 (0.122–0.159) | r1:1/13 r2:1/13 r3:2/13 | 14.1 | 0.023 | 4.51 |
| deepscaler2 | 3 | 0.125 (0.000–0.303) | r1:3/13 r2:1/13 r3:0/13 | 15.6 | 0.021 | 2.75 |
| patternscaler | 3 | 0.126 (0.000–0.315) | r1:0/13 r2:2/13 r3:1/13 | 15.7 | 0.022 | 4.01 |
