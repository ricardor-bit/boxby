"""Answer backends for Ask Boxby. Both are blocking; call them off the UI thread.

local  Ollama on 127.0.0.1 (nothing leaves the machine). keep_alive is short
       so the model leaves the GPU a couple of minutes after the last question.
cloud  a CLI that reads the question on stdin (default: claude -p, no tools,
       no MCP, no settings, no saved session, run in an empty folder). Only
       the question is sent: no mail, calendar or earlier answers.
"""
import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

PERSONA = ("You are Boxby, a small orange desktop companion. Answer the user in "
           "British English, plainly and briefly: at most three short sentences "
           "unless they ask for detail. Plain text only, no markdown, no slang. "
           "Never invent facts about the user or claim to have seen what they do.")

CLOUD_CMD = ["claude", "-p", "--tools", "", "--strict-mcp-config",
             "--no-session-persistence", "--setting-sources", "",
             "--system-prompt", PERSONA]
HERMES_CMD = ["hermes", "-z", "{question}"]
CLOUD_CMDS = {"claude": CLOUD_CMD, "hermes": HERMES_CMD}
LOCAL_URLS = ("http://127.0.0.1", "http://localhost", "http://[::1]")


class LLMError(Exception):
    pass


def ollama(question: str, *, model: str, url="http://127.0.0.1:11434",
           keep_alive="2m", num_ctx=4096, timeout=180,
           opener=urllib.request.urlopen) -> str:
    if not url.startswith(LOCAL_URLS):
        raise LLMError("the local backend must be on this machine")
    body = json.dumps({"model": model, "stream": False, "keep_alive": keep_alive,
                       # small context: Ollama reserves KV cache for all of it
                       "options": {"num_ctx": int(num_ctx)},
                       "messages": [{"role": "system", "content": PERSONA},
                                    {"role": "user", "content": question}]}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with opener(req, timeout=timeout) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise LLMError(f"Ollama said HTTP {e.code} (is '{model}' pulled?)") from e
    except (urllib.error.URLError, OSError) as e:
        raise LLMError("Ollama is not reachable on this machine") from e
    text = (data.get("message") or {}).get("content", "").strip()
    if "</think>" in text:  # thinking models: keep only the answer
        text = text.rsplit("</think>", 1)[1].strip()
    if not text:
        raise LLMError("the local model gave an empty answer")
    return text


def ollama_models(url="http://127.0.0.1:11434", timeout=3,
                  opener=urllib.request.urlopen) -> list[str]:
    """Names of the models pulled in the local Ollama, for the settings list."""
    if not url.startswith(LOCAL_URLS):
        raise LLMError("the local backend must be on this machine")
    try:
        with opener(url.rstrip("/") + "/api/tags", timeout=timeout) as r:
            data = json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise LLMError("Ollama is not running on this computer") from e
    return sorted(m["name"] for m in data.get("models", []) if m.get("name"))


def cloud_installed(name: str, which=shutil.which) -> str | None:
    """Where the cloud backend's command is, or None if it isn't on PATH."""
    cmd = CLOUD_CMDS.get(name)
    return which(cmd[0]) if cmd else None


def cloud(question: str, *, cmd=None, workdir: Path, timeout=180, run=None) -> str:
    workdir.mkdir(parents=True, exist_ok=True)
    workdir.chmod(0o700)
    t0 = time.monotonic()
    cmd = list(cmd or CLOUD_CMD)
    if run is None:
        from .desktop import IS_WINDOWS, run_quiet
        run = run_quiet  # no console window flashing up on Windows
        if IS_WINDOWS:  # `claude` is claude.cmd there; find it on PATH
            import shutil
            cmd[0] = shutil.which(cmd[0]) or cmd[0]
    # a "{question}" argument (e.g. hermes -z {question}) takes the question
    # in place; otherwise it goes on stdin, out of the process list
    inline = any("{question}" in a for a in cmd)
    if inline:
        cmd = [a.replace("{question}", question) for a in cmd]
    try:
        r = run(cmd, input=None if inline else question, capture_output=True,
                text=True, timeout=timeout, cwd=workdir)
    except FileNotFoundError as e:
        raise LLMError(f"'{cmd[0]}' is not installed") from e
    except subprocess.TimeoutExpired as e:
        raise LLMError(f"no cloud answer after {time.monotonic() - t0:.0f}s") from e
    if r.returncode != 0 or not r.stdout.strip():
        raise LLMError(f"the cloud backend failed (exit {r.returncode})")
    return r.stdout.strip()
