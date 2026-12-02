"""`boxby --install` / `boxby --uninstall`.

Windows  Start menu: Boxby, Quit Boxby. Shortcuts run pythonw.exe (no console)
         with -m boxby in this folder. They are written in-process through the
         Windows shell's own IShellLink interface (ctypes, nothing to install):
         no PowerShell or other helper program is started, and nothing is put
         in the Startup folder. To start Boxby at login, copy the Boxby
         shortcut into Startup yourself (Win+R, shell:startup).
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
DESCRIPTION = "Boxby desktop companion"
# Earlier versions put a shortcut here; --uninstall still removes it.
OLD_STARTUP = Path("Microsoft/Windows/Start Menu/Programs/Startup/Boxby.lnk")


def pythonw(exe: str = sys.executable) -> str:
    p = Path(exe)
    w = p.with_name("pythonw.exe")
    return str(w if w.exists() else p)


def windows_shortcuts(appdata: str | None = None) -> list[dict]:
    """The Start menu shortcuts to create: lnk path, target, arguments."""
    base = Path(appdata or os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    target = pythonw()
    out = [{"lnk": base / "Boxby" / "Boxby.lnk", "args": "-m boxby --show"},
           {"lnk": base / "Boxby" / "Quit Boxby.lnk", "args": "-m boxby --quit"}]
    for s in out:
        s.update(target=target, dir=str(ROOT), icon=str(ICON))
    return out


def make_shortcut(s: dict) -> None:
    """Write one .lnk with IShellLinkW + IPersistFile, in this process."""
    import ctypes
    from ctypes import (HRESULT, POINTER, WINFUNCTYPE, byref, c_int, c_long,
                        c_ubyte, c_uint16, c_uint32, c_ulong, c_void_p, c_wchar_p)

    class GUID(ctypes.Structure):
        _fields_ = [("d1", c_uint32), ("d2", c_uint16), ("d3", c_uint16), ("d4", c_ubyte * 8)]

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.restype = c_long
    ole32.CLSIDFromString.restype = HRESULT
    ole32.CoCreateInstance.restype = HRESULT

    def guid(text):
        g = GUID()
        ole32.CLSIDFromString(c_wchar_p(text), byref(g))
        return g

    def method(obj, index, *argtypes, restype=HRESULT):
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        return lambda *a: WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])(obj, *a)

    hr = ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    started = hr >= 0  # S_OK or S_FALSE: balance with CoUninitialize
    if hr < 0 and hr != -2147417850:  # RPC_E_CHANGED_MODE: COM is already up
        raise OSError(f"CoInitializeEx failed: 0x{hr & 0xFFFFFFFF:08X}")
    link, persist = c_void_p(), c_void_p()
    try:
        ole32.CoCreateInstance(byref(guid("{00021401-0000-0000-C000-000000000046}")), None,
                               1, byref(guid("{000214F9-0000-0000-C000-000000000046}")),
                               byref(link))
        method(link, 20, c_wchar_p)(s["target"])          # SetPath
        method(link, 11, c_wchar_p)(s["args"])            # SetArguments
        method(link, 9, c_wchar_p)(s["dir"])              # SetWorkingDirectory
        method(link, 17, c_wchar_p, c_int)(s["icon"], 0)  # SetIconLocation
        method(link, 7, c_wchar_p)(DESCRIPTION)           # SetDescription
        method(link, 0, POINTER(GUID), POINTER(c_void_p))(  # QueryInterface
            byref(guid("{0000010B-0000-0000-C000-000000000046}")), byref(persist))
        method(persist, 6, c_wchar_p, c_int)(str(s["lnk"]), 1)  # IPersistFile::Save
    finally:
        for obj in (persist, link):
            if obj.value:
                method(obj, 2, restype=c_ulong)()  # Release
        if started:
            ole32.CoUninitialize()


def run(remove=False, autostart=False, windows=None, run=subprocess.run,
        make=None, appdata=None) -> int:
    windows = sys.platform == "win32" if windows is None else windows
    if not windows:
        args = [str(ROOT / "bin" / "boxby-install")]
        args += ["--remove"] if remove else (["--autostart"] if autostart else [])
        return run(args).returncode
    appdata = appdata or os.environ["APPDATA"]
    shortcuts = windows_shortcuts(appdata)
    if remove:
        for lnk in [s["lnk"] for s in shortcuts] + [Path(appdata) / OLD_STARTUP]:
            Path(lnk).unlink(missing_ok=True)
        try:
            Path(shortcuts[0]["lnk"]).parent.rmdir()
        except OSError:
            pass
        print("Removed Boxby's Start menu shortcuts.")
        return 0
    make = make or make_shortcut
    for s in shortcuts:
        Path(s["lnk"]).parent.mkdir(parents=True, exist_ok=True)
        try:
            make(s)
        except OSError as e:
            print(f"Could not create {s['lnk']}: {e}")
            return 1
    print("Added Boxby to the Start menu."
          " To pin him to the taskbar: right-click Boxby in Start > Pin to taskbar.")
    if autostart:
        print("On Windows Boxby doesn't add itself to Startup. To start him at login,"
              " press Win+R, type shell:startup and copy the Boxby shortcut there.")
    return 0
