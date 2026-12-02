"""`boxby --install [--autostart]` / `boxby --uninstall`.

Windows  Start menu: Boxby, Quit Boxby. With --autostart, a Startup shortcut.
         Shortcuts run pythonw.exe (no console) with -m boxby in this folder.
         Created through PowerShell's WScript.Shell; paths are passed in
         environment variables, never pasted into the script text.
Linux    runs bin/boxby-install (app grid entry, icons, optional autostart).
Pinning to the taskbar can't be done by a program on Windows: right-click
Boxby in the Start menu > Pin to taskbar.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "skins" / "icon" / "boxby.ico"
PS = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:BX_LNK); "
      "$s.TargetPath = $env:BX_TARGET; $s.Arguments = $env:BX_ARGS; "
      "$s.WorkingDirectory = $env:BX_DIR; $s.IconLocation = $env:BX_ICON; "
      "$s.Description = 'Boxby desktop companion'; $s.Save()")


def pythonw(exe: str = sys.executable) -> str:
    p = Path(exe)
    w = p.with_name("pythonw.exe")
    return str(w if w.exists() else p)


def windows_shortcuts(autostart: bool, appdata: str | None = None) -> list[dict]:
    """The shortcuts to create: lnk path, target, arguments."""
    base = Path(appdata or os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    target = pythonw()
    out = [{"lnk": base / "Boxby" / "Boxby.lnk", "args": "-m boxby --show"},
           {"lnk": base / "Boxby" / "Quit Boxby.lnk", "args": "-m boxby --quit"}]
    if autostart:
        out.append({"lnk": base / "Startup" / "Boxby.lnk", "args": "-m boxby"})
    for s in out:
        s.update(target=target, dir=str(ROOT), icon=str(ICON))
    return out


def shortcut_env(s: dict) -> dict:
    return dict(os.environ, BX_LNK=str(s["lnk"]), BX_TARGET=s["target"],
                BX_ARGS=s["args"], BX_DIR=s["dir"], BX_ICON=s["icon"])


def run(remove=False, autostart=False, windows=None, run=subprocess.run) -> int:
    windows = sys.platform == "win32" if windows is None else windows
    if not windows:
        args = [str(ROOT / "bin" / "boxby-install")]
        args += ["--remove"] if remove else (["--autostart"] if autostart else [])
        return run(args).returncode
    from .desktop import run_quiet
    shortcuts = windows_shortcuts(True)
    if remove:
        for s in shortcuts:
            Path(s["lnk"]).unlink(missing_ok=True)
        try:
            Path(shortcuts[0]["lnk"]).parent.rmdir()
        except OSError:
            pass
        print("Removed Boxby's Start menu and Startup shortcuts.")
        return 0
    for s in windows_shortcuts(autostart):
        Path(s["lnk"]).parent.mkdir(parents=True, exist_ok=True)
        r = run_quiet(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS],
                      env=shortcut_env(s), capture_output=True, text=True)
        if r.returncode != 0:
            print(f"Could not create {s['lnk']}: {r.stderr.strip()[:200]}")
            return 1
    print("Added Boxby to the Start menu"
          + (" and to Startup." if autostart else ".")
          + " To pin him to the taskbar: right-click Boxby in Start > Pin to taskbar.")
    return 0
