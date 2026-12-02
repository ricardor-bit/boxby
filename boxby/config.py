"""Config (TOML, user-edited) and state (JSON, Boxby-written).

config dir  0700  config.toml, later the Google tokens (all 0600)
state dir   0700  state.json (position), measure CSVs, agent inbox
(see paths.py for where these live on Linux and Windows)
"""
import json
import os
import tomllib
from pathlib import Path

from .paths import config_dir, state_dir

CONFIG_DIR = config_dir()
STATE_DIR = state_dir()
CONFIG_FILE = CONFIG_DIR / "config.toml"
STATE_FILE = STATE_DIR / "state.json"

DEFAULT_TOML = """\
# Boxby config. Edit and restart Boxby.

[boxby]
name = "Boxby"
colour = "#e8590c"      # body colour; the 3D shading derives from it
scale = 1.0             # 1.0 = 112 x 82 px
skin = "drawn"          # "drawn", "blender" (rendered frames) or a skin folder
chattiness = "normal"   # silent | normal | chatty
sleep_after_min = 10    # doze after this long with no interaction (0 = never)
bubble_seconds = 6      # minimum time a bubble stays up
home = "centre"         # where he stands at first and on "Back home": centre | left | right

[plugins.encourage]
enabled = true
greet_on_start = true
faith = false           # mix in Christian encouragement ("Jesus loves you...")
every_min = 0           # also say a line on his own every N minutes (0 = off)

# Google (read-only). Run `boxby --google-login` first, then set enabled = true.
[plugins.gcal]
enabled = false
lead_minutes = 5
calendars = ["primary"]
include_declined = false

[plugins.gmail]
enabled = false
skip_categories = ["CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL"]

# Hold the talk key, speak, let go. Needs your own speech daemons: see
# README.md, "Voice", for the two small socket protocols.
[plugins.voice]
enabled = false
talk_key = ""             # "" = <Ctrl><Super>space on Linux, <Ctrl><Alt>space on Windows
stt_socket = ""           # speech-to-text daemon: a unix socket path or tcp://127.0.0.1:PORT;
                          # "" = /tmp/stt-daemon.sock (Linux), tcp://127.0.0.1:5761 (Windows)
stt_model = ""            # "" = the daemon's default
speak = true              # say answers to spoken questions aloud
tts_socket = ""           # text-to-speech daemon; "" = /tmp/kokoro-daemon.sock or tcp://127.0.0.1:5762
tts_start_cmd = []        # e.g. ["python3", "/path/to/kokoro-daemon.py"]; [] = never start it
tts_voice = "af_heart"
tts_lang = "a"
tts_speed = 1.0
tts_idle_min = 5          # stop the TTS daemon (if Boxby started it) after this long quiet

# Agent inbox and job watcher: notes from Claude Code / Codex hooks and
# any agent via bin/boxby-notify. Notify-only.
[plugins.agents]
enabled = false
merge_seconds = 60        # same agent + project finishing again: shown once
max_age_min = 120         # notes left while Boxby was off older than this are dropped
ignore_projects = []      # folder names whose "finished" notes stay quiet

# Shift rota, quiet hours and the daily briefing.
[plugins.routine]
enabled = false
shift_anchor = ""         # first day of any on-block, e.g. "2027-01-04"; "" = no rota
days_on = 4
days_off = 4
shift_start = "08:00"
shift_end = "20:00"
mute_on_shift = true      # hold unprompted bubbles while you're at work
quiet_hours = "23:00-07:00"   # "" for none
brief_before_shift_min = 60
brief_off_day = "09:00"
brief_google = true       # calendar + unread count in the briefing
brief_prices = false
coins = ["bitcoin", "ethereum"]
currency = "usd"           # usd, gbp, eur or any CoinGecko vs_currency

# Pomodoro. Holds unprompted bubbles and turns on GNOME Do Not Disturb.
[plugins.focus]
enabled = false
work_min = 25
break_min = 5
gnome_dnd = true

# Hover glance (CPU, RAM, GPU, VRAM, prices) and sweating under load.
[plugins.glance]
enabled = false
sweat = true
sample_seconds = 30
sweat_cpu = 75            # percent
sweat_ram = 90
crypto = false             # read-only prices from CoinGecko's public API
crypto_every_min = 0       # with crypto on: also say the prices every N minutes (0 = hover only)
coins = ["bitcoin", "ethereum"]
currency = "usd"           # usd, gbp, eur or any CoinGecko vs_currency

# Right-click > Explain clipboard: reads the clipboard only when clicked.
[plugins.clipboard]
enabled = false

# Pet mode: strolls, fidgets, naps when you're away; Feed and Play in the menu.
[plugins.pet]
enabled = false
liveliness = 1.0          # 0 = sits still, 2 = busy little thing
nap_after_min = 10        # asleep after this long with no keyboard or mouse (0 = never)
# Both can also be changed from the right-click menu: Pet settings...

# Hop to the bottom screen you're working on.
[plugins.follow]
enabled = false
after_seconds = 20        # how long the focused window must stay on another screen

# Ask Boxby. Easiest set from the right-click menu, "Ask settings...": a local
# model (Ollama) or the cloud (Claude Code / Hermes). Choices made there are
# saved in state.json and win over the three lines below.
[plugins.ask]
enabled = true
backend = ""              # "local", "cloud", or "" = ask the first time
model = "llama3.1:8b"     # local: any model you have pulled in Ollama
cloud = ""                # "claude" (Claude Code CLI), "hermes" or ""; with backend
                          # "local" it adds a second, guarded cloud button
num_ctx = 4096            # Ollama reserves VRAM for the whole context
keep_alive = "2m"         # model leaves the GPU this long after the last question
work_terms = []           # never sent to the cloud: your employer, client and site names
"""

DEFAULTS = tomllib.loads(DEFAULT_TOML)


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load() -> dict:
    """Read config.toml over the defaults, writing the defaults on first run."""
    private_dir(CONFIG_DIR)
    if not CONFIG_FILE.exists():
        fd = os.open(CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(DEFAULT_TOML)
    with open(CONFIG_FILE, "rb") as f:
        return _merge(DEFAULTS, tomllib.load(f))


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    private_dir(STATE_DIR)
    tmp = STATE_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)  # atomic: never a half-written state file
