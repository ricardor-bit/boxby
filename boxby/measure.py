"""`boxby --measure`: run Boxby as a child process and sample it from outside.

Sampling from a separate, Qt-free parent keeps the measurement from costing
Boxby anything. Logs one CSV row per interval to ~/.local/state/boxby/.
Columns: elapsed_s, pss_mb, rss_mb, cpu_pct, paints, gpu_fds

On Windows the memory columns are private bytes and working set (the
nearest equivalents of PSS and RSS), and the GPU check is skipped: it looks
for open /dev/nvidia* and /dev/dri handles, which only exist on Linux.
"""
import csv
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"


def _mem(pid):
    if IS_WINDOWS:
        from .win32 import process_memory
        return process_memory(pid)
    out = {}
    with open(f"/proc/{pid}/smaps_rollup") as f:
        for line in f:
            k, _, rest = line.partition(":")
            if k in ("Pss", "Rss"):
                out[k] = int(rest.split()[0]) / 1024
    return out["Pss"], out["Rss"]


def _cpu_seconds(pid):
    if IS_WINDOWS:
        from .win32 import process_cpu
        return process_cpu(pid)
    with open(f"/proc/{pid}/stat") as f:
        fields = f.read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")  # utime + stime


def _gpu_fds(pid):
    if IS_WINDOWS:
        return 0  # not measurable this way on Windows; see the module docstring
    n = 0
    for fd in Path(f"/proc/{pid}/fd").iterdir():
        try:
            if os.readlink(fd).startswith(("/dev/nvidia", "/dev/dri")):
                n += 1
        except OSError:
            pass
    return n


def run(seconds: float, interval: float, budget_mb: float = 65) -> int:
    from .paths import state_dir
    state = state_dir()
    state.mkdir(parents=True, exist_ok=True)
    os.chmod(state, 0o700)
    out = state / time.strftime("measure-%Y%m%d-%H%M%S.csv")
    stats = tempfile.NamedTemporaryFile(prefix="boxby-stats-", delete=False).name
    env = dict(os.environ, BOXBY_STATS=stats)
    child = subprocess.Popen([sys.executable, "-m", "boxby"], env=env)
    time.sleep(3)  # let startup settle before the first sample
    rows = []
    # rows are written as they are taken, so the CSV can be watched live
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(("elapsed_s", "pss_mb", "rss_mb", "cpu_pct", "paints", "gpu_fds"))
        f.flush()
        try:
            last_t, last_c = time.monotonic(), _cpu_seconds(child.pid)
            start = last_t
            while time.monotonic() - start < seconds and child.poll() is None:
                time.sleep(interval)
                now, c = time.monotonic(), _cpu_seconds(child.pid)
                cpu = 100 * (c - last_c) / (now - last_t)
                last_t, last_c = now, c
                pss, rss = _mem(child.pid)
                paints = Path(stats).read_text().strip() or "0"
                row = (round(now - start, 1), round(pss, 1), round(rss, 1),
                       round(cpu, 2), int(paints), _gpu_fds(child.pid))
                rows.append(row)
                w.writerow(row)
                f.flush()
                print("t=%6.1fs pss=%5.1fMB rss=%5.1fMB cpu=%5.2f%% paints=%d gpu_fds=%d"
                      % row, flush=True)
        finally:
            child.terminate()
            child.wait(5)
            os.unlink(stats)
    if not rows:
        print(f"no samples: Boxby exited early -> {out}")
        return 1
    max_pss = max(r[1] for r in rows)
    avg_cpu = sum(r[3] for r in rows) / len(rows)
    gpu = max(r[5] for r in rows)
    ok = max_pss <= budget_mb and avg_cpu < 0.5 and gpu == 0
    print(f"summary: max_pss={max_pss}MB (budget {budget_mb}) avg_cpu={avg_cpu:.2f}% "
          f"paints={rows[-1][4] - rows[0][4]} "
          f"gpu_fds={'n/a' if IS_WINDOWS else gpu} "
          f"-> {'PASS' if ok else 'FAIL'}  {out}")
    return 0 if ok else 2
