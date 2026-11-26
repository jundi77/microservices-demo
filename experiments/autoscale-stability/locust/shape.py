"""Load shape bertahap untuk eksperimen autoscale.

Dipakai bersama locustfile bawaan microservices-demo:
    locust -f locustfile.py,shape.py ...

STAGES      "durasi:users[:spawn_rate] ..." (detik), contoh "180:20 300:150 300:20" atau "180:200 120:1000:400 300:20:400"
SPAWN_RATE  user per detik saat jumlah user naik/turun (default); field ketiga per stage menimpanya
Locust berhenti sendiri setelah stage terakhir selesai.
"""
import os

from locust import LoadTestShape


def parse_stages(text):
    stages, end = [], 0
    for item in text.split():
        parts = item.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(f"stage tidak valid: {item!r} (durasi:users[:spawn_rate])")
        end += int(parts[0])
        rate = float(parts[2]) if len(parts) == 3 else None
        stages.append((end, int(parts[1]), rate))
    if not stages:
        raise ValueError("STAGES kosong")
    return stages


class StagesShape(LoadTestShape):
    stages = parse_stages(os.environ.get("STAGES", "60:10"))
    spawn_rate = float(os.environ.get("SPAWN_RATE", "10"))

    def tick(self):
        run_time = self.get_run_time()
        for end, users, rate in self.stages:
            if run_time < end:
                return users, (rate if rate is not None else self.spawn_rate)
        return None
