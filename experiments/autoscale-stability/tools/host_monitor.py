#!/usr/bin/env python3
"""Catat CPU/RSS proses locust dan keadaan host tiap N detik, langsung dari /proc (tanpa psutil).

  host_monitor.py out.csv [interval_detik=5] [proc_root=/proc] [jumlah_sampel]

Kolom: epoch, locust_procs, locust_cpu_cores, locust_rss_mb, host_cpu_busy, host_mem_avail_mb, host_load1
locust_cpu_cores = detik CPU semua proses locust per detik nyata (1.0 = satu core penuh; mendekati 1.0
berarti locust satu-proses sudah jenuh). Berhenti dengan SIGTERM / Ctrl-C (dikirim run-experiment.sh).
"""
import os
import sys
import time

CLK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


def read_locust(proc):
    """(jumlah proses, total tick CPU utime+stime, total RSS byte) proses 'locust ... --headless'."""
    n = ticks = rss = 0
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        try:
            with open(f"{proc}/{pid}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="replace")
            if "locust" not in cmd or "--headless" not in cmd:
                continue
            with open(f"{proc}/{pid}/stat") as f:
                fields = f.read().rsplit(")", 1)[1].split()  # fields[0] = field 3 (state)
            ticks += int(fields[11]) + int(fields[12])      # utime (14) + stime (15)
            rss += int(fields[21]) * PAGE                    # rss (24), halaman
            n += 1
        except (OSError, IndexError, ValueError):
            continue  # proses selesai di tengah pembacaan
    return n, ticks, rss


def read_host(proc):
    """(tick_total, tick_idle, MemAvailable_kB, load1)"""
    with open(f"{proc}/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    total, idle = sum(v[:8]), v[3] + (v[4] if len(v) > 4 else 0)  # idle + iowait
    avail = 0
    with open(f"{proc}/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                avail = int(line.split()[1])
                break
    with open(f"{proc}/loadavg") as f:
        load1 = float(f.read().split()[0])
    return total, idle, avail, load1


def main(argv):
    out = argv[1]
    interval = float(argv[2]) if len(argv) > 2 else 5.0
    proc = argv[3] if len(argv) > 3 else "/proc"
    limit = int(argv[4]) if len(argv) > 4 else None
    prev_t = time.time()
    _, prev_ticks, _ = read_locust(proc)
    prev_tot, prev_idle, _, _ = read_host(proc)
    count = 0
    with open(out, "w", buffering=1) as f:
        f.write("epoch,locust_procs,locust_cpu_cores,locust_rss_mb,host_cpu_busy,host_mem_avail_mb,host_load1\n")
        while limit is None or count < limit:
            time.sleep(interval)
            now = time.time()
            n, ticks, rss = read_locust(proc)
            tot, idle, avail, load1 = read_host(proc)
            dt = max(now - prev_t, 1e-6)
            cores = max(ticks - prev_ticks, 0) / CLK / dt
            busy = 1 - (idle - prev_idle) / (tot - prev_tot) if tot > prev_tot else 0.0
            f.write(f"{now:.0f},{n},{cores:.3f},{rss / 1048576:.1f},{busy:.3f},{avail / 1024:.0f},{load1:.2f}\n")
            prev_t, prev_ticks, prev_tot, prev_idle = now, ticks, tot, idle
            count += 1


if __name__ == "__main__":
    try:
        main(sys.argv)
    except KeyboardInterrupt:
        pass
