"""System vitals on hover, sweat under load, and the crypto price glance.

Hover  rest the cursor on Boxby for about a second: CPU, RAM, GPU, VRAM and
       (if `crypto`) prices, in one bubble. GPU numbers come from running
       nvidia-smi, so Boxby's own process never opens the GPU.
Sweat  every `sample_seconds` Boxby reads /proc/stat and /proc/meminfo (two
       small files, no GPU) and sweats while CPU or RAM is high.
Prices with `crypto` on and `crypto_every_min = N`, he also says the prices
       on his own every N minutes (unprompted: quiet hours, focus and
       silent mode hold it). 0 = only on hover.
"""
import logging
import subprocess
import sys
import time

from .. import prices
from . import BasePlugin

log = logging.getLogger("boxby.glance")


def read_stat(path="/proc/stat") -> tuple[int, int]:
    """(busy, total) jiffies across all CPUs."""
    with open(path) as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + (v[4] if len(v) > 4 else 0)  # idle + iowait
    return sum(v) - idle, sum(v)


def cpu_pct(a, b) -> float:
    busy, total = b[0] - a[0], b[1] - a[1]
    return 100.0 * busy / total if total > 0 else 0.0


def mem(path="/proc/meminfo") -> tuple[float, float]:
    """(used GB, total GB) the way `free` counts used: total - available."""
    info = {}
    with open(path) as f:
        for line in f:
            k, v = line.split(":", 1)
            info[k] = int(v.split()[0])
    total = info["MemTotal"] / 1048576
    return total - info.get("MemAvailable", 0) / 1048576, total


def gpu(run=None):
    """(util %, used GB, total GB) for the first NVIDIA GPU, or None."""
    if run is None:
        from ..desktop import run_quiet as run
    try:
        r = run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=4)
        util, used, total = (float(x) for x in r.stdout.splitlines()[0].split(","))
        return util, used / 1024, total / 1024
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


if sys.platform == "win32":  # same shapes, from GetSystemTimes / GlobalMemoryStatusEx
    from ..win32 import memory as mem, system_times as read_stat  # noqa: F811


class Plugin(BasePlugin):
    name = "glance"

    def __init__(self, api, cfg, clock=time.time):
        super().__init__(api, cfg)
        self.sweating = bool(cfg.get("sweat", True))
        every = float(cfg.get("crypto_every_min", 0) or 0) if cfg.get("crypto") else 0
        self.alert_s = every * 60
        self.tick_seconds = (float(cfg.get("sample_seconds", 30)) if self.sweating
                             else 60.0 if self.alert_s else None)
        self.clock = clock
        self.alerted_at = clock()  # first alert one interval after start
        self.last = self._stat()
        self.cpu = 0.0
        self.shown_at = 0.0
        self.busy = False

    def _coins(self):
        return self.cfg.get("coins", ["bitcoin", "ethereum"]) if self.cfg.get(
            "crypto", False) else []

    @staticmethod
    def _stat():
        try:
            return read_stat()
        except (OSError, ValueError, IndexError):
            return (0, 0)

    def on_tick(self, now):
        if self.alert_s and self.clock() - self.alerted_at >= self.alert_s:
            free = getattr(self.api, "free", None)
            if free is None or free():  # not mid-bubble, asleep or busy
                self.alerted_at = self.clock()
                self._price_alert()
        if self.sweating:
            self._sample()

    def _price_alert(self):
        coins, currency = tuple(self._coins()), self.cfg.get("currency", "usd")

        def done(text, error):
            if error:
                log.info("price alert skipped (%s)", type(error).__name__)
                return
            self.api.say(text, unprompted=True)
        self.api.run_bg(lambda: prices.line(prices.fetch(coins, currency), currency), done)

    def _sample(self):
        cur = self._stat()
        self.cpu, self.last = cpu_pct(self.last, cur), cur
        try:
            used, total = mem()
            ram = 100 * used / total
        except (OSError, ValueError, KeyError):
            ram = 0
        self.api.sweat(self.cpu >= float(self.cfg.get("sweat_cpu", 75))
                       or ram >= float(self.cfg.get("sweat_ram", 90)))

    def on_event(self, evt):
        if evt.type != "hover" or self.busy or time.time() - self.shown_at < 10:
            return
        self.busy = True
        last = self.last
        coins = self._coins()
        currency = self.cfg.get("currency", "usd")

        def collect():
            if last[1] == 0 or not self.sweating:
                a = self._stat()
                time.sleep(0.25)  # off the UI thread; only when sampling is off
                cpu = cpu_pct(a, self._stat())
            else:
                cpu = cpu_pct(last, self._stat())  # average since the last sample
            text = [f"CPU {cpu:.0f}%   RAM {'%.0f/%.0f GB' % mem()}"]
            g = gpu()
            if g:
                text.append(f"GPU {g[0]:.0f}%   VRAM {g[1]:.1f}/{g[2]:.0f} GB")
            if coins:
                try:
                    text.append(prices.line(prices.fetch(tuple(coins), currency), currency))
                except Exception as e:
                    log.info("prices skipped (%s)", type(e).__name__)
            return "\n".join(text)
        self.api.run_bg(collect, self._show)

    def _show(self, text, error):
        self.busy = False
        if error:
            log.warning("glance failed: %s", error)
            return
        self.shown_at = time.time()
        self.api.say(text)
