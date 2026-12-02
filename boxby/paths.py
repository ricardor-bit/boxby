"""Where Boxby keeps things, per platform. Stdlib only (the hook writer uses it).

            config (config.toml, Google tokens)    state (position, inbox, logs)
  Linux     ~/.config/boxby                         ~/.local/state/boxby
  Windows   %APPDATA%\\Boxby                         %LOCALAPPDATA%\\Boxby
BOXBY_CONFIG_DIR / BOXBY_STATE_DIR override both (tests use them).
"""
import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"


def config_dir(env=None, windows=IS_WINDOWS) -> Path:
    env = os.environ if env is None else env
    if env.get("BOXBY_CONFIG_DIR"):
        return Path(env["BOXBY_CONFIG_DIR"])
    if windows:
        return Path(env.get("APPDATA") or Path.home() / "AppData/Roaming") / "Boxby"
    return Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "boxby"


def state_dir(env=None, windows=IS_WINDOWS) -> Path:
    env = os.environ if env is None else env
    if env.get("BOXBY_STATE_DIR"):
        return Path(env["BOXBY_STATE_DIR"])
    if windows:
        return Path(env.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Boxby"
    return Path(env.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "boxby"
